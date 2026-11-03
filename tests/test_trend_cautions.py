"""ROC-88: 유의할 점 코드(서버가 조건으로 고름)와 서버 문장 틀(ADR 초안 2026-11-03 4절)."""

import json
from pathlib import Path

import pytest

from app.trends.cautions import (
    CAUTION_LABELS,
    DOWN,
    FEW_COMBINATION_SEARCHES,
    FEW_COMBINATION_SEARCHES_BELOW,
    FEW_WEEKS,
    LOW_INTEREST,
    MISSING,
    UPPER_CATEGORY,
    ServerCaution,
    assign_ids,
    caution_targets,
    needs_extra,
    server_cautions,
)
from app.trends.facts import build_facts, overview_evidence
from app.trends.schemas import TrendRequest
from app.trends.sentences import (
    EXTRA_TEMPLATE,
    LOW_INTEREST_NOTE,
    item_caution,
    template_caution,
    template_note,
    template_texts,
    trend_sentence,
)
from app.trends.validate import ReplyRules, validate_reply

FIXTURES = Path(__file__).parent / "fixtures" / "trend"


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def analyze(body: dict):
    request = TrendRequest.model_validate(body)
    items = build_facts(request)
    return request, items, server_cautions(items, request)


def codes(body: dict) -> list[str]:
    return [c.code for c in analyze(body)[2]]


def upper_body() -> dict:
    body = load("realistic.json")
    body["groups"][1]["categoryName"] = "라면"
    body["groups"][1]["requestedCategoryName"] = "봉지라면"
    return body


def no_server_code_body() -> dict:
    body = load("realistic.json")
    # 짜장도 오르는 것으로 바꿔 서버 코드가 하나도 없는 요청을 만든다.
    body["groups"][0]["items"][1]["weekly"] = body["groups"][0]["items"][0]["weekly"]
    return body


def test_labels_are_fixed_screen_names() -> None:
    assert CAUTION_LABELS == {
        "DOWN": "내리는 요소",
        "LOW_INTEREST": "관심이 적은 요소",
        "FEW_WEEKS": "값이 적은 요소",
        "UPPER_CATEGORY": "상위 분야로 본 요소",
        "MISSING": "조회되지 않은 요소",
        "FEW_COMBINATION_SEARCHES": "함께 찾는 검색이 적음",
        "EXTRA": "근거에서 추가",
    }


def test_down_item_makes_down_code() -> None:
    _, _, cautions = analyze(load("realistic.json"))

    assert [(c.code, c.terms) for c in cautions] == [("DOWN", ("짜장",))]
    # 서버 코드가 있으면 EXTRA는 선택이다.
    assert needs_extra(cautions) is False


def test_codes_follow_table_order_and_group_terms_in_one_caution() -> None:
    # sparse: 값이 적은 닭가슴살·닭가슴살피자는 FEW_WEEKS 하나에 함께 담긴다.
    _, _, cautions = analyze(load("sparse.json"))

    assert [c.code for c in cautions] == [
        "LOW_INTEREST",
        "FEW_WEEKS",
        "MISSING",
        "FEW_COMBINATION_SEARCHES",
    ]
    by_code = {c.code: c for c in cautions}
    assert by_code["LOW_INTEREST"].terms == ("닭가슴살피자",)
    assert by_code["FEW_WEEKS"].terms == ("닭가슴살", "닭가슴살피자")
    assert by_code["MISSING"].terms == ("닭",)
    # 바베큐피자 "20회 미만"만 해당한다. 매운피자 150회는 기준 이상이다.
    assert by_code["FEW_COMBINATION_SEARCHES"].searches == (
        ("바베큐피자", "20회 미만"),
    )


def test_upper_category_code_has_requested_and_queried_names() -> None:
    _, _, cautions = analyze(upper_body())

    by_code = {c.code: c for c in cautions}
    assert list(by_code) == ["DOWN", "UPPER_CATEGORY"]
    assert by_code["UPPER_CATEGORY"].pairs == (("봉지라면", "라면"),)


def test_failed_and_no_data_items_make_missing_code() -> None:
    assert codes(load("partial-failure.json")) == ["MISSING"]
    assert codes(load("all-failed.json")) == ["MISSING"]
    assert codes(load("no-data.json")) == ["MISSING"]


def test_no_server_code_requires_extra() -> None:
    _, _, cautions = analyze(no_server_code_body())

    assert cautions == []
    assert needs_extra(cautions) is True


@pytest.mark.parametrize(
    ("pc", "mobile", "expected"),
    [
        (50, 49, True),  # 합계 99
        (50, 50, False),  # 합계 100은 기준 이상
        ("< 10", 175, False),  # "175회 이상"
        ("< 10", 50, True),  # "50회 이상"도 기준값 미만에서 시작한다
        ("< 10", "< 10", True),  # "20회 미만"
    ],
)
def test_few_combination_searches_threshold(pc, mobile, expected) -> None:
    body = load("realistic.json")
    body["searchVolume"][-1]["monthlyPc"] = pc
    body["searchVolume"][-1]["monthlyMobile"] = mobile

    assert ("FEW_COMBINATION_SEARCHES" in codes(body)) is expected
    assert FEW_COMBINATION_SEARCHES_BELOW == 100


