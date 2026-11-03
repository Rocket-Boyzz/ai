"""트렌드 해석의 서버 계산(ADR 초안 2026-11-03 4절 1단계). LLM 없이 요청 값만으로 계산하는 순수 함수다.

- ok인 항목만 계산한다. no_data·failed는 계산하지 않고 0으로 채우지 않는다(AIR-013).
- 값이 없는 주는 빠진 주로 본다. 평균·추이에 0으로 넣지 않는다.
- 결과 숫자는 소수 둘째 자리로 사사오입(ROUND_HALF_UP)한다. 계산은 네이버 원값(반올림 전)으로 한다.
  지수는 같은 요청 안 최고값을 100으로 둔 비례값이라, 작은 값(0.61 등)도 둘째 자리까지 내야 서로 구분된다.
- 기준값(±10%, 앞·뒤 4주에 3주 이상, 관심 적음 1%)은 ADR 초안의 제안값이다.
- 항목끼리 비교(순위·관심 적음)는 같은 그룹(같은 요청) 안에서만 한다.
"""

import logging
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.trends.schemas import UNDER_TEN, Period, SearchVolume, TrendItem, TrendRequest

HALF_WEEKS = 4  # 최근 4주와 그 앞 4주를 비교한다
MIN_WEEKS_PER_HALF = 3  # 앞·뒤 4주에 값이 이만큼 있어야 추이를 판단한다
DIRECTION_THRESHOLD_PCT = Decimal(10)
TWO_DECIMALS = Decimal("0.01")
# 그룹 최고 평균의 이 비율 미만이면 관심이 적은 항목이다. 클릭 자체가 적어 변화율이 크게 튈 수 있다.
LOW_INTEREST_RATIO = Decimal("0.01")
# 순위는 비교할 항목이 둘 이상일 때만 낸다. 혼자면 "가장 크다"가 의미 없다.
MIN_ITEMS_FOR_RANK = 2
# 비중 상위 연령이 이만큼의 요소에서 겹치면 종합 근거로 낸다.
MIN_TERMS_FOR_SHARED_AGE = 2

# 검색광고 월 검색 수 합계 표기. "< 10"은 0~9라 추정하지 않고 숫자 쪽을 아래 기준으로 둔다.
SEARCHES_AT_LEAST = "{}회 이상"
# PC·모바일 모두 "< 10"이면 합계는 20 미만이다.
SEARCHES_BOTH_UNDER_TEN = "20회 미만"
SEARCHES_BOUND = re.compile(r"^(\d+)회 (?:이상|미만)$")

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
class ItemFacts:
    group_scope: str
    category_name: str
    term: str
    status: str
    facts: dict | None  # ok가 아니면 None
    # 반올림 전 기간 평균. 관심 적음 판단에만 쓰고 결과에는 내지 않는다.
    raw_average: Decimal | None = None
    # 상위 카테고리로 올라가 조회했을 때의 원래 세부 카테고리. 해석 문장에 이 이름을 분야로 쓰면 안 된다.
    requested_category_name: str | None = None


def build_facts(request: TrendRequest) -> list[ItemFacts]:
    """요청의 모든 항목을 요청 순서대로 계산한다. 순위·관심 적음은 같은 그룹 안에서만 본다."""
    volumes = {
        v.term: monthly_searches(v)
        for v in request.search_volume
        if v.kind == "element"
    }
    results = []
    for group in request.groups:
        group_items = []
        for item in group.items:
            result = ItemFacts(
                group_scope=group.scope,
                category_name=group.category_name,
                term=item.term,
                status=item.status,
                facts=None,
                requested_category_name=group.requested_category_name,
            )
            weeks = weekly_values(item, request.period) if item.status == "ok" else {}
            if item.status == "ok" and not weeks:
                # ok인데 기간 안 주별 값이 없으면(모두 기간 밖) 값 없음으로 다룬다. 요청 전체를 400으로
                # 거절하면 다른 요소 해석까지 못 보므로 이 항목만 no_data로 바꾸고 건수만 남긴다(term은 남기지 않는다).
                logger.warning("기간 안 주별 값이 없는 ok 항목을 no_data로 다룸")
                result.status = "no_data"
            elif item.status == "ok":
                result.facts = item_facts(
                    item, weeks, request.period, volumes.get(item.term)
                )
                result.raw_average = average(list(weeks.values()))
            group_items.append(result)
        rank_in_group(group_items)
        mark_low_interest(group_items)
        results.extend(group_items)
    return results


