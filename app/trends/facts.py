"""트렌드 해석의 서버 계산(ADR 초안 2026-11-03 4절 그래프 1단계). LLM 없이 요청 값만으로 계산하는 순수 함수다.

- ok인 항목만 계산한다. no_data·failed는 계산하지 않고 0으로 채우지 않는다(AIR-013).
- 값이 없는 주는 빠진 주로 본다. 평균·추이에 0으로 넣지 않는다.
- 결과 숫자는 소수 둘째 자리로 사사오입(ROUND_HALF_UP)한다. 계산은 네이버 원값(반올림 전)으로 한다.
  지수는 같은 요청 안 최고값을 100으로 둔 비례값이라, 작은 값(0.61 등)도 둘째 자리까지 내야 서로 구분된다.
- 기준값(±10%, 앞·뒤 4주에 3주 이상, 클릭 적음 8주 미만·연령 6구간 미만, 관심 적음 1%)은 ADR 초안의 제안값이다.
- 항목끼리 비교(식품 안 비중·순위, 합성어 순위)는 같은 그룹(같은 요청) 안에서만 한다.
- 비중 기반 판정(관심 적음)은 재료·형태만 본다. 상품 종류의 식품 안 비중은 구조적으로 작다(ADR 초안 3절).
"""

import logging
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.trends.schemas import (
    UNDER_TEN,
    BaseItem,
    CompoundGroup,
    ElementsGroup,
    Period,
    SearchVolume,
    TrendRequest,
)

HALF_WEEKS = 4  # 최근 4주와 그 앞 4주를 비교한다
MIN_WEEKS_PER_HALF = 3  # 앞·뒤 4주에 값이 이만큼 있어야 추이를 판단한다
DIRECTION_THRESHOLD_PCT = Decimal(10)
TWO_DECIMALS = Decimal("0.01")
# 값 있는 주가 이보다 적거나 연령 구간이 6개보다 적으면 클릭 적음(sparse)이다.
FULL_WEEKS = 8
AGE_BUCKETS = 6
# 식품 안 최고 평균의 이 비율 미만이면 관심이 적은 재료·형태다. 클릭 자체가 적어 변화율이 크게 튈 수 있다.
LOW_INTEREST_RATIO = Decimal("0.01")
# 순위는 비교할 항목이 둘 이상일 때만 낸다. 혼자면 "가장 크다"가 의미 없다.
MIN_ITEMS_FOR_RANK = 2
# 합성어 순위는 값 있는 주가 이만큼 이상인 합성어끼리 비교한다.
MIN_WEEKS_FOR_COMPOUND_RANK = 3

# 검색광고 월 검색 수 합계 표기. "< 10"은 0~9라 추정하지 않고 숫자 쪽을 아래 기준으로 둔다.
SEARCHES_AT_LEAST = "{}회 이상"
# PC·모바일 모두 "< 10"이면 합계는 20 미만이다.
SEARCHES_BOTH_UNDER_TEN = "20회 미만"
SEARCHES_BOUND = re.compile(r"^(\d+)회 (이상|미만)$")

GENDER_LABELS = {"f": "여", "m": "남"}
# 네이버 6구간을 그대로 쓴다. 서비스 5구간과 섞지 않는다(ADR-027).
AGE_LABELS = {
    "10": "10대",
    "20": "20대",
    "30": "30대",
    "40": "40대",
    "50": "50대",
    "60": "60대 이상",
}
AGE_TOP_COUNT = 2

logger = logging.getLogger(__name__)


@dataclass
class Card:
    """항목 하나(요소 또는 합성어)의 서버 계산 결과. facts는 ok가 아니면 None이다."""

    scope: str  # elements | compound
    category_name: str
    term: str
    queried_term: str
    type: str
    status: str
    facts: dict | None
    product_term: str | None = None  # compound만
    tried: list[str] | None = None  # compound만
    # 기간의 주마다 {period, ratio}. 값 없는 주는 ratio가 None이다. ok가 아니면 비어 있다(화면 주별 그래프용).
    weekly: list[dict] = field(default_factory=list)
    # 반올림 전 기간 평균. 비중·관심 적음 판단에만 쓰고 결과에는 내지 않는다.
    raw_average: Decimal | None = None
    # elements만: 요소끼리 월 검색 수 순위와 비교한 요소 수(둘 이상일 때만). facts에는 넣지 않는다.
    search_rank: int | None = None
    search_n: int = 0
    # compound만: 합성어 순위를 낸 합성어 수(둘 이상일 때만). facts에는 넣지 않는다.
    rank_n: int = 0

    @property
    def is_product(self) -> bool:
        return self.type == "product"