def test_combination_without_value_is_not_few_searches() -> None:
    # 조회 실패한 조합은 적다고 말할 수 없다(0으로 채우지 않는다).
    assert "FEW_COMBINATION_SEARCHES" not in codes(load("all-failed.json"))


def test_same_term_in_two_groups_is_named_with_category() -> None:
    body = load("realistic.json")
    upper = dict(body["groups"][1])
    upper["categoryName"] = "라면"
    truffle = body["groups"][0]["items"][0]
    upper["items"] = [{**truffle, "term": "짜장", "queriedTerm": "짜장"}]
    body["groups"].append(upper)

    _, _, cautions = analyze(body)

    assert cautions[0].terms == ("짜장(식품 분야)",)


def test_ids_follow_elements_then_product_order_for_ok_items_only() -> None:
    _, items, _ = analyze(load("partial-failure.json"))

    # 짜장(index 1)은 failed라 id가 없다.
    assert assign_ids(items) == {0: "e1", 2: "p1"}


def test_ids_continue_across_product_groups() -> None:
    body = load("realistic.json")
    upper = dict(body["groups"][1])
    upper["categoryName"] = "라면"
    upper["items"] = [{**upper["items"][0], "term": "라면", "queriedTerm": "라면"}]
    body["groups"].append(upper)

    _, items, _ = analyze(body)

    assert list(assign_ids(items).values()) == ["e1", "e2", "p1", "p2"]


# 서버 문장: 항목 trend·caution·note


def items_by_term(name: str) -> dict:
    _, items, _ = analyze(load(name))
    return {item.term: item for item in items}


def test_trend_sentences_by_direction() -> None:
    realistic = items_by_term("realistic.json")
    sparse = items_by_term("sparse.json")

    assert trend_sentence(realistic["트러플"]) == (
        "최근 4주 클릭 지수가 이전 4주보다 25.62% 올랐습니다."
    )
    # 하락은 부호를 떼고 쓴다(기존 규칙).
    assert trend_sentence(realistic["짜장"]) == (
        "최근 4주 클릭 지수가 이전 4주보다 15.15% 내렸습니다."
    )
    assert trend_sentence(sparse["피자"]) == (
        "최근 4주 클릭 지수가 이전 4주와 비슷합니다(0.81%)."
    )
    assert trend_sentence(sparse["닭가슴살"]) == (
        "값이 있는 주가 적어 오르내림을 판단하지 않았습니다."
    )


def test_note_template_uses_age_top() -> None:
    realistic = items_by_term("realistic.json")

    assert template_note(realistic["트러플"]) == "30·40대 클릭 비중이 높습니다."
    assert template_note(realistic["짜장"]) == "50·40대 클릭 비중이 높습니다."


def test_low_interest_caution_is_fixed_sentence() -> None:
    sparse = items_by_term("sparse.json")

    assert item_caution(sparse["닭가슴살피자"]) == LOW_INTEREST_NOTE
    assert LOW_INTEREST_NOTE == "관심이 적어 변화 폭이 크게 보일 수 있습니다."
    assert item_caution(sparse["피자"]) is None


# 서버 문장 틀: 유의할 점


def sentences_of(body: dict) -> dict[str, str]:
    return {c.code: template_caution(c) for c in analyze(body)[2]}


def test_caution_templates_follow_adr_table() -> None:
    sparse = sentences_of(load("sparse.json"))

    assert sparse["LOW_INTEREST"] == (
        "닭가슴살피자는 같은 분야에서 관심이 매우 적어, 변화 폭이 실제보다 크게 보일 수 있습니다."
    )
    assert sparse["FEW_WEEKS"] == (
        "닭가슴살·닭가슴살피자는 값이 있는 주가 적어 오르내림을 판단하지 않았습니다."
    )
    assert sparse["MISSING"] == "닭은 조회되지 않아 해석에서 빠졌습니다."
    assert sparse["FEW_COMBINATION_SEARCHES"] == (
        "바베큐피자 검색은 한 달 20회 미만이라, 두 요소를 함께 찾는 소비자는 아직 적습니다."
    )
    assert sentences_of(load("realistic.json"))["DOWN"] == (
        "짜장은 최근 4주 관심이 이전 4주보다 내려가고 있습니다."
    )
    assert sentences_of(upper_body())["UPPER_CATEGORY"] == (
        "봉지라면 분야 데이터가 부족해 라면 분야 기준으로 보았으며, "
        "세부 카테고리의 흐름과 다를 수 있습니다."
    )


