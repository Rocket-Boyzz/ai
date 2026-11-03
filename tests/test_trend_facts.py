"""ROC-88: 트렌드 해석의 서버 계산(ADR 초안 4절 1단계). LLM 없이 요청 값만으로 계산한다."""

import json
from pathlib import Path

import pytest

from app.trends.facts import build_facts, monthly_searches, overview_evidence
from app.trends.schemas import SearchVolume, TrendRequest

FIXTURES = Path(__file__).parent / "fixtures" / "trend"


def load(name: str) -> TrendRequest:
    return TrendRequest.model_validate(
        json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    )


def facts_by_term(name: str) -> dict[str, dict]:
    return {item.term: item for item in build_facts(load(name))}


def test_realistic_facts_match_measured_trends() -> None:
    # ROC-88: 실측 "트러플 향을 더한 짜장 봉지라면"의 추이(ADR 초안 맥락의 실측 요약과 같은 값)
    items = facts_by_term("realistic.json")

    assert items["트러플"].facts == {
        "weeksWithData": 8,
        "average": 74.14,
        "direction": "up",
        "changePct": 25.62,
        "prevAvg": 65.72,
        "lastAvg": 82.56,
        "peakPeriod": "2026-10-05",
        "peakRatio": 100.0,
        "lowInterest": False,
        "genderShare": {"여": 62.0, "남": 38.0},
        "ageShare": {
            "10대": 4.0,
            "20대": 18.0,
            "30대": 30.0,
            "40대": 27.0,
            "50대": 15.0,
            "60대 이상": 6.0,
        },
        "ageTop": ["30대", "40대"],
        "rankInGroup": 1,
        "monthlySearches": 27590,
    }
    jjajang = items["짜장"].facts
    assert (jjajang["average"], jjajang["direction"], jjajang["changePct"]) == (
        10.48,
        "down",
        -15.15,
    )
    assert (jjajang["prevAvg"], jjajang["lastAvg"]) == (11.34, 9.62)
    assert jjajang["peakPeriod"] == "2026-09-21"
    assert jjajang["peakRatio"] == 14.09
    assert jjajang["ageTop"] == ["50대", "40대"]
    assert jjajang["rankInGroup"] == 2
    assert jjajang["monthlySearches"] == 5950
    ramen = items["봉지라면"].facts
    assert (ramen["average"], ramen["direction"], ramen["changePct"]) == (
        72.52,
        "up",
        21.73,
    )
    assert (ramen["prevAvg"], ramen["lastAvg"]) == (65.41, 79.62)
    # ROC-88: 그룹이 다르면 비교하지 않는다. 봉지라면 분야에는 봉지라면 하나뿐이라 순위를 내지 않는다.
    assert ramen["rankInGroup"] is None
    assert ramen["ageTop"] == ["50대", "40대"]


def test_facts_keep_group_scope_and_request_order() -> None:
    items = build_facts(load("realistic.json"))

    assert [(i.group_scope, i.term, i.status) for i in items] == [
        ("elements", "트러플", "ok"),
        ("elements", "짜장", "ok"),
        ("product", "봉지라면", "ok"),
    ]


def test_sparse_weeks_are_undetermined_and_missing_weeks_are_not_zero() -> None:
    # ROC-88: 앞·뒤 4주에 값이 3주 이상씩 없으면 추이를 판단하지 않는다. 빠진 주는 0으로 세지 않는다.
    items = facts_by_term("sparse.json")

    breast = items["닭가슴살"].facts
    assert breast["weeksWithData"] == 6
    # 값 있는 6주의 평균. 빠진 2주를 0으로 세면 0.98이 된다.
    assert breast["average"] == 1.31
    assert breast["direction"] == "undetermined"
    assert (breast["changePct"], breast["prevAvg"], breast["lastAvg"]) == (
        None,
        None,
        None,
    )
    assert (breast["peakPeriod"], breast["peakRatio"]) == ("2026-10-05", 3.69)
    assert items["닭가슴살피자"].facts["weeksWithData"] == 2
    assert items["닭가슴살피자"].facts["average"] == 0.69
    assert items["닭가슴살피자"].facts["direction"] == "undetermined"
    pizza = items["피자"].facts
    assert (pizza["direction"], pizza["changePct"]) == ("flat", 0.81)
    assert [
        items[t].facts["rankInGroup"] for t in ("피자", "닭가슴살", "닭가슴살피자")
    ] == [1, 2, 3]


def test_missing_gender_and_age_rows_give_no_share() -> None:
    breast = facts_by_term("sparse.json")["닭가슴살"].facts

    assert breast["genderShare"] is None
    assert breast["ageShare"] is None
    assert breast["ageTop"] is None


def test_no_data_and_failed_items_have_no_facts() -> None:
    # ROC-88: ok인 항목만 계산한다. 값 없음·실패를 0으로 채우지 않는다.
    sparse = facts_by_term("sparse.json")
    partial = facts_by_term("partial-failure.json")

    assert (sparse["닭"].status, sparse["닭"].facts) == ("no_data", None)
    assert (partial["짜장"].status, partial["짜장"].facts) == ("failed", None)
    # 실패한 항목은 순위에 넣지 않는다. 남은 ok 항목이 하나뿐이면 순위를 내지 않는다.
    assert partial["트러플"].facts["rankInGroup"] is None