def item_facts(
    item: TrendItem,
    weeks: dict[int, Decimal],
    period: Period,
    monthly: int | str | None,
) -> dict:
    values = list(weeks.values())
    peak_index = max(weeks, key=lambda i: weeks[i]) if weeks else None
    age = shares(
        [(p.group, p.ratio) for p in item.age if in_period(p.period, period)],
        AGE_LABELS,
    )
    return {
        "weeksWithData": len(values),
        "average": round2(average(values)),
        **direction(weeks, week_count(period)),
        "peakPeriod": week_start(peak_index, period)
        if peak_index is not None
        else None,
        "peakRatio": round2(weeks[peak_index]) if peak_index is not None else None,
        "lowInterest": False,  # mark_low_interest가 채운다
        "genderShare": shares(
            [(p.group, p.ratio) for p in item.gender if in_period(p.period, period)],
            GENDER_LABELS,
        ),
        "ageShare": age,
        "ageTop": top_groups(age, AGE_TOP_COUNT) if age else None,
        "rankInGroup": None,  # rank_in_group가 채운다
        "monthlySearches": monthly,
    }


def average(values: list[Decimal]) -> Decimal | None:
    return sum(values) / len(values) if values else None


def weekly_values(item: TrendItem, period: Period) -> dict[int, Decimal]:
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


def rank_in_group(items: list[ItemFacts]) -> None:
    """같은 그룹 안 ok 항목의 평균 지수 순위(1위가 가장 높음). 표시 값(반올림)이 같으면 같은 순위다.

    ok 항목이 둘 미만이면 비교할 대상이 없으므로 순위를 내지 않는다(None).
    """
    ranked = [i for i in items if i.facts and i.facts["average"] is not None]
    if len(ranked) < MIN_ITEMS_FOR_RANK:
        return
    for item in ranked:
        higher = sum(1 for o in ranked if o.facts["average"] > item.facts["average"])
        item.facts["rankInGroup"] = higher + 1


def mark_low_interest(items: list[ItemFacts]) -> None:
    """같은 그룹 최고 평균(원값)의 1% 미만인 ok 항목을 관심 적음으로 표시한다."""
    rated = [i for i in items if i.facts and i.raw_average is not None]
    top = max((i.raw_average for i in rated), default=None)
    if not top:
        return
    for item in rated:
        item.facts["lowInterest"] = item.raw_average < top * LOW_INTEREST_RATIO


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


def searches_number(value: object) -> Decimal | None:
    """월 검색 수 표기에 든 숫자("175회 이상" → 175, 27590 → 27590). 문장 수치 검사의 허용 값에 쓴다."""
    if isinstance(value, int) and not isinstance(value, bool):
        return Decimal(value)
    match = SEARCHES_BOUND.match(value) if isinstance(value, str) else None
    return Decimal(match.group(1)) if match else None


def overview_evidence(items: list[ItemFacts], request: TrendRequest) -> dict:
    """그룹을 가로지르는 종합 근거(ADR 초안 4절 1단계). 종합 문단(overview)은 이 사실만 인용한다.

    추이 방향은 항목마다 서버가 판정한 값이라 그룹이 달라도 나란히 말할 수 있다.
    지수 크기는 그룹이 다르면 비교할 수 없으므로 넣지 않는다. 점수를 만들거나 지수를 평균 내지 않는다(ADR-017).
    """
    rated = [item for item in items if item.facts is not None]
    counts = Counter(item.term for item in rated)

    def name(item: ItemFacts) -> str:
        # 같은 term이 여러 그룹에 있으면 어느 분야 값인지 붙인다(예: "짜장(라면 분야)").
        # 붙이지 않으면 "오른 요소: 짜장", "내린 요소: 짜장"처럼 같은 이름이 엇갈려 보인다.
        if counts[item.term] > 1:
            return f"{item.term}({item.category_name} 분야)"
        return item.term

    def terms_where(predicate: Callable[[dict], bool]) -> list[str]:
        return unique(name(item) for item in rated if predicate(item.facts))

    shared_age = []
    for label in AGE_LABELS.values():
        terms = unique(
            name(item) for item in rated if label in (item.facts["ageTop"] or [])
        )
        if len(terms) >= MIN_TERMS_FOR_SHARED_AGE:
            shared_age.append({"age": label, "terms": terms})
    combinations = []
    for volume in request.search_volume:
        searches = monthly_searches(volume)
        if volume.kind == "combination" and searches is not None:
            combinations.append({"term": volume.term, "monthlySearches": searches})
    return {
        "up": terms_where(lambda facts: facts["direction"] == "up"),
        "down": terms_where(lambda facts: facts["direction"] == "down"),
        "flat": terms_where(lambda facts: facts["direction"] == "flat"),
        "sharedAgeTop": shared_age,
        "lowInterest": terms_where(lambda facts: facts["lowInterest"]),
        "combinations": combinations,
    }


def unique(values: Iterable[str]) -> list[str]:
    # 처음 나온 순서를 지키며 중복을 뺀다.
    return list(dict.fromkeys(values))


def round2(value: Decimal | None) -> float | None:
    if value is None:
        return None
    return float(value.quantize(TWO_DECIMALS, rounding=ROUND_HALF_UP))


def to_decimal(value: float) -> Decimal:
    # float를 바로 Decimal로 바꾸면 2진 오차(73.19587 → 73.195869…)가 붙으므로 문자열을 거친다.
    return Decimal(str(value))
