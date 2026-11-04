"""사실 목록과 유의할 점 코드(ADR 초안 2026-11-03 4절 그래프 2·3단계). 서버가 규칙으로 만든다. LLM은 이 목록에서 근거를 고른다.

- 사실마다 번호(F1…)와 성격(positive·negative·neutral)을 붙인다. 번호는 요청마다 새로 매긴다.
- 클릭 적음(sparse) 요소는 추이·성별·연령으로 사실을 만들지 않는다. 비교할 대상이 2개 미만이면 순위 사실을 만들지 않는다.
- 유의할 점 코드는 조건으로 서버가 고른다. 코드마다 대상과 근거 사실 번호를 함께 정한다. LLM이 더 찾은 약점은 `LLM`이다.
- 재료·형태만 비중 기반 코드(LOW_INTEREST, WEAK_IN_PRODUCT의 위쪽 절반 판정)를 갖는다. 상품 종류의 식품 비중은 중립 사실이다.
"""

from dataclasses import dataclass, field

from app.trends.facts import (
    FULL_WEEKS,
    Card,
    monthly_searches,
    searches_text,
)
from app.trends.schemas import TrendRequest
from app.trends.text import strip_tags, topic

POSITIVE, NEGATIVE, NEUTRAL = "positive", "negative", "neutral"

DOWN = "DOWN"
FEW_WEEKS = "FEW_WEEKS"
LOW_INTEREST = "LOW_INTEREST"
WEAK_IN_PRODUCT = "WEAK_IN_PRODUCT"
MISSING = "MISSING"
FEW_COMBINATION_SEARCHES = "FEW_COMBINATION_SEARCHES"
LLM = "LLM"
# LLM이 더 찾은 약점의 화면 이름
LLM_LABEL = "그 밖에 짚은 점"

# 코드와 화면 이름. label은 서버가 붙인다. 표의 순서가 약점 순서다.
CAUTION_LABELS = {
    DOWN: "내리는 요소",
    FEW_WEEKS: "값이 적은 요소",
    LOW_INTEREST: "관심이 매우 적은 요소",
    WEAK_IN_PRODUCT: "이 상품과 붙은 검색이 없거나 적은 요소",
    MISSING: "조회되지 않은 요소",
    FEW_COMBINATION_SEARCHES: "함께 찾는 검색이 적음",
}
# 조합(재료끼리) 월 검색 수의 숫자 부분이 이 값 미만이면 적다.
FEW_COMBINATION_LIMIT = 100
# 식품 안 비중이 이 % 미만이면 부정 사실이다(재료·형태).
LOW_SHARE_PCT = 10
STRUCTURAL_NOTE = "식품에서 상품 낱말 비중은 구조적으로 작게 나옴"
DIRECTION_WORDS = {"up": "오름", "down": "내림", "flat": "비슷함"}


@dataclass(frozen=True)
class Fact:
    id: str
    text: str
    polarity: str
    # 서버 문장 틀(template)이 쓰는 값. 결과에는 id·text·polarity만 낸다.
    term: str | None = None
    sentence: str = ""

    def public(self) -> dict:
        return {"id": self.id, "text": self.text, "polarity": self.polarity}


@dataclass(frozen=True)
class Caution:
    """서버가 고른 유의할 점 하나. 대상(요소·조합)마다 따로 만든다."""

    code: str
    target: str  # 프롬프트에 넣는 대상 이름
    fact_id: str  # 그 코드의 근거 사실
    term: str
    detail: str | None = None  # 합성어 이름, 조합 검색 수 같은 문장 틀용 값


@dataclass
class ElementInfo:
    """문장 검사가 쓰는 요소 정보."""

    direction: str
    sparse: bool
    share_rank: int | None
    share_n: int
    search_rank: int | None
    search_n: int