def make_request(weekly: list[dict], **period) -> TrendRequest:
    return TrendRequest.model_validate(
        {
            "oneLiner": "시험용 소개",
            "category": {"path": ["식품"]},
            "period": {
                "startDate": "2026-09-07",
                "endDate": "2026-11-01",
                "timeUnit": "week",
                **period,
            },
            "groups": [
                {
                    "scope": "elements",
                    "categoryName": "식품",
                    "items": [
                        {
                            "term": "시험",
                            "queriedTerm": "시험",
                            "type": "ingredient",
                            "status": "ok",
                            "weekly": weekly,
                        }
                    ],
                }
            ],
            "searchVolume": [],
        }
    )


WEEKS = [
    "2026-09-07",
    "2026-09-14",
    "2026-09-21",
    "2026-09-28",
    "2026-10-05",
    "2026-10-12",
    "2026-10-19",
    "2026-10-26",
]


def only_facts(ratios: list[float | None]) -> dict:
    weekly = [
        {"period": week, "ratio": ratio}
        for week, ratio in zip(WEEKS, ratios, strict=True)
        if ratio is not None
    ]
    return build_facts(make_request(weekly))[0].facts


@pytest.mark.parametrize(
    ("ratios", "direction", "change"),
    [
        # 앞 4주 평균 50, 뒤 4주 평균 55 → +10%는 '넘지' 않으므로 보합
        ([50, 50, 50, 50, 55, 55, 55, 55], "flat", 10.0),
        ([50, 50, 50, 50, 55.5, 55.5, 55.5, 55.5], "up", 11.0),
        ([50, 50, 50, 50, 45, 45, 45, 45], "flat", -10.0),
        ([50, 50, 50, 50, 44.5, 44.5, 44.5, 44.5], "down", -11.0),
        # 앞·뒤 4주에 3주씩 있으면 판단한다
        ([50, None, 50, 50, 60, 60, None, 60], "up", 20.0),
    ],
)
def test_direction_thresholds(ratios, direction, change) -> None:
    facts = only_facts(ratios)

    assert (facts["direction"], facts["changePct"]) == (direction, change)


def test_two_weeks_in_last_half_is_undetermined() -> None:
    facts = only_facts([50, 50, 50, 50, 60, None, None, 60])

    assert facts["direction"] == "undetermined"


def test_rounding_is_half_up_to_two_decimals() -> None:
    # ROC-88: 결과 숫자는 소수 둘째 자리 사사오입이다. 은행원 반올림이면 0.12가 된다.
    facts = only_facts([0.125, None, None, None, None, None, None, None])

    assert facts["average"] == 0.13
    assert facts["peakRatio"] == 0.13


def test_small_values_stay_distinguishable() -> None:
    # ROC-88: 작은 지수(0.61 등)도 둘째 자리까지 내서 서로 구분된다. 계산은 원값으로 한다.
    facts = only_facts([0.61234, 0.61234, 0.61234, 0.61234, 0.9, 0.9, 0.9, 0.9])

    assert (facts["average"], facts["prevAvg"], facts["lastAvg"]) == (
        0.76,
        0.61,
        0.9,
    )
    # 원값으로 계산한 변화율(0.9 / 0.61234 - 1). 반올림한 평균(0.61)으로 계산하면 47.54가 된다.
    assert facts["changePct"] == 46.98


def test_weekly_points_outside_period_are_ignored() -> None:
    weekly = [
        {"period": "2026-08-31", "ratio": 100},
        {"period": "2026-09-07", "ratio": 40},
    ]

    facts = build_facts(make_request(weekly))[0].facts

    assert (facts["weeksWithData"], facts["average"]) == (1, 40.0)


def test_duplicate_week_keeps_first_value(caplog) -> None:
    # ROC-88: 같은 주에 값이 둘 오면 처음 값을 쓰고 건수만 로그에 남긴다.
    caplog.set_level("INFO")
    weekly = [
        {"period": "2026-09-07", "ratio": 40},
        {"period": "2026-09-07", "ratio": 90},
    ]

    facts = build_facts(make_request(weekly))[0].facts

    assert (facts["weeksWithData"], facts["average"]) == (1, 40.0)
    assert "duplicates=1" in caplog.text


def test_tie_in_average_shares_rank() -> None:
    request = make_request([{"period": "2026-09-07", "ratio": 40}])
    twin = request.groups[0].items[0].model_copy(update={"term": "쌍둥이"})
    request.groups[0].items.append(twin)

    assert [i.facts["rankInGroup"] for i in build_facts(request)] == [1, 1]


def test_single_ok_item_has_no_rank() -> None:
    # ROC-88: 그룹에 ok 항목이 2개 이상일 때만 순위를 낸다.
    facts = only_facts([40, None, None, None, None, None, None, None])

    assert facts["rankInGroup"] is None


