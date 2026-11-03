"""유의할 점 코드(ADR 초안 2026-11-03 4절). 서버가 조건으로 고르고, LLM은 코드마다 문장만 쓴다.

LLM이 유의할 점을 빠뜨리지 않게 서버가 먼저 정한다. 코드는 아래 표 순서로 낸다.
같은 코드에 해당하는 요소가 여럿이면 한 문장에 함께 쓰므로 코드마다 ServerCaution은 하나다.
서버 코드가 하나도 없으면 EXTRA(LLM이 종합 근거에서 하나 더 고름)가 1개 필수다.
"""

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from app.trends.facts import ItemFacts, monthly_searches, searches_number
from app.trends.schemas import TrendRequest

DOWN = "DOWN"
LOW_INTEREST = "LOW_INTEREST"
FEW_WEEKS = "FEW_WEEKS"
UPPER_CATEGORY = "UPPER_CATEGORY"
MISSING = "MISSING"
FEW_COMBINATION_SEARCHES = "FEW_COMBINATION_SEARCHES"
EXTRA = "EXTRA"

# 서버가 조건으로 고르는 코드. 이 순서로 낸다.
SERVER_CODES = (
    DOWN,
    LOW_INTEREST,
    FEW_WEEKS,
    UPPER_CATEGORY,
    MISSING,
    FEW_COMBINATION_SEARCHES,
)
# 화면 이름. 서버가 코드로 붙인다(LLM이 쓰지 않는다).
CAUTION_LABELS = {
    DOWN: "내리는 요소",
    LOW_INTEREST: "관심이 적은 요소",
    FEW_WEEKS: "값이 적은 요소",
    UPPER_CATEGORY: "상위 분야로 본 요소",
    MISSING: "조회되지 않은 요소",
    FEW_COMBINATION_SEARCHES: "함께 찾는 검색이 적음",
    EXTRA: "근거에서 추가",
}
# 조합의 월 검색 수가 이 값 미만이면 함께 찾는 검색이 적다고 본다(ADR 초안의 제안값).
# "N회 이상"은 N을, "20회 미만"은 20을 기준으로 비교한다.
FEW_COMBINATION_SEARCHES_BELOW = 100


@dataclass(frozen=True)
class ServerCaution:
    """서버가 고른 유의할 점 하나. 해당 요소 이름은 코드에 따라 terms·pairs·searches에 담는다."""

    code: str
    terms: tuple[
        str, ...
    ] = ()  # 해당 요소 이름(같은 이름이 여러 그룹이면 "짜장(식품 분야)")
    pairs: tuple[
        tuple[str, str], ...
    ] = ()  # UPPER_CATEGORY: (원래 세부 카테고리, 조회한 분야)
    searches: tuple[
        tuple[str, int | str], ...
    ] = ()  # FEW_COMBINATION_SEARCHES: (조합, 월 검색 수)

    @property
    def label(self) -> str:
        return CAUTION_LABELS[self.code]


def needs_extra(cautions: list[ServerCaution]) -> bool:
    """서버 코드가 없으면 EXTRA가 필수다. 유의할 점은 항상 1개 이상이다."""
    return not cautions


def assign_ids(items: list[ItemFacts]) -> dict[int, str]:
    """ok 항목에 붙이는 id(items의 위치 → id). elements 그룹은 e1…, product 그룹은 p1… 순서다.

    note를 항목에 붙이는 키다. LLM이 term 대신 id로 답하므로 같은 term이 여러 그룹에 있어도 섞이지 않는다.
    """
    prefixes = {"elements": "e", "product": "p"}
    counts: Counter[str] = Counter()
    ids: dict[int, str] = {}
    for index, item in enumerate(items):
        if item.facts is None:
            continue
        prefix = prefixes[item.group_scope]
        counts[prefix] += 1
        ids[index] = f"{prefix}{counts[prefix]}"
    return ids


def server_cautions(
    items: list[ItemFacts], request: TrendRequest
) -> list[ServerCaution]:
    """조건에 맞는 코드마다 하나씩, 표 순서로 낸다."""
    rated = [item for item in items if item.facts is not None]
    rated_counts = Counter(item.term for item in rated)
    missing = [item for item in items if item.facts is None]
    missing_counts = Counter(item.term for item in missing)

    def names(selected: Iterable[ItemFacts], counts: Counter[str]) -> tuple[str, ...]:
        # 같은 term이 여러 그룹에 있으면 분야를 붙인다(종합 근거 facts.overview_evidence와 같은 규칙).
        return tuple(
            dict.fromkeys(
                f"{i.term}({i.category_name} 분야)" if counts[i.term] > 1 else i.term
                for i in selected
            )
        )

    cautions = [
        ServerCaution(
            DOWN,
            names((i for i in rated if i.facts["direction"] == "down"), rated_counts),
        ),
        ServerCaution(
            LOW_INTEREST,
            names((i for i in rated if i.facts["lowInterest"]), rated_counts),
        ),
        ServerCaution(
            FEW_WEEKS,
            names(
                (i for i in rated if i.facts["direction"] == "undetermined"),
                rated_counts,
            ),
        ),
        ServerCaution(UPPER_CATEGORY, pairs=upper_pairs(request)),
        ServerCaution(MISSING, names(missing, missing_counts)),
        ServerCaution(FEW_COMBINATION_SEARCHES, searches=few_searches(request)),
    ]
    return [c for c in cautions if c.terms or c.pairs or c.searches]


def upper_pairs(request: TrendRequest) -> tuple[tuple[str, str], ...]:
    return tuple(
        dict.fromkeys(
            (group.requested_category_name, group.category_name)
            for group in request.groups
            if group.requested_category_name
        )
    )


def few_searches(request: TrendRequest) -> tuple[tuple[str, int | str], ...]:
    found = []
    for volume in request.search_volume:
        searches = monthly_searches(volume)
        if volume.kind != "combination" or searches is None:
            continue  # 조회에 실패했거나 값이 없으면 적다고 말할 수 없다(0으로 채우지 않는다)
        number = searches_number(searches)
        if number is not None and number < FEW_COMBINATION_SEARCHES_BELOW:
            found.append((volume.term, searches))
    return tuple(found)


# 같은 이름이 여러 그룹에 있을 때 붙는 "(식품 분야)" 꼬리. 문장에는 이름만 써도 대상을 말한 것으로 본다.
CATEGORY_SUFFIX = re.compile(r"\([^()]*분야\)$")


def caution_targets(cautions: list[ServerCaution]) -> dict[str, tuple[str, ...]]:
    """코드 → 그 코드의 유의할 점 문장이 말해야 하는 이름들(하나 이상 들어 있으면 통과).

    DOWN·LOW_INTEREST·FEW_WEEKS·MISSING은 해당 요소, UPPER_CATEGORY는 원래·조회 분야 이름, FEW_COMBINATION_SEARCHES는 조합 이름이다.
    """
    targets: dict[str, tuple[str, ...]] = {}
    for caution in cautions:
        names: list[str] = []
        for term in caution.terms:
            names.extend((term, CATEGORY_SUFFIX.sub("", term)))
        for requested, queried in caution.pairs:
            names.extend((requested, queried))
        names.extend(term for term, _ in caution.searches)
        targets[caution.code] = tuple(dict.fromkeys(name for name in names if name))
    return targets