@dataclass
class Analysis:
    facts: list[Fact] = field(default_factory=list)
    cautions: list[Caution] = field(default_factory=list)
    elements: dict[str, ElementInfo] = field(default_factory=dict)
    # 합성어 이름(queriedTerm) → (요소 term, 합성어 순위)
    compounds: dict[str, tuple[str, int | None]] = field(default_factory=dict)
    # 조합 이름 → 월 검색 수가 적은가
    combinations: dict[str, bool] = field(default_factory=dict)
    # 조합 이름 → 월 검색 수 표기
    combination_texts: dict[str, str] = field(default_factory=dict)
    # 이름 → 정수 월 검색 수가 아닌 표기(조합·합성어). 문장 틀과 수치 검사용
    insight_count: int = 3

    def add(
        self,
        text: str,
        polarity: str,
        term: str | None = None,
        sentence: str = "",
    ) -> str:
        fact_id = f"F{len(self.facts) + 1}"
        self.facts.append(Fact(fact_id, text, polarity, term, sentence))
        return fact_id

    def caution(
        self,
        code: str,
        fact_id: str,
        term: str,
        target: str | None = None,
        detail: str | None = None,
    ) -> None:
        self.cautions.append(Caution(code, target or term, fact_id, term, detail))

    @property
    def codes(self) -> list[str]:
        """이번에 쓰는 코드(표 순서, 중복 없음). 출력 스키마의 code 허용 값이 된다."""
        used = {c.code for c in self.cautions}
        return [code for code in CAUTION_LABELS if code in used]

    @property
    def polarity(self) -> dict[str, str]:
        return {f.id: f.polarity for f in self.facts}


def analyse(request: TrendRequest, cards: list[Card]) -> Analysis:
    """카드(서버 계산 결과)에서 사실 목록·유의할 점 코드·검사용 정보를 만든다."""
    result = Analysis()
    elements = [c for c in cards if c.scope == "elements"]
    compounds = [c for c in cards if c.scope == "compound"]
    result.insight_count = 1 if len(elements) == 1 else 3
    share_n = sum(1 for c in elements if c.facts and c.facts["rankInFood"] is not None)
    for card in elements:
        add_element_facts(result, card, share_n)
    by_term = {c.term: c for c in elements}
    for card in compounds:
        add_compound_facts(result, request, card, by_term.get(card.term), share_n)
    add_combination_facts(result, request)
    return result


def add_element_facts(result: Analysis, card: Card, share_n: int) -> None:
    t = strip_tags(card.term)
    where = f"{strip_tags(card.category_name)} 분야"
    facts = card.facts
    if facts is None:
        if card.status == "failed":
            text = f"{t}: {where} 조회에 실패해 값을 알 수 없음"
            sentence = f"{topic(t)} 조회에 실패해 해석에서 빠졌습니다."
        else:
            text = f"{t}: {where}에서 클릭 값이 없음"
            sentence = f"{topic(t)} 조회 기간에 클릭 값이 없어 해석에서 빠졌습니다."
        result.caution(MISSING, result.add(text, NEGATIVE, t, sentence), t)
        return
    sparse, low = facts["sparse"], facts["lowInterest"]
    direction = facts["direction"]
    change = facts["changePct"]
    pct = f"({change:+}%)" if change is not None else ""
    if sparse:
        result.add(
            f"{t}: 클릭이 적어 추이·성별·연령이 흔들릴 수 있음({where}, 값 있는 주 {facts['weeksWithData']}/{FULL_WEEKS})",
            NEGATIVE,
            t,
            f"{topic(t)} 클릭이 적어 추이·성별·연령이 흔들릴 수 있습니다.",
        )
        if direction == "undetermined":
            result.caution(
                FEW_WEEKS,
                result.add(
                    f"{t}: 값 있는 주가 적어 최근 4주 추이를 판단하지 않음",
                    NEGATIVE,
                    t,
                    f"{topic(t)} 값이 있는 주가 적어 오르내림을 판단하지 않았습니다.",
                ),
                t,
            )
    else:
        # 관심이 매우 적은 요소는 변화 폭이 크게 보일 수 있으므로 추이를 중립으로 둔다.
        note = " (관심이 매우 적어 변화 폭이 크게 보일 수 있음)" if low else ""
        trend_text = (
            f"{t}: {where} 최근 4주 클릭 지수 {DIRECTION_WORDS[direction]}{pct}{note}"
        )
        moved = {
            "up": "올랐습니다",
            "down": "내렸습니다",
            "flat": "이전 4주와 비슷합니다",
        }
        sentence = f"{topic(t)} 최근 4주 클릭 지수가 {moved[direction]}."
        if direction == "up":
            polarity = NEUTRAL if low else POSITIVE
        elif direction == "down":
            polarity = NEUTRAL if low else NEGATIVE
        else:
            polarity = NEUTRAL
        trend_id = result.add(trend_text, polarity, t, sentence)
        if direction == "down":
            result.caution(DOWN, trend_id, t)
        if facts["ageTop"]:
            result.add(
                f"{t}: 클릭 비중이 큰 연령 {'·'.join(facts['ageTop'])}",
                NEUTRAL,
                t,
                f"{topic(t)} {'·'.join(facts['ageTop'])}의 클릭 비중이 큽니다.",
            )
        if facts["genderShare"]:
            gender = " · ".join(f"{k} {v}%" for k, v in facts["genderShare"].items())
            result.add(f"{t}: 클릭 성별 비중 {gender}", NEUTRAL, t)
    if facts["rankInFood"] is not None:
        add_share_fact(result, card, t, share_n)
    add_search_fact(result, card, t)
    result.elements[card.term] = ElementInfo(
        direction,
        sparse,
        facts["rankInFood"],
        share_n,
        card.search_rank,
        card.search_n,
    )


