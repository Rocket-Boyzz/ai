"""인사이트 요청의 input 모델. 필드는 docs/api/insight-input.md 3절(backend → AI 입력 명세)을 따른다.

input은 backend가 대시보드와 같은 계산으로 만든다. AI 서버는 값을 고치거나 계산하지 않고 검증만 한다.
- 알 수 없는 필드는 무시한다(backend가 나중에 지표·카드·필드를 더할 수 있다). 무시한 필드는 에이전트에 넘기지 않는다.
- metrics의 값은 숫자만 받는다. 문자열("15")·true·null은 바꾸지 않고 거절하고, 오류 경로에 지표 이름이 들어간다.
- keyTargetGap은 후보 2개 미만이면 backend가 키를 넣지 않는다. null도 키 없음과 같게 보고 에이전트에 넘기지 않는다(ROC-239).
"""

import math
import re
import unicodedata
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    field_validator,
    model_validator,
)

from app.prompt_tags import strip_prompt_tags

# metrics 키의 최소 경계. 이름 규칙(명세 4절) 자체는 강제하지 않는다. 개인 단위 데이터나 과도하게 큰 입력이
# 그대로 프롬프트로 가는 것을 막으려는 값이다. 가장 긴 정상 이름은 40자 안팎, 정상 지표 수는 수십~백여 개다.
METRIC_NAME_MAX_LENGTH = 100
METRICS_MAX_COUNT = 500
# 소비자 개인을 가리킬 수 있는 형태(AIR-010). 날짜(2026-11-02)·고객군 이름·지표 숫자는 걸리지 않게 앞뒤 숫자를 막는다.
PERSONAL_IDENTIFIERS = {
    "이메일": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "전화번호": re.compile(r"(?<!\d)01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)"),
    "UUID": re.compile(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
        r"|(?<![0-9a-fA-F])[0-9a-fA-F]{32}(?![0-9a-fA-F])"  # 하이픈 없는 UUID
    ),
}


