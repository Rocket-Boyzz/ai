"""인사이트 요청의 input 모델. 필드는 docs/api/insight-input.md 3절(backend → AI 입력 명세)을 따른다.

input은 backend가 대시보드와 같은 계산으로 만든다. AI 서버는 값을 고치거나 계산하지 않고 검증만 한다.
- 알 수 없는 필드는 무시한다(backend가 나중에 지표·카드·필드를 더할 수 있다). 무시한 필드는 에이전트에 넘기지 않는다.
- metrics의 값은 숫자만 받는다. 문자열("15")·true·null은 바꾸지 않고 거절하고, 오류 경로에 지표 이름이 들어간다.
"""

import math
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool


def check_number(value: Any) -> Any:
    """int·float만 통과시킨다. bool은 int의 하위 타입이라 따로 막는다."""
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
    ):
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


class InsightInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    range: Range
    collection_basis: str = Field(alias="collectionBasis")
    small_sample_rule: str = Field(alias="smallSampleRule")
    small_sample: StrictBool = Field(alias="smallSample")
    metrics: dict[str, Metric]
    small_sample_groups: list[str] = Field(alias="smallSampleGroups")
    key_target_groups: list[str] = Field(alias="keyTargetGroups")
    judgements: list[Judgement]

    def as_agent_dict(self) -> dict:
        """명세의 필드 이름(camelCase) 그대로 에이전트·검사 입력(dict)으로 돌려준다."""
        return self.model_dump(by_alias=True)