def add_share_fact(result: Analysis, card: Card, t: str, share_n: int) -> None:
    facts = card.facts
    rank, share = facts["rankInFood"], facts["shareInFood"]
    base = f"{t}: 식품 안 비중 {rank}위({share}%, 요소 {share_n}개 중)"
    if card.is_product:
        # 상품 낱말은 그 상품의 클릭만 세므로 재료와 크기를 비교하지 않는다. 중립으로만 둔다.
        result.add(
            f"{base}. {STRUCTURAL_NOTE}",
            NEUTRAL,
            t,
            f"식품에서 {t}의 비중은 {rank}위이지만 상품 낱말 비중은 구조적으로 작게 나옵니다.",
        )
        return
    if rank == 1:
        polarity = POSITIVE
    elif share < LOW_SHARE_PCT:
        polarity = NEGATIVE
    else:
        polarity = NEUTRAL
    fact_id = result.add(
        base,
        polarity,
        t,
        f"{topic(t)} 식품 안 비중이 {share_n}개 요소 중 {rank}위입니다.",
    )
    if facts["lowInterest"]:
        result.caution(LOW_INTEREST, fact_id, t)


def add_search_fact(result: Analysis, card: Card, t: str) -> None:
    text = card.facts["monthlySearches"]
    if text is None:
        return
    if card.search_rank is not None:
        result.add(
            f"{t}: 월 검색 수 {card.search_rank}위({text}, 요소 {card.search_n}개 중)",
            POSITIVE if card.search_rank == 1 else NEUTRAL,
            t,
            f"{topic(t)} 월 검색 수가 {card.search_n}개 요소 중 {card.search_rank}위입니다.",
        )
    else:
        result.add(
            f"{t}: 월 검색 수 {text}(비교할 요소 없음)",
            NEUTRAL,
            t,
            f"{topic(t)} 월 검색 수가 {text}입니다.",
        )