def build_cards(request: TrendRequest) -> list[Card]:
    """요청의 모든 항목을 요청 순서대로 계산한다. 순위·비중은 같은 그룹 안에서만 본다."""
    element_volumes = {v.term: v for v in request.search_volume if v.kind == "element"}
    compound_volumes = {
        v.term: v for v in request.search_volume if v.kind == "compound"
    }
    cards: list[Card] = []
    for group in request.groups:
        group_cards = []
        for item in group.items:
            is_compound = isinstance(group, CompoundGroup)
            volume = (compound_volumes if is_compound else element_volumes).get(
                item.queried_term if is_compound else item.term
            )
            card = Card(
                scope=group.scope,
                category_name=group.category_name,
                term=item.term,
                queried_term=item.queried_term,
                type=item.type,
                status=item.status,
                facts=None,
                product_term=group.product_term if is_compound else None,
                tried=list(item.tried) if is_compound else None,
            )
            weeks = weekly_values(item, request.period) if item.status == "ok" else {}
            if item.status == "ok" and not weeks:
                # ok인데 기간 안 주별 값이 없으면(모두 기간 밖) 값 없음으로 다룬다. 요청 전체를 400으로
                # 거절하면 다른 요소 해석까지 못 보므로 이 항목만 no_data로 바꾸고 건수만 남긴다(term은 남기지 않는다).
                logger.warning("기간 안 주별 값이 없는 ok 항목을 no_data로 다룸")
                card.status = "no_data"
            elif item.status == "ok":
                card.facts = item_facts(
                    item,
                    weeks,
                    request.period,
                    monthly_text(volume),
                    is_compound,
                )
                card.raw_average = average(list(weeks.values()))
                card.weekly = weekly_series(weeks, request.period)
            group_cards.append(card)
        if isinstance(group, ElementsGroup):
            share_in_food(group_cards)
            rank_by_searches(group_cards, element_volumes)
        else:
            rank_compounds(group_cards)
        cards.extend(group_cards)
    return cards


def item_facts(
    item: BaseItem,
    weeks: dict[int, Decimal],
    period: Period,
    monthly: str | None,
    is_compound: bool,
) -> dict:
    values = list(weeks.values())
    peak_index = max(weeks, key=lambda i: weeks[i])
    age = shares(
        [(p.group, p.ratio) for p in item.age if in_period(p.period, period)],
        AGE_LABELS,
    )
    gender = shares(
        [(p.group, p.ratio) for p in item.gender if in_period(p.period, period)],
        GENDER_LABELS,
    )
    # 연령 구간이 6개보다 적으면 클릭 적음이다. 연령을 조회하지 않았거나(합성어, 호출 실패) 값이 없으면 보지 않는다.
    sparse = len(values) < FULL_WEEKS or bool(age and len(age) < AGE_BUCKETS)
    facts = {
        "weeksWithData": len(values),
        "average": round2(average(values)),
        **direction(weeks, week_count(period)),
        "peakPeriod": week_start(peak_index, period),
        "peakRatio": round2(weeks[peak_index]),
    }
    if is_compound:
        facts |= {"sparse": sparse, "compoundRank": None, "compoundShare": None}
    else:
        facts |= {
            "shareInFood": None,  # share_in_food가 채운다
            "rankInFood": None,
            "lowInterest": False,
            "sparse": sparse,
            "genderShare": gender,
            "ageShare": age,
            "ageTop": top_groups(age, AGE_TOP_COUNT) if age else None,
        }
    facts["monthlySearches"] = monthly
    return facts


def average(values: list[Decimal]) -> Decimal | None:
    return sum(values) / len(values) if values else None


def weekly_values(item: BaseItem, period: Period) -> dict[int, Decimal]:
    """기간 안의 주별 값을 주 번호(기간 시작 주가 0)로 묶는다. 기간 밖의 주는 뺀다.

    같은 주에 값이 둘 이상 오면 처음 값을 쓰고, 버린 건수만 로그에 남긴다(검색어는 남기지 않는다).
    """
    weeks: dict[int, Decimal] = {}
    duplicates = 0
    for point in item.weekly:
        if not in_period(point.period, period):
            continue
        index = week_index(point.period, period)
        if index in weeks:
            duplicates += 1
            continue
        weeks[index] = to_decimal(point.ratio)
    if duplicates:
        logger.warning("같은 주의 중복 값을 버림 duplicates=%d", duplicates)
    return dict(sorted(weeks.items()))


