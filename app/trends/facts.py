"""트렌드 해석의 서버 계산(ADR 초안 2026-11-03 4절 1단계). LLM 없이 요청 값만으로 계산하는 순수 함수다.

- ok인 항목만 계산한다. no_data·failed는 계산하지 않고 0으로 채우지 않는다(AIR-013).
- 값이 없는 주는 빠진 주로 본다. 평균·추이에 0으로 넣지 않는다.
- 숫자는 소수 첫째 자리에서 사사오입(ROUND_HALF_UP)한다. 계산은 반올림 전 값으로 한다.
- 기준값(±10%, 앞·뒤 4주에 3주 이상)은 ADR 초안의 제안값이다.
"""

import logging
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.trends.schemas import UNDER_TEN, Period, SearchVolume, TrendItem, TrendRequest

HALF_WEEKS = 4  # 최근 4주와 그 앞 4주를 비교한다
MIN_WEEKS_PER_HALF = 3  # 앞·뒤 4주에 값이 이만큼 있어야 추이를 판단한다
DIRECTION_THRESHOLD_PCT = Decimal(10)
ONE_DECIMAL = Decimal("0.1")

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


def build_facts(request: TrendRequest) -> list[ItemFacts]:
    """요청의 모든 항목을 요청 순서대로 계산한다. 순위는 같은 그룹 안에서만 매긴다."""
    volumes = {
        v.term: monthly_searches(v)
        for v in request.search_volume
        if v.kind == "element"
    }
    results = []
    for group in request.groups:
        group_items = [
            ItemFacts(
                group_scope=group.scope,
                category_name=group.category_name,
                term=item.term,
                status=item.status,
                facts=item_facts(item, request.period, volumes.get(item.term))
                if item.status == "ok"
                else None,
            )
            for item in group.items
        ]
        rank_in_group(group_items)
        results.extend(group_items)
    return results


def item_facts(item: TrendItem, period: Period, monthly: int | str | None) -> dict:
    weeks = weekly_values(item, period)
    values = list(weeks.values())
    peak_index = max(weeks, key=lambda i: weeks[i]) if weeks else None
    age = shares(
        [(p.group, p.ratio) for p in item.age if in_period(p.period, period)],
        AGE_LABELS,
    )
    return {
        "weeksWithData": len(values),
        "average": round1(sum(values) / len(values)) if values else None,
        **direction(weeks, week_count(period)),
        "peakPeriod": week_start(peak_index, period)
        if peak_index is not None
        else None,
        "peakRatio": round1(weeks[peak_index]) if peak_index is not None else None,
        "genderShare": shares(
            [(p.group, p.ratio) for p in item.gender if in_period(p.period, period)],
            GENDER_LABELS,
        ),
        "ageShare": age,
        "ageTop": top_groups(age, AGE_TOP_COUNT) if age else None,
        "rankInGroup": None,  # rank_in_group가 채운다
        "monthlySearches": monthly,
    }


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
    prev_avg = sum(prev) / len(prev)
    last_avg = sum(last) / len(last)
    # 앞 4주가 모두 0이면 변화율을 낼 수 없다. 뒤 4주에 값이 있으면 오른 것으로 본다.
    change = (last_avg - prev_avg) / prev_avg * 100 if prev_avg else None
    return {
        "direction": direction_label(change, last_avg),
        "changePct": round1(change),
        "prevAvg": round1(prev_avg),
        "lastAvg": round1(last_avg),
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
        label: round1(sums[group] / total * 100)
        for group, label in labels.items()
        if group in sums
    }


def top_groups(share: dict[str, float], count: int) -> list[str]:
    # 비중이 같으면 구간 순서(어린 구간 먼저)를 따른다. sorted는 순서를 유지한다.
    return sorted(share, key=lambda label: share[label], reverse=True)[:count]


def rank_in_group(items: list[ItemFacts]) -> None:
    """같은 그룹 안 ok 항목의 평균 지수 순위(1위가 가장 높음). 표시 값(반올림)이 같으면 같은 순위다."""
    ranked = [i for i in items if i.facts and i.facts["average"] is not None]
    for item in ranked:
        higher = sum(1 for o in ranked if o.facts["average"] > item.facts["average"])
        item.facts["rankInGroup"] = higher + 1


def monthly_searches(volume: SearchVolume) -> int | str | None:
    """PC+모바일 월 검색 수. 한쪽이라도 "< 10"이면 더하지 않고 "PC < 10, 모바일 175"처럼 문자열로 둔다.

    조회에 실패했거나 값이 없으면 None이다.
    """
    pc, mobile = volume.monthly_pc, volume.monthly_mobile
    if volume.status != "ok" or pc is None or mobile is None:
        return None
    if UNDER_TEN in (pc, mobile):
        return f"PC {pc}, 모바일 {mobile}"
    return pc + mobile


def round1(value: Decimal | None) -> float | None:
    if value is None:
        return None
    return float(value.quantize(ONE_DECIMAL, rounding=ROUND_HALF_UP))


def to_decimal(value: float) -> Decimal:
    # float를 바로 Decimal로 바꾸면 2진 오차(73.19587 → 73.195869…)가 붙으므로 문자열을 거친다.
    return Decimal(str(value))
