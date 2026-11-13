"""ROC-91: 인사이트 평가용 집계 사례(tests/fixtures/insight)가 서로 맞는지 확인한다.

원천 이벤트 요약표(source-*.csv)에서 손으로 다시 계산한 값이 aggregate.json(입력)과
expected.json(기대 결과)에 그대로 들어 있는지만 본다. LLM은 호출하지 않는다.
"""

import csv
import json
from decimal import Decimal
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures" / "insight"
CASES = ["normal", "small-sample", "repeat-purchase", "no-data"]

SMALL_SAMPLE_LIMIT = 30  # ADR-016(제안): 고유 조회자 30명 미만이 소표본
AGE_GROUPS = ["10대", "20대", "30대", "40대", "50대+"]  # ADR-027
GENDERS = ["여", "남"]
COUNTS = ["views", "purchases", "uniqueViewers", "uniqueBuyers"]
# AI 서버 API 명세 6장·ai-agent-rules의 PoC 예시. 실제 목록은 미확정(ADR-017, S-10)이라 예시 확인용으로만 쓴다.
BANNED_PHRASES = [
    "적정가는",
    "적정 가격은",
    "적정가로 확정",
    "성공을 보장",
    "반드시 성공",
    "확실히 팔",
    "무조건 팔",
    "구매력이 높",
    "구매력이 낮",
]


def load_json(case: str, name: str) -> dict:
    return json.loads((FIXTURES / case / name).read_text(encoding="utf-8"))


def load_rows(case: str, name: str) -> list[dict]:
    with (FIXTURES / case / name).open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    return [{k: int(v) if k in COUNTS else v for k, v in row.items()} for row in rows]


def rate(buyers: int, viewers: int) -> float | None:
    # 전환율 = 고유 구매자 ÷ 고유 조회자. 소수 3자리는 API 명세 예시(0.417)를 따른다(반올림 규칙은 확인 필요).
    return round(buyers / viewers, 3) if viewers else None


def lookup(data: dict, path: str):
    for key in path.split("."):
        data = data[key]
    return data


def source_segments(cells: list[dict]) -> dict[str, dict[str, list[int]]]:
    """원천 셀(연령대×성별)을 세 가지 고객군으로 합친다. 값은 [고유 조회자, 고유 구매자]."""
    scopes: dict[str, dict[str, list[int]]] = {
        "ageGroup": {},
        "gender": {},
        "ageGroupGender": {},
    }
    for c in cells:
        keys = {
            "ageGroup": c["ageGroup"],
            "gender": c["gender"],
            "ageGroupGender": f"{c['ageGroup']}·{c['gender']}",
        }
        for scope, group in keys.items():
            total = scopes[scope].setdefault(group, [0, 0])
            total[0] += c["uniqueViewers"]
            total[1] += c["uniqueBuyers"]
    return scopes


@pytest.mark.parametrize("case", CASES)
def test_roc91_source_cells_are_plausible(case: str) -> None:
    for c in load_rows(case, "source-cells.csv"):
        assert c["ageGroup"] in AGE_GROUPS
        assert c["gender"] in GENDERS
        # 구매자는 상세를 조회한 소비자이고, 반복 조회·구매는 조회 수·구매 수에만 더해진다.
        assert c["uniqueBuyers"] <= c["uniqueViewers"] <= c["views"]
        assert c["uniqueBuyers"] <= c["purchases"]


@pytest.mark.parametrize("case", CASES)
def test_roc91_core_and_trend_match_source(case: str) -> None:
    aggregate = load_json(case, "aggregate.json")
    cells = load_rows(case, "source-cells.csv")
    weeks = load_rows(case, "source-weeks.csv")
    total = {k: sum(c[k] for c in cells) for k in COUNTS}

    assert aggregate["core"] == total
    assert aggregate["conversionRate"] == rate(
        total["uniqueBuyers"], total["uniqueViewers"]
    )

    # 주별 표: 조회 수·구매 수는 합이 같고, 고유 수는 두 주 모두에 나온 소비자(both)를 한 번만 센다.
    periods = [w for w in weeks if w["period"] != "both"]
    both = next((w for w in weeks if w["period"] == "both"), dict.fromkeys(COUNTS, 0))
    assert sum(w["views"] for w in periods) == total["views"]
    assert sum(w["purchases"] for w in periods) == total["purchases"]
    assert (
        sum(w["uniqueViewers"] for w in periods) - both["uniqueViewers"]
        == total["uniqueViewers"]
    )
    assert (
        sum(w["uniqueBuyers"] for w in periods) - both["uniqueBuyers"]
        == total["uniqueBuyers"]
    )
    assert aggregate["trend"] == [
        {
            "period": w["period"],
            **{k: w[k] for k in COUNTS},
            "conversionRate": rate(w["uniqueBuyers"], w["uniqueViewers"]),
        }
        for w in periods
    ]