def weekly_series(weeks: dict[int, Decimal], period: Period) -> list[dict]:
    """화면 주별 그래프용. 기간의 모든 주를 순서대로 내고, 값이 없는 주는 0이 아니라 None으로 둔다."""
    return [
        {"period": week_start(index, period), "ratio": round2(weeks.get(index))}
        for index in range(week_count(period))
    ]


def week_index(day: date, period: Period) -> int:
    # 네이버 주 단위 값의 period는 그 주의 시작일이다. 기간 시작일 기준 몇째 주인지로 앞·뒤 4주를 나눈다.
    return (day - period.start_date).days // 7


def week_count(period: Period) -> int:
    return week_index(period.end_date, period) + 1


def week_start(index: int, period: Period) -> str:
    return date.fromordinal(period.start_date.toordinal() + index * 7).isoformat()


def in_period(day: date, period: Period) -> bool:
    return period.start_date <= day <= period.end_date


def direction(weeks: dict[int, Decimal], total_weeks: int) -> dict:
    """마지막 4주 평균과 그 앞 4주 평균을 비교한다. 각각 3주 이상 값이 없으면 판단하지 않는다.

    판단하지 않을 때는 변화율·평균도 내지 않는다(적은 주로 낸 변화율이 인용되지 않게).
    """
    last_from = total_weeks - HALF_WEEKS
    prev = [v for i, v in weeks.items() if last_from - HALF_WEEKS <= i < last_from]
    last = [v for i, v in weeks.items() if i >= last_from]
    if len(prev) < MIN_WEEKS_PER_HALF or len(last) < MIN_WEEKS_PER_HALF:
        return {
            "direction": "undetermined",
            "changePct": None,
            "prevAvg": None,
            "lastAvg": None,
        }
    prev_avg = average(prev)
    last_avg = average(last)
    # 앞 4주가 모두 0이면 변화율을 낼 수 없다. 뒤 4주에 값이 있으면 오른 것으로 본다.
    change = (last_avg - prev_avg) / prev_avg * 100 if prev_avg else None
    return {
        "direction": direction_label(change, last_avg),
        "changePct": round2(change),
        "prevAvg": round2(prev_avg),
        "lastAvg": round2(last_avg),
    }


def direction_label(change: Decimal | None, last_avg: Decimal) -> str:
    if change is None:
        return "up" if last_avg > 0 else "flat"
    if change > DIRECTION_THRESHOLD_PCT:
        return "up"
    if change < -DIRECTION_THRESHOLD_PCT:
        return "down"
    return "flat"


def shares(rows: list[tuple[str, float]], labels: dict[str, str]) -> dict | None:
    """키워드 안의 구간별 비중(%). 기간 전체의 ratio를 구간별로 더해 나눈다. 구매자 비율이 아니다.

    값이 온 구간만 넣는다. 오지 않은 구간을 0으로 채우지 않는다.
    """
    sums: dict[str, Decimal] = {}
    for group, ratio in rows:
        sums[group] = sums.get(group, Decimal(0)) + to_decimal(ratio)
    total = sum(sums.values())
    if not total:
        return None
    return {
        label: round2(sums[group] / total * 100)
        for group, label in labels.items()
        if group in sums
    }


def top_groups(share: dict[str, float], count: int) -> list[str]:
    # 비중이 같으면 구간 순서(어린 구간 먼저)를 따른다. sorted는 순서를 유지한다.
    return sorted(share, key=lambda label: share[label], reverse=True)[:count]


def rank_of(value: Decimal | float, others: list[Decimal | float]) -> int:
    """값이 같으면 같은 순위(1위가 가장 큼)."""
    return sum(1 for o in others if o > value) + 1


def share_in_food(cards: list[Card]) -> None:
    """elements 그룹 ok 항목의 평균을 최고값 대비 %로 낸다(shareInFood)와 순위(rankInFood).

    ok 항목이 둘 미만이면 비교할 대상이 없으므로 내지 않는다. 상품 종류도 계산하지만 관심 적음(lowInterest)은
    재료·형태만 판정한다. 순위는 표시 값(반올림)이 같으면 같은 순위다.
    """
    rated = [c for c in cards if c.facts and c.raw_average is not None]
    if len(rated) < MIN_ITEMS_FOR_RANK:
        return
    top = max(c.raw_average for c in rated)
    if not top:
        return
    averages = [c.facts["average"] for c in rated]
    for card in rated:
        card.facts["shareInFood"] = round2(card.raw_average / top * 100)
        card.facts["rankInFood"] = rank_of(card.facts["average"], averages)
        card.facts["lowInterest"] = (
            not card.is_product and card.raw_average < top * LOW_INTEREST_RATIO
        )