def check_number(value: Any) -> Any:
    """int·float만 통과시킨다. bool은 int의 하위 타입이라 따로 막는다."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError("숫자여야 합니다")  # noqa: TRY004  (pydantic은 ValueError만 검증 오류로 바꾼다)
    # 아주 큰 int(10**400)는 isfinite가 OverflowError를 내므로 float만 검사한다.
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("숫자여야 합니다")
    return value


# Any로 받아 15를 15.0으로 바꾸지 않고, 오류 경로가 지표 이름에서 끝나게(int·float 갈래 이름이 안 붙게) 한다.
Metric = Annotated[Any, AfterValidator(check_number)]


class Range(BaseModel):
    from_: str = Field(alias="from")
    to: str
    unit_label: str = Field(alias="unitLabel")
    timezone: str


class JudgementValue(BaseModel):
    code: str
    tone: str
    label: str


class Judgement(BaseModel):
    """서버 판정 카드(대시보드 proposed.judgements[]와 같은 모양). 카드가 없으면 그 항목은 판정하지 않은 것이다."""

    key: str
    label: str
    judgement: JudgementValue
    basis: str


class KeyTargetGap(BaseModel):
    """핵심 타깃 1·2위 전환율 차이 판정(공통 ADR-058). close: 기준 1%p 미만(동률 포함), distinct: 이상. 차이 값은 metrics에 있다."""

    code: Literal["close", "distinct"]


class InsightInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    range: Range
    collection_basis: str = Field(alias="collectionBasis")
    small_sample_rule: str = Field(alias="smallSampleRule")
    small_sample: StrictBool = Field(alias="smallSample")
    metrics: dict[str, Metric]
    small_sample_groups: list[str] = Field(alias="smallSampleGroups")
    key_target_groups: list[str] = Field(alias="keyTargetGroups")
    key_target_gap: KeyTargetGap | None = Field(default=None, alias="keyTargetGap")
    judgements: list[Judgement]

    @field_validator("metrics")
    @classmethod
    def check_metric_names(cls, metrics: dict[str, Any]) -> dict[str, Any]:
        if len(metrics) > METRICS_MAX_COUNT:
            raise ValueError(f"지표는 {METRICS_MAX_COUNT}개까지 받습니다")
        if any(not 0 < len(name) <= METRIC_NAME_MAX_LENGTH for name in metrics):
            raise ValueError(f"지표 이름은 1~{METRIC_NAME_MAX_LENGTH}자여야 합니다")
        return metrics

    @model_validator(mode="after")
    def reject_personal_identifiers(self) -> "InsightInput":
        """개인 식별 형태가 있으면 거절한다(AIR-010, ROC-96, 2026-11-09 사용자 결정: 가리지 않고 400).

        input은 서버 집계라 소비자 개인 값이 있으면 backend 버그다. 오류 메시지에는 칸 위치와 종류만 넣고 값은 넣지 않는다
        (지표는 이름 자체가 값이라 위치를 '지표 이름'으로만 적는다).
        """
        for where, text in strings_in(self.model_dump(by_alias=True)):
            # 프롬프트에 들어가는 모양(태그·숨김 문자를 지운 값)과 전각 숫자·문자를 반각으로 바꾼 값도 본다.
            # 원문만 보면 '010​1234​5678'(제로폭 공백)이나 'a@b<집계>.com'이 검사를 지나 프롬프트에서 이어진다.
            stripped = strip_prompt_tags(text)
            for variant in {text, stripped, unicodedata.normalize("NFKC", stripped)}:
                for kind, pattern in PERSONAL_IDENTIFIERS.items():
                    if pattern.search(variant):
                        raise ValueError(
                            f"{where}에 개인 식별 정보로 보이는 값({kind})이 있습니다"
                        )
        # 태그를 지우면 같은 이름이 되는 지표가 있으면 한쪽 값이 조용히 덮인다. backend 버그로 보고 거절한다.
        if len({strip_prompt_tags(name) for name in self.metrics}) != len(self.metrics):
            raise ValueError("프롬프트 태그를 지우면 이름이 겹치는 지표가 있습니다")
        return self

    def as_agent_dict(self) -> dict:
        """명세의 필드 이름(camelCase) 그대로 에이전트·검사 입력(dict)으로 돌려준다. 없는 keyTargetGap은 키를 넣지 않는다.

        문자열(지표 이름 포함)에 든 프롬프트 태그는 지운다. <집계> 밖으로 빠져나가 지시처럼 읽히지 않게 한다(ROC-96).
        같은 dict를 검사도 쓰므로 프롬프트와 검사가 보는 이름이 같다.
        """
        return without_prompt_tags(self.model_dump(by_alias=True, exclude_none=True))


def strings_in(value: Any, where: str = "input") -> list[tuple[str, str]]:
    """(위치, 문자열) 목록. dict의 키도 문자열로 본다. metrics의 키 위치는 이름을 빼고 'metrics 지표 이름'으로 적는다."""
    found = []
    if isinstance(value, str):
        found.append((where, value))
    elif isinstance(value, dict):
        for key, item in value.items():
            if where.endswith("metrics"):
                found.append((f"{where} 지표 이름", key))
                found += strings_in(item, f"{where} 지표 값")
            else:
                found.append((f"{where} 필드 이름", key))
                found += strings_in(item, f"{where}.{key}")
    elif isinstance(value, list):
        for i, item in enumerate(value):
            found += strings_in(item, f"{where}.{i}")
    return found


def without_prompt_tags(value: Any) -> Any:
    if isinstance(value, str):
        return strip_prompt_tags(value)
    if isinstance(value, dict):
        return {strip_prompt_tags(k): without_prompt_tags(v) for k, v in value.items()}
    if isinstance(value, list):
        return [without_prompt_tags(v) for v in value]
    return value
