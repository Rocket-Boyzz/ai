"""ROC-88: 트렌드 해석 서버 계산(app/trends/facts.py)과 요청 검증(app/trends/schemas.py). ADR 초안 4절."""

import pytest
from pydantic import ValidationError

from app.trends.facts import round2, searches_text
from app.trends.schemas import TrendRequest
from tests.trend_helpers import (
    DOWN,
    FULL,
    UP,
    analysed,
    compound,
    element,
    fixture,
    request_body,
    volume,
)


def cards_of(body):
    return {c.term: c for c in analysed(body)[1]}


def test_direction_compares_last_four_weeks_with_previous_four() -> None:
    cards = cards_of(
        request_body([element("가", UP), element("나", DOWN), element("다", FULL)])
    )

    assert cards["가"].facts["direction"] == "up"
    assert cards["가"].facts["changePct"] == 100.0
    assert (cards["가"].facts["prevAvg"], cards["가"].facts["lastAvg"]) == (10.0, 20.0)
    assert cards["나"].facts["direction"] == "down"
    assert cards["나"].facts["changePct"] == -50.0
    assert cards["다"].facts["direction"] == "flat"


def test_direction_is_undetermined_without_three_weeks_in_each_half() -> None:
    values = [10.0, 10.0, None, None, 20.0, 20.0, 20.0, 20.0]
    facts = cards_of(request_body([element("가", values)]))["가"].facts

    assert facts["direction"] == "undetermined"
    assert facts["changePct"] is None
    assert facts["weeksWithData"] == 6


def test_missing_weeks_are_not_zero() -> None:
    values = [10.0, 30.0, None, None, None, None, None, None]
    facts = cards_of(request_body([element("가", values)]))["가"].facts

    assert facts["average"] == 20.0


def test_sparse_when_fewer_than_eight_weeks_or_age_buckets() -> None:
    age = [
        {"period": "2026-09-07", "group": g, "ratio": 10}
        for g in ("10", "20", "30", "40", "50", "60")
    ]
    cards = cards_of(
        request_body(
            [
                element("가", FULL, age=age),
                element("나", FULL[:7] + [None], age=age),
                element("다", FULL, age=age[:5]),
                element("라", FULL),
            ]
        )
    )

    assert cards["가"].facts["sparse"] is False
    assert cards["나"].facts["sparse"] is True  # 7주
    assert cards["다"].facts["sparse"] is True  # 연령 구간 5개
    assert cards["라"].facts["sparse"] is False  # 연령을 조회하지 않았다


def test_share_and_rank_in_food_need_two_ok_items() -> None:
    cards = cards_of(
        request_body([element("가", [80.0] * 8), element("나", [20.0] * 8)])
    )
    assert (cards["가"].facts["shareInFood"], cards["가"].facts["rankInFood"]) == (
        100.0,
        1,
    )
    assert (cards["나"].facts["shareInFood"], cards["나"].facts["rankInFood"]) == (
        25.0,
        2,
    )

    alone = cards_of(request_body([element("가", FULL), element("나", [None] * 8)]))
    assert alone["가"].facts["shareInFood"] is None
    assert alone["가"].facts["rankInFood"] is None


def test_tied_averages_share_a_rank() -> None:
    cards = cards_of(request_body([element("가", FULL), element("나", FULL)]))

    assert cards["가"].facts["rankInFood"] == cards["나"].facts["rankInFood"] == 1


def test_low_interest_is_only_for_ingredient_and_form_below_one_percent() -> None:
    cards = cards_of(
        request_body(
            [
                element("재료", [100.0] * 8),
                element("작은재료", [0.5] * 8),
                element("작은형태", [0.5] * 8, type="form"),
                element("상품", [0.5] * 8, type="product"),
            ]
        )
    )

    assert cards["작은재료"].facts["lowInterest"] is True
    assert cards["작은형태"].facts["lowInterest"] is True
    # 상품 종류의 식품 비중은 구조적으로 작으므로 비중 기반 판정을 하지 않는다.
    assert cards["상품"].facts["lowInterest"] is False
    assert cards["상품"].facts["shareInFood"] == 0.5
    assert cards["재료"].facts["lowInterest"] is False