def rank_compounds(cards: list[Card]) -> None:
    """같은 compound 그룹 안에서 값 있는 주 3주 이상인 합성어끼리 평균 순위·비중을 낸다. 2개 미만이면 내지 않는다."""
    rated = [
        c
        for c in cards
        if c.facts and c.facts["weeksWithData"] >= MIN_WEEKS_FOR_COMPOUND_RANK
    ]
    if len(rated) < MIN_ITEMS_FOR_RANK:
        return
    top = max(c.raw_average for c in rated)
    averages = [c.facts["average"] for c in rated]
    for card in rated:
        card.rank_n = len(rated)
        card.facts["compoundRank"] = rank_of(card.facts["average"], averages)
        card.facts["compoundShare"] = (
            round2(card.raw_average / top * 100) if top else None
        )


def rank_by_searches(cards: list[Card], volumes: dict[str, SearchVolume]) -> None:
    """요소끼리 월 검색 수 순위. 검색 수가 있는 요소가 둘 이상일 때만 낸다(ok가 아닌 요소도 검색 수가 있으면 비교에 든다)."""
    counted = {}
    for card in cards:
        volume = volumes.get(card.term)
        value = rank_value(monthly_searches(volume)) if volume else None
        if value is not None:
            counted[card.term] = value
    if len(counted) < MIN_ITEMS_FOR_RANK:
        return
    for card in cards:
        if card.term in counted:
            card.search_rank = rank_of(counted[card.term], list(counted.values()))
            card.search_n = len(counted)


def rank_value(searches: int | str | None) -> int | None:
    """순위 비교용 숫자. "N회 이상"은 N, "20회 미만"은 19로 둔다(추정이 아니라 순서를 정하는 기준일 뿐이다)."""
    if searches is None:
        return None
    if isinstance(searches, int):
        return searches
    match = SEARCHES_BOUND.match(searches)
    return int(match.group(1)) - (1 if match.group(2) == "미만" else 0)


def monthly_searches(volume: SearchVolume) -> int | str | None:
    """PC+모바일 월 검색 수 합계 하나(ADR 초안 4절).

    - 둘 다 숫자면 합계(int)
    - 한쪽이 "< 10"이면 숫자 쪽을 아래 기준으로 둔 "175회 이상"
    - 둘 다 "< 10"이면 "20회 미만"
    "< 10"을 5처럼 추정해 더하지 않는다(AIR-013). 조회에 실패했거나 값이 없으면 None이다.
    """
    pc, mobile = volume.monthly_pc, volume.monthly_mobile
    if volume.status != "ok" or pc is None or mobile is None:
        return None
    if pc == UNDER_TEN and mobile == UNDER_TEN:
        return SEARCHES_BOTH_UNDER_TEN
    if UNDER_TEN in (pc, mobile):
        return SEARCHES_AT_LEAST.format(mobile if pc == UNDER_TEN else pc)
    return pc + mobile


def monthly_text(volume: SearchVolume | None) -> str | None:
    """결과에 내는 월 검색 수 문장 조각("27,590회", "175회 이상", "20회 미만"). 값이 없으면 None이다."""
    searches = monthly_searches(volume) if volume else None
    return None if searches is None else searches_text(searches)


def searches_number(value: object) -> Decimal | None:
    """월 검색 수 표기에 든 숫자("175회 이상" → 175, 27590 → 27590). 문장 수치 검사의 허용 값에 쓴다."""
    if isinstance(value, int) and not isinstance(value, bool):
        return Decimal(value)
    match = SEARCHES_BOUND.match(value) if isinstance(value, str) else None
    return Decimal(match.group(1)) if match else None


def searches_text(value: int | str) -> str:
    # "175회 이상"·"20회 미만"은 이미 단위가 붙어 있다. 숫자는 천 단위 쉼표를 넣는다.
    return value if isinstance(value, str) else f"{value:,}회"


def round2(value: Decimal | None) -> float | None:
    if value is None:
        return None
    return float(value.quantize(TWO_DECIMALS, rounding=ROUND_HALF_UP))


def to_decimal(value: float) -> Decimal:
    # float를 바로 Decimal로 바꾸면 2진 오차(73.19587 → 73.195869…)가 붙으므로 문자열을 거친다.
    return Decimal(str(value))