def test_several_combinations_share_one_sentence() -> None:
    body = load("sparse.json")
    body["searchVolume"][-1].update(monthlyPc=30, monthlyMobile=20)

    sentence = sentences_of(body)["FEW_COMBINATION_SEARCHES"]

    assert sentence == (
        "바베큐피자(20회 미만)·매운피자(50회) 검색은 한 달 검색 수가 적어, "
        "두 요소를 함께 찾는 소비자는 아직 적습니다."
    )


def test_josa_follows_last_syllable() -> None:
    body = load("realistic.json")
    item = body["groups"][0]["items"][1]
    item.update(term="짜장면", queriedTerm="짜장면")
    assert sentences_of(body)["DOWN"].startswith("짜장면은 ")

    item.update(term="카레", queriedTerm="카레")
    assert sentences_of(body)["DOWN"].startswith("카레는 ")


def test_template_texts_fill_every_cell() -> None:
    request, items, cautions = analyze(load("realistic.json"))

    texts = template_texts(items, overview_evidence(items, request), cautions)

    assert texts["headline"] == (
        "최근 4주 관심이 오른 요소는 트러플·봉지라면이고, 내린 요소는 짜장입니다."
    )
    assert texts["signals"] == [
        "클릭 비중이 큰 연령이 겹치는 곳은 40대(트러플·짜장·봉지라면), 50대(짜장·봉지라면)입니다.",
        "조합의 월 검색 수는 트러플짜장 175회 이상입니다.",
    ]
    assert texts["cautions"] == {
        "DOWN": "짜장은 최근 4주 관심이 이전 4주보다 내려가고 있습니다."
    }
    assert texts["nextChecks"] == [
        "가상 쇼핑몰에서 조회·가상 구매 반응을 연령대별로 나눠 확인합니다."
    ]
    assert texts["notes"] == {
        0: "30·40대 클릭 비중이 높습니다.",
        1: "50·40대 클릭 비중이 높습니다.",
        2: "50·40대 클릭 비중이 높습니다.",
    }


def test_template_without_server_code_uses_extra_sentence() -> None:
    request, items, cautions = analyze(no_server_code_body())

    texts = template_texts(items, overview_evidence(items, request), cautions)

    assert texts["cautions"] == {"EXTRA": EXTRA_TEMPLATE}
    assert EXTRA_TEMPLATE == (
        "외부 관심도는 가상 쇼핑몰에서의 실제 반응과 다를 수 있습니다."
    )


def test_template_signal_falls_back_to_first_element_searches() -> None:
    # 겹치는 연령도 조합 검색 수도 없으면 첫 요소의 월 검색 수 문장이다.
    body = load("sparse.json")
    body["searchVolume"] = [v for v in body["searchVolume"] if v["kind"] == "element"]
    request, items, cautions = analyze(body)
    evidence = overview_evidence(items, request)
    evidence["sharedAgeTop"] = []

    texts = template_texts(items, evidence, cautions)

    assert len(texts["signals"]) == 1
    assert "월 검색 수" in texts["signals"][0]


def test_template_without_ok_item_has_no_signals_and_no_notes() -> None:
    request, items, cautions = analyze(load("all-failed.json"))

    texts = template_texts(items, overview_evidence(items, request), cautions)

    assert texts["signals"] == []
    assert texts["notes"] == {}
    assert list(texts["cautions"]) == ["MISSING"]


def test_template_cautions_always_name_their_targets() -> None:
    # 틀 문장은 cautionTarget 검사를 항상 통과해야 한다(서버가 쓴 문장이 서버 검사에 걸리면 안 된다).
    cautions = [
        ServerCaution(DOWN, ("짜장", "닭가슴살(식품 분야)")),
        ServerCaution(LOW_INTEREST, ("트러플",)),
        ServerCaution(FEW_WEEKS, ("피자",)),
        ServerCaution(UPPER_CATEGORY, pairs=(("봉지라면", "라면"), ("김치", "반찬"))),
        ServerCaution(UPPER_CATEGORY, pairs=(("봉지라면", "라면"),)),
        ServerCaution(MISSING, ("닭",)),
        ServerCaution(
            FEW_COMBINATION_SEARCHES, searches=(("트러플짜장", "20회 미만"),)
        ),
        ServerCaution(
            FEW_COMBINATION_SEARCHES, searches=(("트러플짜장", 80), ("바베큐피자", 50))
        ),
    ]

    for caution in cautions:
        rules = ReplyRules(
            (), cautions=(caution.code,), caution_targets=caution_targets([caution])
        )
        reply = {
            "headline": "x.",
            "signals": ["x."],
            "cautions": [{"code": caution.code, "text": template_caution(caution)}],
            "nextChecks": ["가상 쇼핑몰 x."],
            "notes": [],
        }
        result = validate_reply(json.dumps(reply, ensure_ascii=False), rules)

        assert result.checks["cautionTarget"] == "pass", caution
