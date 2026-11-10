"""인사이트 요청의 input 모델. 필드는 docs/api/insight-input.md 3절(backend → AI 입력 명세)을 따른다.

input은 backend가 대시보드와 같은 계산으로 만든다. AI 서버는 값을 고치거나 계산하지 않고 검증만 한다.
- 알 수 없는 필드는 무시한다(backend가 나중에 지표·카드·필드를 더할 수 있다). 무시한 필드는 에이전트에 넘기지 않는다.
- metrics의 값은 숫자만 받는다. 문자열("15")·true·null은 바꾸지 않고 거절하고, 오류 경로에 지표 이름이 들어간다.
- keyTargetGap은 후보 2개 미만이면 backend가 키를 넣지 않는다. null도 키 없음과 같게 보고 에이전트에 넘기지 않는다(ROC-239).
"""

import math
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    field_validator,
)

# metrics 키의 최소 경계. 이름 규칙(명세 4절) 자체는 강제하지 않는다. 개인 단위 데이터나 과도하게 큰 입력이
# 그대로 프롬프트로 가는 것을 막으려는 값이다. 가장 긴 정상 이름은 40자 안팎, 정상 지표 수는 수십~백여 개다.
METRIC_NAME_MAX_LENGTH = 100
METRICS_MAX_COUNT = 500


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

    def as_agent_dict(self) -> dict:
        """명세의 필드 이름(camelCase) 그대로 에이전트·검사 입력(dict)으로 돌려준다. 없는 keyTargetGap은 키를 넣지 않는다."""
        return self.model_dump(by_alias=True, exclude_none=True)
