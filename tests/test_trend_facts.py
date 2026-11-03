"""ROC-88: 트렌드 해석의 서버 계산(ADR 초안 4절 1단계). LLM 없이 요청 값만으로 계산한다."""

import json
from pathlib import Path

import pytest

from app.trends.facts import build_facts, monthly_searches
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
        "average": 74.1,
        "direction": "up",
        "changePct": 25.6,
        "prevAvg": 65.7,
        "lastAvg": 82.6,
        "peakPeriod": "2026-10-05",
        "peakRatio": 100.0,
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
        10.5,
        "down",
        -15.2,
    )
    assert (jjajang["prevAvg"], jjajang["lastAvg"]) == (11.3, 9.6)
    assert jjajang["peakPeriod"] == "2026-09-21"
    assert jjajang["peakRatio"] == 14.1
    assert jjajang["ageTop"] == ["50대", "40대"]
    assert jjajang["rankInGroup"] == 2
    assert jjajang["monthlySearches"] == 5950
    ramen = items["봉지라면"].facts
    assert (ramen["average"], ramen["direction"], ramen["changePct"]) == (
        72.5,
        "up",
        21.7,
    )
    assert (ramen["prevAvg"], ramen["lastAvg"]) == (65.4, 79.6)
    # 그룹이 다르면 비교하지 않으므로 봉지라면은 자기 그룹(봉지라면 분야)에서 1위다.
    assert ramen["rankInGroup"] == 1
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
    # 값 있는 6주의 평균. 빠진 2주를 0으로 세면 1.0이 된다.
    assert breast["average"] == 1.3
    assert breast["direction"] == "undetermined"
    assert (breast["changePct"], breast["prevAvg"], breast["lastAvg"]) == (
        None,
        None,
        None,
    )
    assert (breast["peakPeriod"], breast["peakRatio"]) == ("2026-10-05", 3.7)
    assert items["닭가슴살피자"].facts["weeksWithData"] == 2
    assert items["닭가슴살피자"].facts["average"] == 0.7
    assert items["닭가슴살피자"].facts["direction"] == "undetermined"
    pizza = items["피자"].facts
    assert (pizza["direction"], pizza["changePct"]) == ("flat", 0.8)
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
    # 실패한 항목은 순위에 넣지 않는다.
    assert partial["트러플"].facts["rankInGroup"] == 1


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


def test_rounding_is_half_up() -> None:
    # 은행원 반올림이면 0.2가 된다.
    facts = only_facts([0.25, None, None, None, None, None, None, None])

    assert facts["average"] == 0.3
    assert facts["peakRatio"] == 0.3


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


@pytest.mark.parametrize(
    ("pc", "mobile", "expected"),
    [
        (4590, 23000, 27590),
        ("< 10", 175, "PC < 10, 모바일 175"),
        (10, "< 10", "PC 10, 모바일 < 10"),
        ("< 10", "< 10", "PC < 10, 모바일 < 10"),
    ],
)
def test_monthly_searches_add_only_numbers(pc, mobile, expected) -> None:
    # ROC-88: "< 10"이 하나라도 있으면 더하지 않고 문자열로 둔다.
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
