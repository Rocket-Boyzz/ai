"""트렌드 해석 문장 검사(ADR 초안 2026-11-03 4절 4단계). schema → numbers → bannedPhrases 순서로 본다.

수치 뽑기는 인사이트 검사(ROC-93 validate_insight)와 비슷하지만 단위 대조 없이 값만 본다.
트렌드 문장의 수치는 지수·%·검색 수가 섞여 있고, 서버 계산값 목록에 없는 값이면 단위와 상관없이 틀린 값이기 때문이다.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

PASS = "pass"
FAIL = "fail"

BANNED_PHRASES = (
    "판매량",
    "구매자",
    "구매력",
    "수요가 없",
    "성공을 보장",
    "반드시",
    "확실히",
)

# 2026-10-05, 2026.10.05, 2026/10/05 같은 날짜는 수치로 보지 않는다.
DATE = re.compile(r"\d{4}[-./]\d{1,2}[-./]\d{1,2}")
# "4주", "30대", "10~20대", "3개월", "2026년", "10월", "5일"처럼 기간·연령·날짜를 나타내는 숫자는 수치로 보지 않는다.
PERIOD_OR_AGE = re.compile(
    r"\d+(?:\.\d+)?(?:\s*[~∼-]\s*\d+(?:\.\d+)?)?(?:개월|주|대|년|월|일)"
)
# 쉼표 묶음(27,590)과 소수(25.6)를 숫자 하나로 본다. 앞의 부호(−15.2)는 값에 넣지 않는다.
NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")


class Interpretation(BaseModel):
    model_config = ConfigDict(strict=True)

    term: str
    summary: str = Field(min_length=1)


class TrendReply(BaseModel):
    """해석 에이전트 출력. ok 항목마다 해석 하나와 전체 요약 한 문장."""

    model_config = ConfigDict(strict=True)

    interpretations: list[Interpretation]
    overview: str = Field(min_length=1)


@dataclass
class TrendValidation:
    checks: dict[str, str] = field(default_factory=dict)
    # 실패 사유. 응답 원문은 넣지 않고 항목 이름·수치·금지 표현만 담는다(로그·추적에 남는다).
    reasons: list[str] = field(default_factory=list)
    output: TrendReply | None = None

    @property
    def passed(self) -> bool:
        return all(result == PASS for result in self.checks.values())

    @property
    def failed_checks(self) -> list[str]:
        return [name for name, result in self.checks.items() if result == FAIL]


def validate_reply(
    reply: str | None, ok_terms: list[str], allowed: set[Decimal]
) -> TrendValidation:
    """에이전트 응답(JSON 문자열)을 검사한다. schema가 실패하면 나머지 검사는 하지 않는다."""
    result = TrendValidation()
    schema_reasons = check_schema(reply, ok_terms, result)
    if schema_reasons:
        result.checks["schema"] = FAIL
        result.reasons.extend(schema_reasons)
        return result
    result.checks["schema"] = PASS

    texts = sentences(result.output)
    number_reasons = check_numbers(texts, allowed)
    result.checks["numbers"] = FAIL if number_reasons else PASS
    result.reasons.extend(number_reasons)
    banned_reasons = check_banned_phrases(texts)
    result.checks["bannedPhrases"] = FAIL if banned_reasons else PASS
    result.reasons.extend(banned_reasons)
    return result


def check_schema(
    reply: str | None, ok_terms: list[str], result: TrendValidation
) -> list[str]:
    """JSON 형식과, ok 항목마다 해석이 정확히 하나인지 본다. 통과하면 result.output을 채운다."""
    try:
        output = TrendReply.model_validate_json(reply or "")
    except ValidationError as exc:
        # ValidationError 메시지에는 응답 원문(input_value)이 들어가므로 위치·종류만 옮긴다.
        errors = exc.errors(include_input=False, include_url=False)
        return [
            f"schema: {'.'.join(map(str, e['loc'])) or '(root)'} {e['type']}"
            for e in errors
        ]
    reasons = []
    terms = [i.term for i in output.interpretations]
    if sorted(terms) != sorted(ok_terms):
        reasons.append(
            f"schema: 해석 항목 불일치(기대 {len(ok_terms)}개, 응답 {len(terms)}개)"
        )
    if any(not i.summary.strip() for i in output.interpretations) or not (
        output.overview.strip()
    ):
        reasons.append("schema: 빈 문장")
    if not reasons:
        result.output = output
    return reasons


def sentences(output: TrendReply) -> list[tuple[str, str]]:
    """(항목 이름, 문장) 목록. 항목 이름은 실패 사유에 쓴다."""
    items = [
        (f"summary[{i}]", it.summary) for i, it in enumerate(output.interpretations)
    ]
    return [*items, ("overview", output.overview)]


def check_numbers(texts: list[tuple[str, str]], allowed: set[Decimal]) -> list[str]:
    """문장 속 수치가 서버 계산값·검색 수에 있는지 본다. 부호는 떼고 값으로만 대조한다."""
    allowed_abs = {abs(value) for value in allowed}
    return [
        f"numbers: {name}에 서버 계산값에 없는 수치 {number}"
        for name, text in texts
        for number in extract_numbers(text)
        if number not in allowed_abs
    ]


def extract_numbers(text: str) -> list[Decimal]:
    """문장에서 수치를 뽑는다. 날짜와 기간·연령 표기 숫자는 뺀다. 한글 수사(두 배)는 수치로 보지 않는다."""
    text = unicodedata.normalize("NFC", text)
    text = PERIOD_OR_AGE.sub(" ", DATE.sub(" ", text))
    return [Decimal(match.replace(",", "")) for match in NUMBER.findall(text)]


def check_banned_phrases(texts: list[tuple[str, str]]) -> list[str]:
    """금지 표현이 있는지 본다. 띄어쓰기를 바꿔 피하지 않게 공백을 모두 지우고 비교한다."""
    reasons = []
    for name, text in texts:
        compact = re.sub(r"\s+", "", unicodedata.normalize("NFC", text))
        reasons.extend(
            f"bannedPhrases: {name}에 금지 표현 '{phrase}'"
            for phrase in BANNED_PHRASES
            if phrase.replace(" ", "") in compact
        )
    return reasons