def test_compound_rank_needs_two_compounds_with_three_weeks() -> None:
    body = request_body(
        [element("가", FULL), element("나", FULL)],
        compounds=[
            compound("가", "가상품", [40.0] * 8),
            compound("나", "나상품", [10.0] * 8),
        ],
    )
    ranked = {c.term: c for c in analysed(body)[1] if c.scope == "compound"}
    assert ranked["가"].facts["compoundRank"] == 1
    assert ranked["가"].facts["compoundShare"] == 100.0
    assert ranked["나"].facts["compoundRank"] == 2
    assert ranked["나"].facts["compoundShare"] == 25.0
    assert ranked["가"].rank_n == 2

    two_weeks_only = request_body(
        [element("가", FULL), element("나", FULL)],
        compounds=[
            compound("가", "가상품", [40.0] * 8),
            compound("나", "나상품", [10.0, 10.0] + [None] * 6),
        ],
    )
    alone = {c.term: c for c in analysed(two_weeks_only)[1] if c.scope == "compound"}
    assert alone["가"].facts["compoundRank"] is None
    assert alone["나"].facts["compoundRank"] is None


def test_compound_card_has_no_gender_age_or_food_share() -> None:
    body = request_body(
        [element("가", FULL)], compounds=[compound("가", "가상품", FULL)]
    )
    facts = next(c for c in analysed(body)[1] if c.scope == "compound").facts

    assert "genderShare" not in facts
    assert "shareInFood" not in facts
    assert {"compoundRank", "compoundShare", "sparse", "monthlySearches"} <= set(facts)


def test_compound_monthly_searches_comes_from_compound_volume() -> None:
    body = request_body(
        [element("가", FULL)],
        compounds=[compound("가", "가상품", FULL)],
        volumes=[volume("가상품", "compound", "< 10", 70)],
    )
    facts = next(c for c in analysed(body)[1] if c.scope == "compound").facts

    assert facts["monthlySearches"] == "70회 이상"


def test_monthly_searches_total_and_bounds() -> None:
    body = request_body(
        [element(t, FULL) for t in "가나다라"],
        volumes=[
            volume("가", "element", 100, 200),
            volume("나", "element", "< 10", 175),
            volume("다", "element", "< 10", "< 10"),
            volume("라", "element", 1200, 26390),
        ],
    )
    cards = cards_of(body)

    assert cards["가"].facts["monthlySearches"] == "300회"
    assert cards["나"].facts["monthlySearches"] == "175회 이상"
    assert cards["다"].facts["monthlySearches"] == "20회 미만"
    assert cards["라"].facts["monthlySearches"] == "27,590회"
    assert searches_text(5) == "5회"


def test_search_rank_needs_two_elements_with_volume() -> None:
    body = request_body(
        [element("가", FULL), element("나", FULL), element("다", FULL)],
        volumes=[
            volume("가", "element", 100, 200),
            volume("나", "element", "< 10", 175),
            volume("다", "element", "< 10", "< 10"),
        ],
    )
    cards = cards_of(body)
    assert [cards[t].search_rank for t in "가나다"] == [1, 2, 3]
    assert cards["가"].search_n == 3

    one = cards_of(
        request_body(
            [element("가", FULL), element("나", FULL)],
            volumes=[volume("가", "element", 100, 200)],
        )
    )
    assert one["가"].search_rank is None


def test_calculation_uses_raw_values_and_rounds_half_up_at_the_end() -> None:
    facts = cards_of(request_body([element("가", [0.005] * 8)]))["가"].facts

    assert facts["average"] == 0.01
    assert round2(None) is None


def test_ok_item_without_weekly_in_period_becomes_no_data(caplog) -> None:
    body = request_body([element("가", FULL), element("나", FULL)])
    body["groups"][0]["items"][1]["weekly"] = [{"period": "2025-01-06", "ratio": 5}]

    cards = cards_of(body)

    assert cards["나"].status == "no_data"
    assert cards["나"].facts is None
    assert cards["가"].facts["rankInFood"] is None  # ok가 하나뿐이라 비교하지 않는다
    assert "나" not in caplog.text


FIXTURE_NAMES = (
    "realistic",
    "partial-failure",
    "all-failed",
    "no-data",
    "sparse",
    "ranked",
    "single-element",
)


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_fixture_requests_parse(name) -> None:
    TrendRequest.model_validate(fixture(name))


