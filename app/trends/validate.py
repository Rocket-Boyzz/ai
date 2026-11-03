"""트렌드 해석 문장 검사(ADR 초안 2026-11-03 4절 4단계).

schema → numbers → direction → comparison → category → lowInterest → style → bannedPhrases 순서로 본다.
schema가 실패하면 나머지는 보지 않는다.
- schema: ok 항목마다 1~2문장 해석 하나, 종합 문단(overview) 2~4문장.
- numbers: 항목 해석(summary)은 그 항목의 서버 계산값·검색 수로만, 종합 문단은 종합 근거의 값으로만 대조한다.
  서버 계산값은 소수 둘째 자리라 첫째 자리로 줄여 인용하면 다른 값이다.
- direction: 항목 해석의 상승·하락 표현이 그 항목의 서버 판정(direction)과 맞는지 본다.
- comparison: 그룹에 ok 항목이 하나뿐인(순위 없음) 항목 해석에 다른 요소와 비교하는 표현이 없는지 본다.
- category: 상위 카테고리로 올라가 조회한 그룹의 수치를 원래 세부 카테고리 분야("봉지라면 분야")로 말하지 않는지 본다.
- lowInterest: 관심이 적은 항목 해석에 "변화 폭이 크게 보일 수 있다"는 주의가 있는지 본다.
- style: 필드 이름(rankInGroup, lastAvg 등)이나 영어 낱말이 문장에 섞이지 않았는지 본다.
- bannedPhrases: 판매·매출·수요·보장 같은 금지 표현. LLM이 쓴 문장만 본다(서버 고정 문장 limits는 보지 않는다).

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
OVERVIEW_SENTENCES = (2, 4)

# 금지 표현(ADR 초안 4절 4단계). 어간으로 적어 활용형("팔리는", "팔릴")과 띄어쓰기 변형을 함께 잡는다.
# 외부 관심도를 판매·수요로 바꿔 말하거나, 출시 성공을 단정하는 표현이다(AIR-013·014, ADR-017).
# 프롬프트도 이 목록을 그대로 넣어 쓴다(app/agents/trend.py).
BANNED_PHRASES = (
    "판매",
    "팔리",
    "팔릴",
    "팔린",
    "팔려",
    "팔렸",
    "매출",
    "시장 규모",
    "수요",
    "구매자",
    "구매력",
    "출시하면",
    "성공을 보장",
    "보장",
    "반드시",
    "확실히",
    "무조건",
)
# 종합 문단(overview)에만 적용하는 금지 표현. 여러 요소를 묶어 유망·추천을 판단하거나 점수·순위·평균으로
# 합치지 않게 한다(ADR-017, AIR-014). 항목 해석의 "최근 4주 평균 지수"는 서버 계산값 설명이라 적용하지 않는다.
OVERVIEW_BANNED_PHRASES = ("유망", "추천", "점수", "순위", "평균")
# 그룹에 ok 항목이 하나뿐일 때 쓰면 안 되는 비교 표현. 공백을 지우고 찾는다.
# "50대 비중이 가장 큽니다"(항목 안 비중), "지수가 가장 높았던 주"(항목 안 최고 주)는 비교가 아니라 허용한다.
COMPARISON_WORDS = ("관심이 가장", "가장 관심", "1위", "순위", "제일", "다른 요소보다")
# 관심이 적은 항목 해석에 있어야 하는 주의 표현(공백을 지우고 찾는다)
LOW_INTEREST_WARNING = "변화 폭"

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

# 추이 표현 어간. 다른 뜻과 섞이지 않게 좁은 형태로 적는다.
# - "늘"·"줄" 단독은 "늘 같은", "줄여"와 섞이므로 늘었·늘어·늘고·늘며 / 줄었·줄어·줄고·줄며만 본다.
# - "높아"·"낮아" 단독은 "비중이 높아"와 섞이므로 높아지·높아졌 / 낮아지·낮아졌만 본다.
#   "가장 높았던 주", "비중이 높습니다"는 추이가 아니라 허용한다.
UP_WORDS = (
    "상승",
    "올랐",
    "올라",
    "오르",
    "오른",
    "증가",
    "늘었",
    "늘어",
    "늘고",
    "늘며",
    "높아지",
    "높아졌",
)
DOWN_WORDS = (
    "하락",
    "내렸",
    "내려",
    "내리",
    "내린",
    "떨어",
    "감소",
    "줄었",
    "줄어",
    "줄고",
    "줄며",
    "낮아지",
    "낮아졌",
)
# 종합 문단에서 요소 하나의 구절이 끝나는 곳(쉼표·문장 끝)
CLAUSE_END = re.compile(r"[,，]|[.!?。](?=\s|$)")
# 서버 판정별로 쓰면 안 되는 추이 표현
WRONG_TREND_WORDS = {
    "up": DOWN_WORDS,
    "down": UP_WORDS,
    "flat": UP_WORDS + DOWN_WORDS,
    "undetermined": UP_WORDS + DOWN_WORDS,
}

# (groupScope, categoryName, term). product 그룹은 최종 조회 분야별로 여러 개일 수 있어 분야까지 써야
# 같은 term을 구분한다(백엔드 idea_flow.lookup_products). categoryName·term은 프롬프트에 넣은 값(태그를 지운 값)이다.
Key = tuple[str, str, str]


@dataclass(frozen=True)
class ItemRule:
    """ok 항목 하나의 검사 기준."""

    group_scope: str
    term: str  # 프롬프트에 넣은 term(태그를 지운 값)
    direction: str
    allowed: frozenset[Decimal]  # 이 항목 해석에 쓸 수 있는 수치
    low_interest: bool = False  # 같은 그룹 최고 평균의 1% 미만
    comparable: bool = True  # 그룹에 ok 항목이 둘 이상이라 순위가 있다
    # 상위 카테고리로 올라가 조회했을 때의 원래 세부 카테고리. "{이 이름} 분야"로 말하면 실패다.
    requested_category: str | None = None
    category_name: str = ""  # 그룹의 실제 조회 분야

    @property
    def key(self) -> Key:
        return (self.group_scope, self.category_name, self.term)


class Interpretation(BaseModel):
    model_config = ConfigDict(strict=True, populate_by_name=True)

    group_scope: str = Field(alias="groupScope")
    category_name: str = Field(alias="categoryName")
    term: str
    summary: str = Field(min_length=1)

    @property
    def key(self) -> Key:
        return (self.group_scope, self.category_name, self.term)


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
        return {i.key: i.summary for i in self.output.interpretations}


def validate_reply(
    reply: str | None,
    rules: list[ItemRule],
    overview_allowed: set[Decimal],
    overview_directions: dict[str, str] | None = None,
) -> TrendValidation:
    """에이전트 응답(JSON 문자열)을 검사한다.

    overview_directions는 종합 근거의 term → 추이 방향(up·down·flat)이다. 종합 문단의 방향 검사에 쓴다.
    """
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
        "direction": check_direction(output, by_key)
        + check_overview_direction(output.overview, overview_directions or {}),
        "comparison": check_comparison(output, by_key),
        "category": check_category(output, by_key),
        "lowInterest": check_low_interest(output, by_key),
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
    keys = [i.key for i in output.interpretations]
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
    low, high = OVERVIEW_SENTENCES
    if output.overview.strip() and not (low <= sentence_count(output.overview) <= high):
        reasons.append(f"schema: overview {low}~{high}문장 아님")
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
        (f"summary[{i}]", it.summary, rules[it.key].allowed)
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
        direction = rules[item.key].direction
        text = normalize(item.summary)
        reasons.extend(
            f"direction: summary[{index}]에 {direction}와 맞지 않는 표현 '{word}'"
            for word in WRONG_TREND_WORDS.get(direction, ())
            if word in text
        )
    return reasons


def check_overview_direction(overview: str, directions: dict[str, str]) -> list[str]:
    """종합 문단에서 요소 이름 뒤 구절의 첫 추이 표현이 그 요소의 판정과 반대면 실패다.

    구절은 요소 이름부터 다음 요소 이름·쉼표·문장 끝 앞까지다. 한 문장에 여러 요소를 함께 쓰는
    "트러플은 오르고 짜장은 내리는 중입니다"를 통과시키려고 문장보다 좁게 본다.
    한계: "짜장과 트러플은 올랐습니다"처럼 술어를 나눠 쓰면 앞 요소(짜장)의 구절에 추이 표현이 없어 잡지 못한다.
    """
    text = normalize(overview)
    spans = term_spans(text, directions)
    reasons = []
    for index, (start, end, term) in enumerate(spans):
        clause_end = CLAUSE_END.search(text, end)
        stop = clause_end.start() if clause_end else len(text)
        if index + 1 < len(spans):
            stop = min(stop, spans[index + 1][0])
        word = first_trend_word(text[start:stop])
        direction = directions[term]
        if word in WRONG_TREND_WORDS.get(direction, ()):
            reasons.append(
                f"direction: overview에 {direction}와 맞지 않는 표현 '{word}'"
            )
    return reasons


def first_trend_word(clause: str) -> str | None:
    """구절에서 가장 먼저 나오는 추이 표현. 그 요소의 술어로 본다.

    "봉지라면은 오르는 중이고 짜장은 내려가는 중" 처럼 검사하지 않는 이름(조회 실패한 짜장)이 구절 안에 있어도
    뒤 요소의 술어를 앞 요소 것으로 읽지 않게 첫 표현만 본다.
    """
    found = [
        (clause.find(word), word)
        for word in UP_WORDS + DOWN_WORDS
        if clause.find(word) != -1
    ]
    return min(found)[1] if found else None


def term_spans(text: str, terms: dict[str, str]) -> list[tuple[int, int, str]]:
    """문장 속 요소 이름 위치. 긴 이름부터 찾아 짧은 이름이 긴 이름 안에서 다시 잡히지 않게 한다(닭가슴살 안의 닭)."""
    spans: list[tuple[int, int, str]] = []
    for term in sorted(terms, key=len, reverse=True):
        if not term:  # 태그를 지워 빈 이름이 되면 찾지 않는다
            continue
        position = text.find(term)
        while position != -1:
            end = position + len(term)
            if not any(s < end and position < e for s, e, _ in spans):
                spans.append((position, end, term))
            position = text.find(term, end)
    return sorted(spans)


def check_comparison(output: TrendReply, rules: dict[Key, ItemRule]) -> list[str]:
    """그룹에 ok 항목이 하나뿐이면 비교할 요소가 없으므로 "관심이 가장 큽니다" 같은 비교 표현은 실패다."""
    reasons = []
    for index, item in enumerate(output.interpretations):
        if rules[item.key].comparable:
            continue
        text = compact(item.summary)
        reasons.extend(
            f"comparison: summary[{index}]에 비교할 요소가 없는데 비교 표현 '{word}'"
            for word in COMPARISON_WORDS
            if compact(word) in text
        )
    return reasons


def check_category(output: TrendReply, rules: dict[Key, ItemRule]) -> list[str]:
    """원래 세부 카테고리 이름을 수치의 분야로 쓰면 실패다. 수치는 실제 조회한 상위 분야 기준이기 때문이다.

    항목 해석은 그 항목 그룹의 이름으로, 종합 문단은 올라간 모든 그룹의 이름으로 본다.
    term 자체(예: 봉지라면)는 쓸 수 있고 "봉지라면 분야"처럼 분야로 말할 때만 잡는다.
    """
    reasons = []
    for index, item in enumerate(output.interpretations):
        requested = rules[item.key].requested_category
        if requested and compact(f"{requested}분야") in compact(item.summary):
            reasons.append(f"category: summary[{index}]에 조회하지 않은 분야 이름")
    requested_all = {
        r.requested_category for r in rules.values() if r.requested_category
    }
    if any(
        compact(f"{name}분야") in compact(output.overview) for name in requested_all
    ):
        reasons.append("category: overview에 조회하지 않은 분야 이름")
    return reasons


def check_low_interest(output: TrendReply, rules: dict[Key, ItemRule]) -> list[str]:
    """관심이 적은 항목 해석에 변화 폭이 크게 보일 수 있다는 주의가 없으면 실패다."""
    return [
        f"lowInterest: summary[{index}]에 관심이 적다는 주의 없음"
        for index, item in enumerate(output.interpretations)
        if rules[item.key].low_interest
        and compact(LOW_INTEREST_WARNING) not in compact(item.summary)
    ]


def check_style(texts: list[tuple[str, str]]) -> list[str]:
    """영문자 3자 이상이 이어지면 실패다. 필드 이름이 그대로 문장에 들어간 경우를 잡는다."""
    return [
        f"style: {name}에 영문 낱말"
        for name, text in texts
        if LATIN_WORD.search(normalize(text))
    ]


def check_banned_phrases(texts: list[tuple[str, str]]) -> list[str]:
    """금지 표현이 있는지 본다. 띄어쓰기를 바꿔 피하지 않게 공백을 모두 지우고 비교한다.

    이름이 overview인 문장은 종합 문단 전용 금지 표현(OVERVIEW_BANNED_PHRASES)도 본다.
    """
    reasons = []
    for name, text in texts:
        squeezed = compact(text)
        phrases = BANNED_PHRASES + (
            OVERVIEW_BANNED_PHRASES if name == "overview" else ()
        )
        reasons.extend(
            f"bannedPhrases: {name}에 금지 표현 '{phrase}'"
            for phrase in phrases
            if compact(phrase) in squeezed
        )
    return reasons


def normalize(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def compact(text: str) -> str:
    """NFC로 맞추고 공백 문자를 모두 지운다. 띄어쓰기를 바꿔 표현 검사를 피하지 못하게 한다."""
    return re.sub(r"\s+", "", normalize(text))
