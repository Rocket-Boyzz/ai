"""트렌드 해석 문장 검사(ADR 초안 2026-11-03 4절 "검증").

고정 틀(headline·signals·cautions·nextChecks·notes)의 모든 LLM 문장에 같은 검사를 한다.
schema → numbers → direction → comparison → category → cautionTarget → style → overviewJudgement → nextChecks → bannedPhrases 순서로 본다.
schema가 실패하면 나머지는 보지 않는다.
- schema: 칸 개수·짝(signals 1~3, nextChecks 1~2, 서버 코드마다 cautions 1개, EXTRA 규칙, ok 항목마다 note 1개)과
  모든 칸이 1문장인지. 구조화 출력이 칸 구조를 막아 주지만 개수와 짝은 서버가 다시 본다.
- numbers: note는 그 항목의 서버 계산값·검색 수로만, 종합 칸은 종합 근거의 값으로만 대조한다.
  서버 계산값은 소수 둘째 자리라 첫째 자리로 줄여 인용하면 다른 값이다.
- direction: note의 상승·하락 표현이 그 항목의 서버 판정(direction)과 맞는지, 종합 칸에서 요소 이름 + 반대 방향 낱말이
  한 구절에 없는지 본다.
- comparison: 그룹에 ok 항목이 하나뿐인(순위 없음) note에 다른 요소와 비교하는 표현이 없는지 본다.
- category: 상위 카테고리로 올라가 조회한 그룹의 수치를 원래 세부 카테고리 분야("봉지라면 분야")로 말하지 않는지 본다.
  UPPER_CATEGORY 유의할 점은 그 이름을 말하는 것이 일이라 이 검사에서 뺀다.
- cautionTarget: 유의할 점 문장이 그 코드의 대상(요소·분야·조합 이름)을 하나 이상 말하는지 본다. 대상 없는 일반론을 막는다.
- style: 필드 이름(rankInGroup, lastAvg 등)이나 영어 낱말이 문장에 섞이지 않았는지 본다.
  이번 요청의 요소·조합·분야 이름(HMR, BBQ처럼 영문일 수 있다)은 검사 전에 지운다.
- overviewJudgement: headline·signals·cautions·nextChecks에 유망·추천·점수·순위·평균이 없는지 본다(note는 제외).
- nextChecks: 각 문장에 "가상 쇼핑몰"이 있는지 본다.
- bannedPhrases: 판매·매출·수요·보장 같은 금지 표현. LLM이 쓴 문장만 본다(서버 고정 문장 limits는 보지 않는다).

수치 뽑기는 인사이트 검사(ROC-93 validate_insight)와 비슷하지만 단위 대조 없이 값만 본다.
트렌드 문장의 수치는 지수·%·검색 수가 섞여 있고, 서버 계산값 목록에 없는 값이면 단위와 상관없이 틀린 값이기 때문이다.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.trends.cautions import EXTRA, UPPER_CATEGORY

PASS = "pass"
FAIL = "fail"

SIGNALS_COUNT = (1, 3)
NEXT_CHECKS_COUNT = (1, 2)
MAX_EXTRA = 1
# 다음 확인은 가상 쇼핑몰 테스트에서 확인할 것을 말한다.
VIRTUAL_MALL = "가상 쇼핑몰"

# 금지 표현(ADR 초안 4절 "검증"). 어간으로 적어 활용형("팔리는", "팔릴")과 띄어쓰기 변형을 함께 잡는다.
# 외부 관심도를 판매·수요로 바꿔 말하거나, 출시 성공을 단정하는 표현이다(AIR-013·014, ADR-017).
# 목록을 더 늘려 판단을 막지 않는다. 좋은 말만 나가는 문제는 유의할 점을 반드시 쓰게 하는 것으로 푼다.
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
# 종합 칸(headline·signals·cautions·nextChecks)에만 적용하는 금지 표현. 여러 요소를 묶어 유망·추천을 판단하거나
# 점수·순위·평균으로 합치지 않게 한다(ADR-017, AIR-014). 항목 note의 "최근 4주 평균 지수"는 서버 계산값 설명이라 적용하지 않는다.
OVERVIEW_BANNED_PHRASES = ("유망", "추천", "점수", "순위", "평균")
# 그룹에 ok 항목이 하나뿐일 때 쓰면 안 되는 비교 표현. 공백을 지우고 찾는다.
# "50대 비중이 가장 큽니다"(항목 안 비중), "지수가 가장 높았던 주"(항목 안 최고 주)는 비교가 아니라 허용한다.
COMPARISON_WORDS = ("관심이 가장", "가장 관심", "1위", "순위", "제일", "다른 요소보다")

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
# 오르는지 내리는지 말하지 않는 표현. 서버 틀 문장("오르내림을 판단하지 않았습니다")에 쓰이므로
# 추이 표현을 찾기 전에 지운다.
NEUTRAL_TREND_WORDS = ("오르내림",)
# 종합 칸에서 요소 하나의 구절이 끝나는 곳(쉼표·문장 끝)
CLAUSE_END = re.compile(r"[,，]|[.!?。](?=\s|$)")
# 서버 판정별로 쓰면 안 되는 추이 표현
WRONG_TREND_WORDS = {
    "up": DOWN_WORDS,
    "down": UP_WORDS,
    "flat": UP_WORDS + DOWN_WORDS,
    "undetermined": UP_WORDS + DOWN_WORDS,
}


@dataclass(frozen=True)
class ItemRule:
    """ok 항목 하나의 검사 기준. id는 서버가 프롬프트에 붙인 번호(e1, p1 …)다."""

    id: str
    term: str  # 프롬프트에 넣은 term(태그를 지운 값)
    direction: str
    allowed: frozenset[Decimal]  # 이 항목 note에 쓸 수 있는 수치
    comparable: bool = True  # 그룹에 ok 항목이 둘 이상이라 순위가 있다
    # 상위 카테고리로 올라가 조회했을 때의 원래 세부 카테고리. "{이 이름} 분야"로 말하면 실패다.
    requested_category: str | None = None


@dataclass(frozen=True)
class ReplyRules:
    """응답 전체의 검사 기준. 요청마다 서버가 만든다."""

    items: tuple[ItemRule, ...]
    # 이번 요청에서 서버가 고른 유의할 점 코드(EXTRA 제외)
    cautions: tuple[str, ...] = ()
    # 종합 칸에서 인용할 수 있는 수치(종합 근거의 값)
    overview_allowed: frozenset[Decimal] = frozenset()
    # 종합 근거의 term → 추이 방향. 종합 칸의 방향 검사에 쓴다.
    overview_directions: dict[str, str] = field(default_factory=dict)
    # 추이 방향을 말하지 않는 요소(값 없음·판단 안 함 등)의 이름. 종합 칸에서 이름 위치만 잡아,
    # 방향이 있는 짧은 이름(피자)이 긴 이름(닭가슴살피자) 안에서 다시 잡히지 않게 한다.
    other_terms: frozenset[str] = frozenset()
    # 코드 → 그 유의할 점 문장이 말해야 하는 이름들(요소·분야·조합). 비어 있으면 그 코드는 대상을 검사하지 않는다.
    caution_targets: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # 이번 요청의 요소·조합·분야 이름. 영문 이름(HMR)을 문장에 써도 style이 영어 낱말로 보지 않게 한다.
    known_names: frozenset[str] = frozenset()

    @property
    def requested_categories(self) -> set[str]:
        return {i.requested_category for i in self.items if i.requested_category}


class Caution(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    code: str
    text: str


class Note(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    id: str
    text: str


class TrendReply(BaseModel):
    """해석 에이전트 출력(고정 틀). 칸마다 LLM이 문장을 채운다."""

    model_config = ConfigDict(strict=True, extra="forbid", populate_by_name=True)

    headline: str
    signals: list[str]
    cautions: list[Caution]
    next_checks: list[str] = Field(alias="nextChecks")
    notes: list[Note]


@dataclass(frozen=True)
class Cell:
    """검사할 문장 하나. name은 실패 사유에 쓰는 위치다."""

    name: str
    text: str
    item_id: str | None = None  # note일 때 항목 id
    code: str | None = None  # caution일 때 코드
    is_next_check: bool = False

    @property
    def is_overview(self) -> bool:
        """note를 뺀 종합 칸(headline·signals·cautions·nextChecks)이다."""
        return self.item_id is None


@dataclass
class TrendValidation:
    checks: dict[str, str] = field(default_factory=dict)
    # 실패 사유. 응답 원문은 넣지 않고 칸 위치·수치·금지 표현만 담는다(로그·추적에 남는다).
    reasons: list[str] = field(default_factory=list)
    output: TrendReply | None = None

    @property
    def passed(self) -> bool:
        return all(result == PASS for result in self.checks.values())

    @property
    def failed_checks(self) -> list[str]:
        return [name for name, result in self.checks.items() if result == FAIL]

    @property
    def notes(self) -> dict[str, str]:
        """항목 id → note"""
        return {n.id: n.text for n in self.output.notes} if self.output else {}

    @property
    def cautions(self) -> dict[str, str]:
        """유의할 점 코드 → 문장"""
        return {c.code: c.text for c in self.output.cautions} if self.output else {}


def validate_reply(reply: str | None, rules: ReplyRules) -> TrendValidation:
    """에이전트 응답(JSON 문자열)을 검사한다."""
    result = TrendValidation()
    schema_reasons = check_schema(reply, rules, result)
    if schema_reasons:
        result.checks["schema"] = FAIL
        result.reasons.extend(schema_reasons)
        return result
    result.checks["schema"] = PASS

    cells = reply_cells(result.output)
    items = {rule.id: rule for rule in rules.items}
    checks = {
        "numbers": check_numbers(cells, items, rules),
        "direction": check_direction(cells, items, rules),
        "comparison": check_comparison(cells, items),
        "category": check_category(cells, items, rules),
        "cautionTarget": check_caution_target(cells, rules),
        "style": check_style(cells, rules.known_names),
        "overviewJudgement": check_overview_judgement(cells),
        "nextChecks": check_next_checks(cells),
        "bannedPhrases": banned_phrase_reasons([(c.name, c.text) for c in cells]),
    }
    for name, reasons in checks.items():
        result.checks[name] = FAIL if reasons else PASS
        result.reasons.extend(reasons)
    return result


def check_schema(
    reply: str | None, rules: ReplyRules, result: TrendValidation
) -> list[str]:
    """JSON 형식, 칸 개수와 짝, 칸마다 1문장인지 본다. 통과하면 result.output을 채운다."""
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
    reasons.extend(count_reasons("signals", len(output.signals), SIGNALS_COUNT))
    reasons.extend(
        count_reasons("nextChecks", len(output.next_checks), NEXT_CHECKS_COUNT)
    )
    reasons.extend(caution_reasons(output, rules))
    reasons.extend(note_reasons(output, rules))
    reasons.extend(
        f"schema: {cell.name} 1문장 아님"
        for cell in reply_cells(output)
        if sentence_count(cell.text) != 1
    )
    if not reasons:
        result.output = output
    return reasons


def count_reasons(name: str, count: int, bounds: tuple[int, int]) -> list[str]:
    low, high = bounds
    if low <= count <= high:
        return []
    return [f"schema: {name} {low}~{high}개 아님(응답 {count}개)"]


def caution_reasons(output: TrendReply, rules: ReplyRules) -> list[str]:
    """서버 코드마다 cautions가 1개, EXTRA는 1개 이하(서버 코드가 없으면 1개)다. 그 밖의 코드는 없다."""
    codes = [c.code for c in output.cautions]
    reasons = [
        f"schema: cautions에 이번에 고르지 않은 코드 {code}"
        for code in dict.fromkeys(codes)
        if code != EXTRA and code not in rules.cautions
    ]
    reasons.extend(
        f"schema: cautions의 {code}가 {codes.count(code)}개(기대 1개)"
        for code in rules.cautions
        if codes.count(code) != 1
    )
    extra = codes.count(EXTRA)
    if not rules.cautions and extra != MAX_EXTRA:
        reasons.append("schema: 서버 코드가 없으면 EXTRA가 1개 필요")
    elif extra > MAX_EXTRA:
        reasons.append(f"schema: EXTRA가 {extra}개(최대 {MAX_EXTRA}개)")
    return reasons


def note_reasons(output: TrendReply, rules: ReplyRules) -> list[str]:
    ids = [n.id for n in output.notes]
    if sorted(ids) == sorted(rule.id for rule in rules.items):
        return []
    return [f"schema: notes 불일치(기대 {len(rules.items)}개, 응답 {len(ids)}개)"]


def sentence_count(text: str) -> int:
    return sum(1 for part in SENTENCE_END.split(text) if part.strip())


def reply_cells(output: TrendReply) -> list[Cell]:
    """응답의 모든 LLM 문장."""
    return [
        Cell("headline", output.headline),
        *(Cell(f"signals[{i}]", t) for i, t in enumerate(output.signals)),
        *(Cell(f"cautions[{c.code}]", c.text, code=c.code) for c in output.cautions),
        *(
            Cell(f"nextChecks[{i}]", t, is_next_check=True)
            for i, t in enumerate(output.next_checks)
        ),
        *(Cell(f"notes[{n.id}]", n.text, item_id=n.id) for n in output.notes),
    ]


def check_numbers(
    cells: list[Cell], items: dict[str, ItemRule], rules: ReplyRules
) -> list[str]:
    """문장 속 수치가 허용 값에 있는지 본다. 부호는 떼고 값으로만 대조한다. 배수 표현은 실패다."""
    reasons = []
    for cell in cells:
        allowed = (
            rules.overview_allowed if cell.is_overview else items[cell.item_id].allowed
        )
        allowed_abs = {abs(value) for value in allowed}
        if MULTIPLIER.search(normalize(cell.text)):
            reasons.append(f"numbers: {cell.name}에 배수 표현")
        reasons.extend(
            f"numbers: {cell.name}에 서버 계산값에 없는 수치 {number}"
            for number in extract_numbers(cell.text)
            if number not in allowed_abs
        )
    return reasons


def extract_numbers(text: str) -> list[Decimal]:
    """문장에서 수치를 뽑는다. 날짜, "< 10", 기간·연령 표기 숫자는 뺀다. 한글 수사(두 배)는 수치로 보지 않는다."""
    text = normalize(text)
    for pattern in (DATE, UNDER_TEN, AGE_GROUP, WEEKS, CALENDAR):
        text = pattern.sub(" ", text)
    return [Decimal(match.replace(",", "")) for match in NUMBER.findall(text)]


def check_direction(
    cells: list[Cell], items: dict[str, ItemRule], rules: ReplyRules
) -> list[str]:
    """note의 추이 표현이 그 항목의 서버 판정과 맞는지, 종합 칸의 요소별 구절이 맞는지 본다.

    하락(down)인데 "올랐"이면 실패다.
    """
    reasons = []
    for cell in cells:
        if cell.is_overview:
            reasons.extend(
                check_overview_direction(
                    cell.name, cell.text, rules.overview_directions, rules.other_terms
                )
            )
            continue
        direction = items[cell.item_id].direction
        text = trend_text(cell.text)
        reasons.extend(
            f"direction: {cell.name}에 {direction}와 맞지 않는 표현 '{word}'"
            for word in WRONG_TREND_WORDS.get(direction, ())
            if word in text
        )
    return reasons


def check_overview_direction(
    name: str,
    text: str,
    directions: dict[str, str],
    other_terms: frozenset[str] = frozenset(),
) -> list[str]:
    """종합 칸에서 요소 이름 뒤 구절의 첫 추이 표현이 그 요소의 판정과 반대면 실패다.

    구절은 요소 이름부터 다음 요소 이름·쉼표·문장 끝 앞까지다. 한 문장에 여러 요소를 함께 쓰는
    "트러플은 오르고 짜장은 내리는 중입니다"를 통과시키려고 문장보다 좁게 본다.
    한계: "짜장과 트러플은 올랐습니다"처럼 술어를 나눠 쓰면 앞 요소(짜장)의 구절에 추이 표현이 없어 잡지 못한다.
    """
    text = trend_text(text)
    # 방향이 없는 요소(other_terms)도 이름 위치를 잡아 두되 검사하지는 않는다.
    terms = {**dict.fromkeys(other_terms, ""), **directions}
    spans = term_spans(text, terms)
    reasons = []
    for index, (start, end, term) in enumerate(spans):
        direction = terms[term]
        if direction not in WRONG_TREND_WORDS:
            continue
        clause_end = CLAUSE_END.search(text, end)
        stop = clause_end.start() if clause_end else len(text)
        if index + 1 < len(spans):
            stop = min(stop, spans[index + 1][0])
        word = first_trend_word(text[start:stop])
        if word in WRONG_TREND_WORDS[direction]:
            reasons.append(f"direction: {name}에 {direction}와 맞지 않는 표현 '{word}'")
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


def trend_text(text: str) -> str:
    """추이 표현을 찾기 전에 NFC로 맞추고, 방향을 말하지 않는 표현(오르내림)을 지운다."""
    text = normalize(text)
    for word in NEUTRAL_TREND_WORDS:
        text = text.replace(word, "")
    return text


def check_comparison(cells: list[Cell], items: dict[str, ItemRule]) -> list[str]:
    """그룹에 ok 항목이 하나뿐이면 비교할 요소가 없으므로 "관심이 가장 큽니다" 같은 비교 표현은 실패다."""
    reasons = []
    for cell in cells:
        if cell.is_overview or items[cell.item_id].comparable:
            continue
        text = compact(cell.text)
        reasons.extend(
            f"comparison: {cell.name}에 비교할 요소가 없는데 비교 표현 '{word}'"
            for word in COMPARISON_WORDS
            if compact(word) in text
        )
    return reasons


def check_category(
    cells: list[Cell], items: dict[str, ItemRule], rules: ReplyRules
) -> list[str]:
    """원래 세부 카테고리 이름을 수치의 분야로 쓰면 실패다. 수치는 실제 조회한 상위 분야 기준이기 때문이다.

    note는 그 항목 그룹의 이름으로, 종합 칸은 올라간 모든 그룹의 이름으로 본다.
    term 자체(예: 봉지라면)는 쓸 수 있고 "봉지라면 분야"처럼 분야로 말할 때만 잡는다.
    UPPER_CATEGORY 유의할 점은 "봉지라면 분야 데이터가 부족해 라면 분야 기준으로 보았다"고 말하는 문장이라 뺀다.
    """
    reasons = []
    requested_all = rules.requested_categories
    for cell in cells:
        if cell.code == UPPER_CATEGORY:
            continue
        names = (
            requested_all
            if cell.is_overview
            else {items[cell.item_id].requested_category} - {None}
        )
        if any(compact(f"{name}분야") in compact(cell.text) for name in names):
            reasons.append(f"category: {cell.name}에 조회하지 않은 분야 이름")
    return reasons


def check_caution_target(cells: list[Cell], rules: ReplyRules) -> list[str]:
    """유의할 점 문장에 그 코드의 대상 이름이 하나도 없으면 실패다. 이름은 공백을 지우고 비교한다."""
    reasons = []
    for cell in cells:
        names = rules.caution_targets.get(cell.code or "")
        if not names:
            continue
        squeezed = compact(cell.text)
        if not any(compact(name) in squeezed for name in names):
            reasons.append(f"cautionTarget: {cell.name}에 대상 이름 없음")
    return reasons


def check_style(
    cells: list[Cell], known_names: frozenset[str] = frozenset()
) -> list[str]:
    """영문자 3자 이상이 이어지면 실패다. 필드 이름이 그대로 문장에 들어간 경우를 잡는다.

    이번 요청의 요소·조합·분야 이름은 먼저 지운다(영문 이름 HMR을 쓴 것은 필드 이름이 아니다).
    이름 글자 사이의 띄어쓰기가 달라도 같은 이름으로 본다.
    """
    names = sorted(
        (normalize(name) for name in known_names if LATIN_WORD.search(name)),
        key=len,
        reverse=True,
    )
    pattern = (
        re.compile("|".join(r"\s*".join(map(re.escape, name)) for name in names))
        if names
        else None
    )
    reasons = []
    for cell in cells:
        text = normalize(cell.text)
        if pattern:
            text = pattern.sub(" ", text)
        if LATIN_WORD.search(text):
            reasons.append(f"style: {cell.name}에 영문 낱말")
    return reasons


def check_overview_judgement(cells: list[Cell]) -> list[str]:
    """종합 칸에 유망·추천·점수·순위·평균이 있으면 실패다. note는 보지 않는다."""
    reasons = []
    for cell in cells:
        if not cell.is_overview:
            continue
        squeezed = compact(cell.text)
        reasons.extend(
            f"overviewJudgement: {cell.name}에 판단·합산 표현 '{phrase}'"
            for phrase in OVERVIEW_BANNED_PHRASES
            if compact(phrase) in squeezed
        )
    return reasons


def check_next_checks(cells: list[Cell]) -> list[str]:
    """다음 확인 문장마다 "가상 쇼핑몰"이 있어야 한다. 띄어쓰기는 맞춰야 한다."""
    return [
        f"nextChecks: {cell.name}에 '{VIRTUAL_MALL}' 없음"
        for cell in cells
        if cell.is_next_check and VIRTUAL_MALL not in normalize(cell.text)
    ]


def banned_phrase_reasons(texts: list[tuple[str, str]]) -> list[str]:
    """금지 표현이 있는지 본다. 띄어쓰기를 바꿔 피하지 않게 공백을 모두 지우고 비교한다."""
    reasons = []
    for name, text in texts:
        squeezed = compact(text)
        reasons.extend(
            f"bannedPhrases: {name}에 금지 표현 '{phrase}'"
            for phrase in BANNED_PHRASES
            if compact(phrase) in squeezed
        )
    return reasons


def normalize(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def compact(text: str) -> str:
    """NFC로 맞추고 공백 문자를 모두 지운다. 띄어쓰기를 바꿔 표현 검사를 피하지 못하게 한다."""
    return re.sub(r"\s+", "", normalize(text))