@pytest.mark.parametrize("case", CASES)
def test_roc91_segments_match_source_and_small_sample_flag(case: str) -> None:
    aggregate = load_json(case, "aggregate.json")
    expected = source_segments(load_rows(case, "source-cells.csv"))

    for scope, groups in expected.items():
        assert {s["group"]: s for s in aggregate["segments"][scope]} == {
            group: {
                "group": group,
                "uniqueViewers": viewers,
                "uniqueBuyers": buyers,
                "rate": rate(buyers, viewers),
                "smallSample": viewers < SMALL_SAMPLE_LIMIT,
            }
            for group, (viewers, buyers) in groups.items()
        }


@pytest.mark.parametrize("case", CASES)
def test_roc91_expected_matches_aggregate(case: str) -> None:
    aggregate = load_json(case, "aggregate.json")
    expected = load_json(case, "expected.json")
    segments = {
        (scope, s["group"]): s
        for scope, rows in aggregate["segments"].items()
        for s in rows
    }

    # 인용해도 되는 수치는 집계 값 그대로다.
    for item in expected["citable"]["metrics"]:
        assert lookup(aggregate, item["path"]) == item["value"]
    # 인용 가능한 고객군은 소표본이 아닌 고객군 전부이고, 소표본 고객군 목록은 집계 표시와 같다.
    for item in expected["citable"]["segments"]:
        segment = segments[(item["scope"], item["group"])]
        assert not segment["smallSample"]
        assert {k: v for k, v in item.items() if k != "scope"} == {
            k: v for k, v in segment.items() if k != "smallSample"
        }
    assert len(expected["citable"]["segments"]) == sum(
        not s["smallSample"] for s in segments.values()
    )
    assert expected["smallSampleGroups"] == {
        scope: [s["group"] for s in rows if s["smallSample"]]
        for scope, rows in aggregate["segments"].items()
    }

    # 틀린 수치 예시는 실제로 집계 값과 달라야 한다.
    known = {
        m["metric"]: m["value"] for m in expected["citable"]["metrics"] if "metric" in m
    }
    for wrong in expected["wrongNumbers"]:
        assert wrong["metric"] not in known or wrong["value"] != known[wrong["metric"]]

    # 금지 표현 예시는 금지 표현을 담고, 소표본 결론 예시와 허용 예시는 담지 않는다.
    for text in expected["bannedPhraseExamples"]:
        assert any(p in text for p in BANNED_PHRASES)
    small = expected["smallSampleExamples"]
    for text in small["allowed"]:
        assert not any(p in text for p in BANNED_PHRASES)
    assert bool(small["violation"]) == any(expected["smallSampleGroups"].values())


@pytest.mark.parametrize("case", CASES)
def test_roc91_outcome_matches_collected_reactions(case: str) -> None:
    aggregate = load_json(case, "aggregate.json")
    expected = load_json(case, "expected.json")

    if aggregate["core"]["uniqueViewers"] == 0:
        # 수집된 반응이 없으면 인사이트를 만들지 않고 NO_DATA로 끝낸다(AI 서버 API 명세 6~7장).
        assert expected["outcome"] == "FAILED"
        assert expected["error"] == {"code": "NO_DATA", "httpStatus": 422}
        assert expected["citable"] == {"metrics": [], "segments": []}
    else:
        assert expected["outcome"] == "COMPLETED"
        assert expected["error"] is None


# ROC-239 대표 입력이 backend(ROC-212 KeyTargetComparison·JudgementLabels) 규칙과 맞는지 본다.
CLOSE_SENTENCE = " 상위 두 후보의 전환율 차이가 기준 1%p 미만이라 근소합니다."
DISTINCT_SENTENCE = " 상위 두 후보의 전환율 차이가 기준 1%p 이상이라 차이가 있습니다."


@pytest.mark.parametrize(
    ("name", "code", "sentence"),
    [
        ("key-target-close-input.json", "close", CLOSE_SENTENCE),
        ("key-target-distinct-input.json", "distinct", DISTINCT_SENTENCE),
    ],
)
def test_key_target_fixture_follows_backend_rule(name, code, sentence) -> None:
    data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    metrics = data["metrics"]
    rates = [
        Decimal(str(metrics[f"{group} 가상 구매 전환율(%)"]))
        for group in data["keyTargetGroups"]
    ]
    gap = rates[0] - rates[1]
    target = next(card for card in data["judgements"] if card["key"] == "target")

    assert rates == sorted(rates, reverse=True)  # 전환율 높은 순(1위가 맨 앞)
    assert Decimal(str(metrics["핵심 타깃 1·2위 전환율 차이(%p)"])) == gap
    assert data["keyTargetGap"] == {"code": "close" if gap < 1 else "distinct"}
    assert data["keyTargetGap"]["code"] == code
    assert target["basis"].endswith(sentence)
