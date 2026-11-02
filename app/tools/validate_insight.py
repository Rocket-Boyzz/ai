"""인사이트 검사 도구 validate_insight. 에이전트 응답을 스키마(schema)·수치(numbers) 순서로 검사한다(ROC-93).

규칙은 ai ADR 2026-11-02「인사이트 수치 대조 허용 범위와 금지 표현 목록」결정 1·2를 따른다.
금지 표현(bannedPhrases)·소표본(smallSample) 검사는 ROC-95에서 더한다.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal

from pydantic import ValidationError

from app.agents.insight import Insight

PASS = "pass"
FAIL = "fail"

# 문장 항목. next는 목록이라 문장마다 따로 본다.
SENTENCE_FIELDS = ("conclusion", "summary", "target", "improve", "limit", "risk")

ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
# 연령대 표기(20대, 20~30대, 50대 이상)는 수치로 보지 않는다.
AGE_GROUP = re.compile(r"\d+(?:\s*~\s*\d+)?대")
# next 문장 맨 앞의 목록 번호(1. 2))
LIST_NUMBER = re.compile(r"^\s*\d+[.)]\s*")
# 쉼표 묶음(1,000)과 소수(14.6)를 숫자 하나로 본다. 앞의 부호는 값에 넣지 않는다.
NUMBER = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?: ?(%|명|건|회))?")
# 숫자 바로 뒤 단위. 회는 건과 같은 단위로 본다.
UNITS = {"%": "%", "명": "명", "건": "건", "회": "건"}


@dataclass(frozen=True)
class Number:
    value: Decimal
    unit: str | None  # %, 명, 건. 단위가 없으면 None
    text: str  # 문장에 쓰인 그대로(실패 사유에 씀)


@dataclass
class InsightValidation:
    checks: dict[str, str] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    insight: Insight | None = None

    @property
    def passed(self) -> bool:
        return all(result == PASS for result in self.checks.values())


def validate_insight(reply: str, agent_input: dict) -> InsightValidation:
    """에이전트 응답(JSON 문자열)을 검사한다. 스키마에 실패하면 수치 검사는 하지 않는다."""
    result = InsightValidation()
    try:
        result.insight = Insight.model_validate_json(reply or "")
    except ValidationError as exc:
        result.checks["schema"] = FAIL
        result.reasons.extend(schema_reasons(exc))
        return result
    result.checks["schema"] = PASS

    number_reasons = check_numbers(result.insight, agent_input)
    result.checks["numbers"] = FAIL if number_reasons else PASS
    result.reasons.extend(number_reasons)
    return result


def schema_reasons(exc: ValidationError) -> list[str]:
    """실패한 필드 위치와 오류 종류만 남긴다. ValidationError 메시지에는 응답 원문이 들어가 로그·결과에 남기지 않는다."""
    errors = exc.errors(include_input=False, include_url=False)
    return [
        f"schema: {'.'.join(map(str, e['loc'])) or '(root)'} {e['type']}"
        for e in errors
    ]


def check_numbers(insight: Insight, agent_input: dict) -> list[str]:
    """evidence는 지표 이름과 값을, 문장 항목은 문장 속 수치가 허용 값에 있는지 대조한다. 실패 사유 목록을 돌려준다."""
    metrics: dict = agent_input.get("지표", {})
    reasons = []

    for item in insight.evidence:
        if item.metric not in metrics:
            reasons.append(f"numbers: 집계에 없는 근거 지표 '{item.metric}'")
        elif metrics[item.metric] is None or not same_value(
            item.value, metrics[item.metric]
        ):
            reasons.append(
                f"numbers: 근거 지표 '{item.metric}' 값 다름(인용 {item.value}, 집계 {metrics[item.metric]})"
            )

    allowed = allowed_numbers(agent_input)
    any_unit = set().union(*allowed.values())
    for name, sentence in sentences(insight):
        for number in extract_numbers(sentence):
            candidates = allowed.get(number.unit, set()) if number.unit else any_unit
            if number.value not in candidates:
                reasons.append(f"numbers: {name}에 집계에 없는 수치 '{number.text}'")
    return reasons


def sentences(insight: Insight) -> list[tuple[str, str]]:
    """(항목 이름, 문장) 목록. next는 맨 앞 목록 번호를 뗀다."""
    items = [(name, getattr(insight, name)) for name in SENTENCE_FIELDS]
    items += [
        (f"next[{i}]", LIST_NUMBER.sub("", text, count=1))
        for i, text in enumerate(insight.next)
    ]
    return items


def extract_numbers(text: str) -> list[Number]:
    """문장에서 수치를 뽑는다. ISO 날짜와 연령대 표기는 뺀다. 한글 수사(두 배)는 수치로 보지 않는다."""
    text = unicodedata.normalize("NFC", text)
    text = AGE_GROUP.sub(" ", ISO_DATE.sub(" ", text))
    return [
        Number(
            value=Decimal(integer.replace(",", "") + (fraction or "")),
            unit=UNITS[unit] if unit else None,
            text=match.group(0),
        )
        for match in NUMBER.finditer(text)
        for integer, fraction, unit in [match.groups()]
    ]


def allowed_numbers(agent_input: dict) -> dict[str | None, set[Decimal]]:
    """문장에 쓸 수 있는 수치를 단위별로 모은다: 지표 값, 서버 판정 basis의 수치, 소표본 기준."""
    allowed: dict[str | None, set[Decimal]] = {}

    def add(value: Decimal, unit: str | None) -> None:
        allowed.setdefault(unit, set()).add(value)

    for name, value in agent_input.get("지표", {}).items():
        if value is not None:
            add(to_decimal(value), metric_unit(name))
    texts = [j.get("basis", "") for j in agent_input.get("서버 판정", {}).values()]
    texts.append(agent_input.get("소표본 기준", ""))
    for text in texts:
        for number in extract_numbers(text):
            add(number.value, number.unit)
    return allowed


def metric_unit(name: str) -> str | None:
    """지표 이름으로 단위를 정한다. 고유 조회자 수는 '조회 수'로 끝나지 않으므로 먼저 본다."""
    if "(%)" in name:
        return "%"
    if name.endswith(("고유 조회자 수", "고유 가상 구매자 수")):
        return "명"
    if name.endswith(("조회 수", "가상 구매 수")):
        return "건"
    return None


def same_value(cited: float, actual: float) -> bool:
    """표기 차이(15와 15.0)만 같은 값으로 본다. 허용 오차는 없다."""
    return to_decimal(cited) == to_decimal(actual)


def to_decimal(value: float) -> Decimal:
    # float를 바로 Decimal로 바꾸면 2진 오차(14.6 → 14.599…)가 붙으므로 문자열을 거친다.
    return Decimal(str(value))
