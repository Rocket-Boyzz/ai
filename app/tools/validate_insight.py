"""인사이트 검사 도구 validate_insight. 에이전트 응답을 schema·numbers·bannedPhrases·smallSample·judgement로 검사한다(ROC-93, ROC-95).

규칙은 ai ADR 2026-11-02「인사이트 수치 대조 허용 범위와 금지 표현 목록」결정 1~4를 따른다.
- schema에 실패하면 나머지는 하지 않는다. 통과하면 나머지 검사를 모두 실행하고 실패 사유를 모두 모은다(재시도 때 LLM에 알리는 용도, ROC-97).
- 근거 존재는 별도 코드 없이 schema(evidence 1개 이상)와 numbers(evidence 지표가 집계에 있고 값이 같음)로 이미 검사된다.
- judgement는 서버 판정과 어긋난 타깃만 본다: target에 핵심 타깃 후보가 아닌 고객군이 나오면 실패다.
  결론·가격 방향이 판정과 반대인 경우는 ADR-030 미정이라 아직 검사하지 않는다.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal

from pydantic import ValidationError

from app.agents.insight import Insight
from app.rules.banned_phrases import all_banned_phrases
from app.tools.customer_groups import (
    METRICS_KEY,
    find_groups,
    key_target_candidates,
    known_groups,
    metric_group,
    small_sample_groups,
)

PASS = "pass"
FAIL = "fail"

# 문장 항목. next는 목록이라 문장마다 따로 본다.
SENTENCE_FIELDS = ("conclusion", "summary", "target", "improve", "limit", "risk")
# 소표본 고객군은 limit·next에서만 말할 수 있다. 나머지 문장 항목에서는 나오면 안 된다.
SMALL_SAMPLE_ALLOWED = ("limit", "next")

# 보이지 않는 제로폭 문자: U+200B~U+200D, U+2060, U+FEFF
ZERO_WIDTH = re.compile("[\u200b-\u200d\u2060\ufeff]")
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
# 연령대 표기(20대, 20~30대, 50대 이상)는 수치로 보지 않는다.
AGE_GROUP = re.compile(r"\d+(?:\s*~\s*\d+)?대")
# next 문장 맨 앞의 목록 번호(1. 2))
LIST_NUMBER = re.compile(r"^\s*\d+[.)]\s*")
# 쉼표 묶음(1,000)과 소수(14.6)를 숫자 하나로 본다. 앞의 부호는 값에 넣지 않는다.
# 원·배는 ROC-94 명세 4절로 추가했다(ai ADR 2026-11-02 결정 2-5 표에는 없었다): 1,863원, 1.51배.
NUMBER = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?: ?(%|명|건|회|원|배))?")
# 숫자 바로 뒤 단위. 회는 건과 같은 단위로 본다.
UNITS = {"%": "%", "명": "명", "건": "건", "회": "건", "원": "원", "배": "배"}


@dataclass(frozen=True)
class Number:
    value: Decimal
    unit: str | None  # %, 명, 건, 원, 배. 단위가 없으면 None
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
    """에이전트 응답(JSON 문자열)을 검사한다. 스키마에 실패하면 나머지 검사는 하지 않는다."""
    result = InsightValidation()
    try:
        result.insight = Insight.model_validate_json(reply or "")
    except ValidationError as exc:
        result.checks["schema"] = FAIL
        result.reasons.extend(schema_reasons(exc))
        return result
    result.checks["schema"] = PASS

    for name, check in (
        ("numbers", check_numbers),
        ("bannedPhrases", check_banned_phrases),
        ("smallSample", check_small_sample),
        ("judgement", check_judgement),
    ):
        reasons = check(result.insight, agent_input)
        result.checks[name] = FAIL if reasons else PASS
        result.reasons.extend(reasons)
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
    metrics: dict = agent_input.get(METRICS_KEY, {})
    reasons = []

    for item in insight.evidence:
        if item.metric not in metrics:
            reasons.append(f"numbers: 집계에 없는 근거 지표 '{item.metric}'")
        elif not same_value(item.value, metrics[item.metric]):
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


def check_banned_phrases(insight: Insight, agent_input: dict) -> list[str]:
    """모든 문장 항목에서 금지 표현을 찾는다. 공백을 모두 뺀 문장에 공백을 뺀 표현이 있으면 실패다. 부정문도 실패다."""
    phrases = {phrase: squash(phrase) for phrase in all_banned_phrases()}
    reasons = []
    for name, sentence in sentences(insight):
        squashed = squash(sentence)
        reasons += [
            f"bannedPhrases: {name}에 금지 표현 '{phrase}'"
            for phrase, key in phrases.items()
            if key in squashed
        ]
    return reasons


def squash(text: str) -> str:
    """NFC로 정규화하고 공백 문자(띄어쓰기·줄바꿈·NBSP 등 정규식 \\s)를 모두 뺀다.

    ADR 결정 3-2보다 넓힘(제로폭 문자 우회 방지): 제로폭 문자(ZERO_WIDTH)도 뺀다.
    """
    squashed = re.sub(r"\s+", "", unicodedata.normalize("NFC", text))
    return ZERO_WIDTH.sub("", squashed)


def check_small_sample(insight: Insight, agent_input: dict) -> list[str]:
    """소표본 고객군은 limit·next에서만 말할 수 있다. evidence 지표나 다른 문장 항목에 나오면 실패다."""
    small = small_sample_groups(agent_input)
    groups = known_groups(agent_input)
    reasons = []
    for item in insight.evidence:
        if metric_group(item.metric, small):
            reasons.append(
                f"smallSample: 근거 지표 '{item.metric}'는 소표본 고객군 지표"
            )
    for name, sentence in sentences(insight):
        if name.startswith(SMALL_SAMPLE_ALLOWED):
            continue
        reasons += [
            f"smallSample: {name}에 소표본 고객군 '{group}'"
            for group in find_groups(sentence, groups)
            if group in small
        ]
    return reasons


def check_judgement(insight: Insight, agent_input: dict) -> list[str]:
    """서버 판정과 어긋나지 않는지 본다(이번 범위: 타깃). target에 나온 고객군은 모두 핵심 타깃 후보 안에 있어야 한다."""
    candidates = key_target_candidates(agent_input)
    return [
        f"judgement: target에 핵심 타깃 후보가 아닌 고객군 '{group}'"
        for group in find_groups(insight.target, known_groups(agent_input))
        if group not in candidates
    ]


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
    """문장에 쓸 수 있는 수치를 단위별로 모은다: metrics 값, judgements[].basis의 수치, smallSampleRule의 수치.

    문장 수치는 부호를 떼고 뽑으므로(ADR 결정 2-3) metrics 값도 절댓값으로 담는다(-5 → 5).
    한계: 부호(높다·낮다 방향)는 보지 않는다. 가격 차이가 -5%일 때 '5% 높습니다'도 통과한다.
    """
    allowed: dict[str | None, set[Decimal]] = {}

    def add(value: Decimal, unit: str | None) -> None:
        allowed.setdefault(unit, set()).add(value)

    for name, value in agent_input.get(METRICS_KEY, {}).items():
        add(abs(to_decimal(value)), metric_unit(name))
    texts = [card.get("basis", "") for card in agent_input.get("judgements", [])]
    texts.append(agent_input.get("smallSampleRule", ""))
    for text in texts:
        for number in extract_numbers(text):
            add(number.value, number.unit)
    return allowed


def metric_unit(name: str) -> str | None:
    """지표 이름으로 단위를 정한다(명세 4절). 이름 끝의 (%)·(원)·(배)가 단위이고, 사람 수는 …자 수, 건수는 조회 수·가상 구매 수다.

    이름 끝에 단위 괄호가 없으면 아래 이름 끝으로 정하고, 어느 쪽도 아니면 단위 없음이다.
    """
    for mark in ("%", "원", "배"):
        if name.endswith(f"({mark})"):
            return mark
    if name.endswith(("고유 조회자 수", "고유 가상 구매자 수", "고유 노출자 수")):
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