def add_compound_facts(
    result: Analysis,
    request: TrendRequest,
    card: Card,
    element: Card | None,
    share_n: int,
) -> None:
    t = strip_tags(card.term)
    q = strip_tags(card.queried_term)
    cat = strip_tags(card.category_name)
    qt = topic(f"'{q}'")  # '트러플라면'은
    facts = card.facts
    volume = next(
        (
            v
            for v in request.search_volume
            if v.kind == "compound" and v.term == card.queried_term
        ),
        None,
    )
    searches = monthly_searches(volume) if volume else None
    month = f", 월 검색 {searches_text(searches)}" if searches is not None else ""
    tried = ", ".join(strip_tags(x) for x in (card.tried or [card.queried_term]))
    weak = False
    if facts is None and card.status == "failed":
        result.add(f"{t}: 합성어 '{q}' 조회에 실패해 값을 알 수 없음", NEUTRAL, t)
    elif facts is None or facts["weeksWithData"] == 0:
        weak = card.status != "failed"
        result.add(
            f"{t}: 이 상품과 붙인 검색어 {qt} {cat} 분야에서 클릭 값이 없음(시도: {tried}{month})",
            NEGATIVE,
            t,
            f"이 상품에 붙인 검색어 {qt} 클릭 값이 없습니다.",
        )
    elif facts["weeksWithData"] < 3:
        weak = True
        result.add(
            f"{t}: {qt} {cat} 분야에서 값 있는 주 {facts['weeksWithData']}/{FULL_WEEKS}로 값이 적음{month}",
            NEGATIVE,
            t,
            f"이 상품에 붙인 검색어 {qt} 값이 있는 주가 적습니다.",
        )
    elif facts["sparse"]:
        weak = True
        result.add(
            f"{t}: {qt} {cat} 분야에서 값 있는 주 {facts['weeksWithData']}/{FULL_WEEKS}로 클릭이 적음{month}",
            NEGATIVE,
            t,
            f"이 상품에 붙인 검색어 {qt} 클릭이 적습니다.",
        )
    else:
        result.add(
            f"{t}: {qt} {cat} 분야에서 {FULL_WEEKS}주 내내 클릭이 있음{month}",
            POSITIVE,
            t,
            f"이 상품에 붙인 검색어 {qt} 8주 내내 클릭이 있습니다.",
        )
        direction = facts["direction"]
        if direction in DIRECTION_WORDS:
            change = facts["changePct"]
            pct = f"({change:+}%)" if change is not None else ""
            polarity = {"up": POSITIVE, "down": NEGATIVE}.get(direction, NEUTRAL)
            result.add(
                f"{t}: '{q}' 최근 4주 클릭 지수 {DIRECTION_WORDS[direction]}{pct}",
                polarity,
                t,
            )
    rank = facts["compoundRank"] if facts else None
    if rank is not None:
        result.add(
            f"{t}: {qt} {cat} 분야 합성어 중 클릭 {rank}위({facts['compoundShare']}%, 합성어 {card.rank_n}개 중)",
            POSITIVE if rank == 1 else NEUTRAL,
            t,
            f"{qt} {cat} 분야 합성어 {card.rank_n}개 중 클릭 {rank}위입니다.",
        )
    result.compounds[card.queried_term] = (card.term, rank)
    if weak and element is not None and not element.is_product and element.facts:
        ef = element.facts
        top_half = (
            ef["rankInFood"] is not None and ef["rankInFood"] <= (share_n + 1) // 2
        ) or (
            element.search_rank is not None
            and element.search_rank <= (element.search_n + 1) // 2
        )
        if top_half:
            result.caution(
                WEAK_IN_PRODUCT,
                result.add(
                    f"{t}: 재료 자체는 관심·검색이 위쪽인데 이 상품과 붙인 검색 {qt} 없거나 적음",
                    NEGATIVE,
                    t,
                    f"{topic(t)} 재료 자체의 관심은 위쪽이지만 이 상품과 붙인 검색 '{q}'로 찾는 소비자는 아직 적습니다.",
                ),
                t,
                target=f"{t}('{q}')",
                detail=q,
            )


def add_combination_facts(result: Analysis, request: TrendRequest) -> None:
    for volume in request.search_volume:
        if volume.kind != "combination":
            continue
        searches = monthly_searches(volume)
        if searches is None:
            continue
        name = strip_tags(volume.term)
        text = searches_text(searches)
        few = rank_value_number(searches) < FEW_COMBINATION_LIMIT
        result.combinations[volume.term] = few
        result.combination_texts[volume.term] = text
        fact_id = result.add(
            f"{name} 조합(재료끼리): 월 검색 {text}, {'적음' if few else '적지 않음'}",
            NEGATIVE if few else POSITIVE,
            name,
            f"{name}을 함께 찾는 검색은 한 달 {text}로 {'적습니다' if few else '적지 않습니다'}.",
        )
        if few:
            result.caution(FEW_COMBINATION_SEARCHES, fact_id, name, detail=text)


def rank_value_number(searches: int | str) -> int:
    """조합 검색 수의 숫자 부분. "20회 미만"은 20, "175회 이상"은 175다."""
    if isinstance(searches, int):
        return searches
    return int("".join(ch for ch in searches if ch.isdigit()))