def two_elements_groups(body):
    body["groups"].insert(1, body["groups"][0])


def no_elements_group(body):
    body["groups"] = body["groups"][1:]


def old_product_scope(body):
    body["groups"][1]["scope"] = "product"


def duplicate_compound_group(body):
    body["groups"].append(body["groups"][1])


def missing_product_term(body):
    del body["groups"][1]["productTerm"]


def compound_term_not_an_element(body):
    body["groups"][1]["items"][0]["term"] = "없는요소"


def compound_term_is_product(body):
    body["groups"][1]["items"][0]["term"] = "봉지라면"


def duplicate_term(body):
    body["groups"][0]["items"][1]["term"] = body["groups"][0]["items"][0]["term"]


def compound_with_gender(body):
    body["groups"][1]["items"][0]["gender"] = [
        {"period": "2026-09-07", "group": "f", "ratio": 1}
    ]


def too_many_elements(body):
    body["groups"] = [
        {
            "scope": "elements",
            "categoryName": "식품",
            "items": [element(f"요소{i}", FULL) for i in range(6)],
        }
    ]


def too_many_compounds(body):
    names = [f"재료{i}" for i in range(5)]
    body["groups"][0]["items"] = [element(n, FULL) for n in names[:4]] + [
        element("봉지라면", FULL, type="product")
    ]
    body["groups"][1]["items"] = [compound(n, n + "라면", FULL) for n in names]


def too_many_volumes(body):
    body["searchVolume"] = [volume(f"검색{i}", "compound", 1, 1) for i in range(21)]


def duplicate_volume(body):
    body["searchVolume"] = [volume("가", "element", 1, 1)] * 2


def one_liner_too_long(body):
    body["oneLiner"] = "가" * 201


def blank_one_liner(body):
    body["oneLiner"] = "  "


def string_ratio(body):
    body["groups"][0]["items"][0]["weekly"][0]["ratio"] = "73.2"


def ok_without_weekly(body):
    body["groups"][0]["items"][0]["weekly"] = []


def month_unit(body):
    body["period"]["timeUnit"] = "month"


def flavor_type(body):
    body["groups"][0]["items"][0]["type"] = "flavor"


def requested_category_is_gone(body):
    # 옛 product 그룹은 받지 않는다(상품 종류는 elements 그룹 안이다).
    body["groups"][1] = {"scope": "product", "categoryName": "봉지라면", "items": []}


INVALID = [
    two_elements_groups,
    no_elements_group,
    old_product_scope,
    duplicate_compound_group,
    missing_product_term,
    compound_term_not_an_element,
    compound_term_is_product,
    duplicate_term,
    compound_with_gender,
    too_many_elements,
    too_many_compounds,
    too_many_volumes,
    duplicate_volume,
    one_liner_too_long,
    blank_one_liner,
    string_ratio,
    ok_without_weekly,
    month_unit,
    flavor_type,
    requested_category_is_gone,
]


@pytest.mark.parametrize("breaker", INVALID, ids=lambda f: f.__name__)
def test_invalid_requests_are_rejected(breaker) -> None:
    body = fixture("realistic")
    breaker(body)

    with pytest.raises(ValidationError):
        TrendRequest.model_validate(body)


def test_inputs_at_limits_are_accepted() -> None:
    body = fixture("realistic")
    names = [f"재료{i}" for i in range(4)]
    body["groups"][0]["items"] = [element(n, FULL) for n in names] + [
        element("봉지라면", FULL, type="product")
    ]
    body["groups"][1]["items"] = [compound(n, n + "라면", FULL) for n in names]
    body["searchVolume"] = [volume(f"검색{i}", "compound", 1, 1) for i in range(20)]
    body["oneLiner"] = "가" * 200

    TrendRequest.model_validate(body)


def test_compound_group_may_be_absent_and_products_may_repeat() -> None:
    body = fixture("realistic")
    body["groups"] = body["groups"][:1]
    TrendRequest.model_validate(body)

    two_products = fixture("realistic")
    second = {
        **two_products["groups"][1],
        "productTerm": "라면",
        "categoryName": "라면",
    }
    two_products["groups"].append(second)
    TrendRequest.model_validate(two_products)
