"""트렌드 해석 문장 검사(ADR 초안 2026-11-03 4절 4단계).

schema → numbers → direction → style → bannedPhrases 순서로 본다. schema가 실패하면 나머지는 보지 않는다.
- numbers: 항목 해석(summary)은 그 항목의 서버 계산값·검색 수로만, 전체 요약(overview)은 요청 전체 값으로 대조한다.
- direction: 항목 해석의 상승·하락 표현이 그 항목의 서버 판정(direction)과 맞는지 본다.
- style: 필드 이름(rankInGroup, lastAvg 등)이나 영어 낱말이 문장에 섞이지 않았는지 본다.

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

MAX_SUMMARY_SENTENCES = 2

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
# 검색광고의 "< 10" 표기. 값이 아니라 '10 미만'이라는 표시라 수치로 보지 않는다.
UNDER_TEN = re.compile(r"<\s*10(?![\d.])")
# 배수는 서버가 계산하지 않는 값이라 쓰면 실패다.
MULTIPLIER = re.compile(r"\d+(?:\.\d+)?\s*배")
# 연령 구간 표기(30대, 30·40대, 10~20대, 60대 이상). 10~60대만 연령으로 본다.
AGE_GROUP = re.compile(r"(?<![\d.])[1-6]0(?:\s*[~∼·,\-]\s*[1-6]0)*대")
# 기간 표기(4주, 8주 중 6주, 4~5주). 정수만 기간으로 본다(4.5주는 수치).
WEEKS = re.compile(r"(?<![\d.])\d+(?:\s*[~∼\-]\s*\d+)?주")
# 날짜 표기(3개월, 2026년, 10월, 5일)
CALENDAR = re.compile(r"(?<![\d.])\d+(?:개월|년|월|일)")
# 쉼표 묶음(27,590)과 소수(25.6)를 숫자 하나로 본다. 앞의 부호(−15.2)는 값에 넣지 않는다.
NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
# 필드 이름(rankInGroup, direction)·영어 낱말. PC 같은 두 글자 약어는 허용한다.
LATIN_WORD = re.compile(r"[A-Za-z]{3,}")
# 문장 끝. 소수점(25.6)은 뒤에 공백이 없으므로 문장 끝으로 보지 않는다.
SENTENCE_END = re.compile(r"[.!?。](?=\s|$)")

UP_WORDS = ("상승", "올랐", "올라")
DOWN_WORDS = ("하락", "내렸", "내려", "떨어")
# 서버 판정별로 쓰면 안 되는 추이 표현
WRONG_TREND_WORDS = {
    "up": DOWN_WORDS,
    "down": UP_WORDS,
    "flat": UP_WORDS + DOWN_WORDS,
    "undetermined": UP_WORDS + DOWN_WORDS,
}

Key = tuple[str, str]  # (groupScope, term)


@dataclass(frozen=True)
class ItemRule:
    """ok 항목 하나의 검사 기준."""

    group_scope: str
    term: str  # 프롬프트에 넣은 term(태그를 지운 값)
    direction: str
    allowed: frozenset[Decimal]  # 이 항목 해석에 쓸 수 있는 수치

    @property
    def key(self) -> Key:
        return (self.group_scope, self.term)


class Interpretation(BaseModel):
    model_config = ConfigDict(strict=True, populate_by_name=True)

    group_scope: str = Field(alias="groupScope")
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
    # 실패 사유. 응답 원문은 넣지 않고 항목 위치·수치·금지 표현만 담는다(로그·추적에 남는다).
    reasons: list[str] = field(default_factory=list)
    output: TrendReply | None = None

    @property
    def passed(self) -> bool:
        return all(result == PASS for result in self.checks.values())

    @property
    def failed_checks(self) -> list[str]:
        return [name for name, result in self.checks.items() if result == FAIL]

    @property
    def summaries(self) -> dict[Key, str]:
        if self.output is None:
            return {}
        return {(i.group_scope, i.term): i.summary for i in self.output.interpretations}


def validate_reply(
    reply: str | None, rules: list[ItemRule], overview_allowed: set[Decimal]
) -> TrendValidation:
    """에이전트 응답(JSON 문자열)을 검사한다."""
    result = TrendValidation()
    schema_reasons = check_schema(reply, rules, result)
    if schema_reasons:
        result.checks["schema"] = FAIL
        result.reasons.extend(schema_reasons)
        return result
    result.checks["schema"] = PASS

    output = result.output
    by_key = {rule.key: rule for rule in rules}
    texts = sentences(output)
    checks = {
        "numbers": check_numbers(output, by_key, overview_allowed),
        "direction": check_direction(output, by_key),
        "style": check_style(texts),
        "bannedPhrases": check_banned_phrases(texts),
    }
    for name, reasons in checks.items():
        result.checks[name] = FAIL if reasons else PASS
        result.reasons.extend(reasons)
    return result


def check_schema(
    reply: str | None, rules: list[ItemRule], result: TrendValidation
) -> list[str]:
    """JSON 형식과, ok 항목마다 1~2문장 해석이 정확히 하나인지 본다. 통과하면 result.output을 채운다."""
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
    keys = [(i.group_scope, i.term) for i in output.interpretations]
    if sorted(keys) != sorted(rule.key for rule in rules):
        reasons.append(
            f"schema: 해석 항목 불일치(기대 {len(rules)}개, 응답 {len(keys)}개)"
        )
    if any(not i.summary.strip() for i in output.interpretations) or not (
        output.overview.strip()
    ):
        reasons.append("schema: 빈 문장")
    reasons.extend(
        f"schema: summary[{index}] {MAX_SUMMARY_SENTENCES}문장 초과"
        for index, item in enumerate(output.interpretations)
        if sentence_count(item.summary) > MAX_SUMMARY_SENTENCES
    )
    if not reasons:
        result.output = output
    return reasons


def sentence_count(text: str) -> int:
    return sum(1 for part in SENTENCE_END.split(text) if part.strip())


def sentences(output: TrendReply) -> list[tuple[str, str]]:
    """(항목 위치, 문장) 목록. 위치는 실패 사유에 쓴다."""
    items = [
        (f"summary[{i}]", it.summary) for i, it in enumerate(output.interpretations)
    ]
    return [*items, ("overview", output.overview)]


def check_numbers(
    output: TrendReply, rules: dict[Key, ItemRule], overview_allowed: set[Decimal]
) -> list[str]:
    """문장 속 수치가 허용 값에 있는지 본다. 부호는 떼고 값으로만 대조한다. 배수 표현은 실패다."""
    targets = [
        (f"summary[{i}]", it.summary, rules[(it.group_scope, it.term)].allowed)
        for i, it in enumerate(output.interpretations)
    ]
    targets.append(("overview", output.overview, frozenset(overview_allowed)))
    reasons = []
    for name, text, allowed in targets:
        allowed_abs = {abs(value) for value in allowed}
        if MULTIPLIER.search(normalize(text)):
            reasons.append(f"numbers: {name}에 배수 표현")
        reasons.extend(
            f"numbers: {name}에 서버 계산값에 없는 수치 {number}"
            for number in extract_numbers(text)
            if number not in allowed_abs
        )
    return reasons


def extract_numbers(text: str) -> list[Decimal]:
    """문장에서 수치를 뽑는다. 날짜, "< 10", 기간·연령 표기 숫자는 뺀다. 한글 수사(두 배)는 수치로 보지 않는다."""
    text = normalize(text)
    for pattern in (DATE, UNDER_TEN, AGE_GROUP, WEEKS, CALENDAR):
        text = pattern.sub(" ", text)
    return [Decimal(match.replace(",", "")) for match in NUMBER.findall(text)]


def check_direction(output: TrendReply, rules: dict[Key, ItemRule]) -> list[str]:
    """항목 해석의 추이 표현이 서버 판정과 맞는지 본다. 하락(down)인데 "올랐"이면 실패다."""
    reasons = []
    for index, item in enumerate(output.interpretations):
        direction = rules[(item.group_scope, item.term)].direction
        text = normalize(item.summary)
        reasons.extend(
            f"direction: summary[{index}]에 {direction}와 맞지 않는 표현 '{word}'"
            for word in WRONG_TREND_WORDS.get(direction, ())
            if word in text
        )
    return reasons


def check_style(texts: list[tuple[str, str]]) -> list[str]:
    """영문자 3자 이상이 이어지면 실패다. 필드 이름이 그대로 문장에 들어간 경우를 잡는다."""
    return [
        f"style: {name}에 영문 낱말"
        for name, text in texts
        if LATIN_WORD.search(normalize(text))
    ]


def check_banned_phrases(texts: list[tuple[str, str]]) -> list[str]:
    """금지 표현이 있는지 본다. 띄어쓰기를 바꿔 피하지 않게 공백을 모두 지우고 비교한다."""
    reasons = []
    for name, text in texts:
        compact = re.sub(r"\s+", "", normalize(text))
        reasons.extend(
            f"bannedPhrases: {name}에 금지 표현 '{phrase}'"
            for phrase in BANNED_PHRASES
            if phrase.replace(" ", "") in compact
        )
    return reasons


def normalize(text: str) -> str:
    return unicodedata.normalize("NFC", text)