def group_request(averages: dict[str, float]) -> TrendRequest:
    """항목마다 8주 같은 값을 넣은 한 그룹 요청."""
    request = make_request([{"period": week, "ratio": 1} for week in WEEKS])
    base = request.groups[0].items[0]
    request.groups[0].items = [
        base.model_copy(
            update={
                "term": term,
                "weekly": [
                    point.model_copy(update={"ratio": value}) for point in base.weekly
                ],
            }
        )
        for term, value in averages.items()
    ]
    return request


@pytest.mark.parametrize(
    ("small", "low"),
    [(0.99, True), (1, False), (0.61, True)],
)
def test_low_interest_is_below_one_percent_of_group_max(small, low) -> None:
    # ROC-88: 같은 그룹 최고 평균의 1% 미만이면 lowInterest다.
    items = build_facts(group_request({"큰": 100, "작은": small}))

    assert [i.facts["lowInterest"] for i in items] == [False, low]


def test_low_interest_in_measured_group() -> None:
    # 실측: 냉동/간편조리 분야에서 피자 평균 85.37, 닭가슴살피자 0.69(0.8%), 닭가슴살 1.31(1.5%)
    items = facts_by_term("sparse.json")

    assert items["닭가슴살피자"].facts["lowInterest"] is True
    assert items["닭가슴살"].facts["lowInterest"] is False
    assert items["피자"].facts["lowInterest"] is False


def test_low_interest_compares_only_within_group() -> None:
    # 봉지라면 분야의 봉지라면은 혼자라 자기 자신이 최고다.
    items = facts_by_term("realistic.json")

    assert [items[t].facts["lowInterest"] for t in ("트러플", "짜장", "봉지라면")] == [
        False,
        False,
        False,
    ]


@pytest.mark.parametrize(
    ("pc", "mobile", "expected"),
    [
        (4590, 23000, 27590),
        ("< 10", 175, "175회 이상"),
        (10, "< 10", "10회 이상"),
        ("< 10", "< 10", "20회 미만"),
        (0, 0, 0),
    ],
)
def test_monthly_searches_is_one_total(pc, mobile, expected) -> None:
    # ROC-88: PC+모바일 합계 하나. "< 10"이 있으면 추정하지 않고 숫자 쪽을 아래 기준으로 둔다.
    volume = SearchVolume.model_validate(
        {
            "term": "시험",
            "kind": "combination",
            "status": "ok",
            "monthlyPc": pc,
            "monthlyMobile": mobile,
        }
    )

    assert monthly_searches(volume) == expected


def test_monthly_searches_of_failed_lookup_is_none() -> None:
    volume = SearchVolume.model_validate(
        {"term": "시험", "kind": "element", "status": "failed"}
    )

    assert monthly_searches(volume) is None


def test_overview_evidence_crosses_groups_without_scores() -> None:
    # ROC-88: 종합 근거는 오르는·내리는 요소, 겹치는 비중 상위 연령, 조합 검색 수다. 점수·평균은 만들지 않는다.
    request = load("realistic.json")

    evidence = overview_evidence(build_facts(request), request)

    assert evidence == {
        "up": ["트러플", "봉지라면"],
        "down": ["짜장"],
        "flat": [],
        "sharedAgeTop": [
            {"age": "40대", "terms": ["트러플", "짜장", "봉지라면"]},
            {"age": "50대", "terms": ["짜장", "봉지라면"]},
        ],
        "lowInterest": [],
        "combinations": [{"term": "트러플짜장", "monthlySearches": "175회 이상"}],
    }


def test_overview_evidence_skips_items_without_facts_and_unknown_searches() -> None:
    sparse = load("sparse.json")
    partial = load("partial-failure.json")

    sparse_evidence = overview_evidence(build_facts(sparse), sparse)
    partial_evidence = overview_evidence(build_facts(partial), partial)

    # undetermined(닭가슴살·닭가슴살피자)와 no_data(닭)는 추이 목록에 넣지 않는다.
    assert (
        sparse_evidence["up"],
        sparse_evidence["down"],
        sparse_evidence["flat"],
    ) == ([], [], ["피자"])
    assert sparse_evidence["lowInterest"] == ["닭가슴살피자"]
    assert sparse_evidence["combinations"] == [
        {"term": "바베큐피자", "monthlySearches": "20회 미만"},
        {"term": "매운피자", "monthlySearches": 150},
    ]
    # 실패한 짜장은 연령 겹침에도 넣지 않는다.
    assert partial_evidence["sharedAgeTop"] == [
        {"age": "40대", "terms": ["트러플", "봉지라면"]}
    ]


def test_flavor_type_is_rejected() -> None:
    # ROC-88: 요소 종류는 product·ingredient·form·unknown이다. 맛 표현(flavor)은 요소로 뽑지 않는다.
    body = json.loads((FIXTURES / "realistic.json").read_text(encoding="utf-8"))
    body["groups"][0]["items"][0]["type"] = "flavor"

    with pytest.raises(ValueError):
        TrendRequest.model_validate(body)
