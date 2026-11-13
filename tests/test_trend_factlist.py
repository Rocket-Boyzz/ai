"""ROC-88: 사실 목록과 유의할 점 코드(app/trends/factlist.py). ADR 초안 4절 그래프 2·3단계."""

from app.trends.factlist import CAUTION_LABELS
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


def facts_of(analysis, term):
    return [f for f in analysis.facts if f.term == term]


def codes_of(analysis):
    return [(c.code, c.term) for c in analysis.cautions]


def test_fact_ids_are_sequential_and_polarity_is_one_of_three() -> None:
    analysis = analysed(fixture("realistic"))[2]

    assert [f.id for f in analysis.facts] == [
        f"F{i}" for i in range(1, len(analysis.facts) + 1)
    ]
    assert {f.polarity for f in analysis.facts} <= {"positive", "negative", "neutral"}


def test_trend_polarity_rises_positive_falls_negative_flat_neutral() -> None:
    analysis = analysed(
        request_body([element("가", UP), element("나", DOWN), element("다", FULL)])
    )[2]
    trend = {f.term: f.polarity for f in analysis.facts if "최근 4주" in f.text}

    assert trend == {"가": "positive", "나": "negative", "다": "neutral"}


def test_sparse_item_has_no_trend_gender_age_facts() -> None:
    values = [10.0, 10.0, None, None, 20.0, 20.0, 20.0, 20.0]
    analysis = analysed(request_body([element("가", values), element("나", FULL)]))[2]
    texts = [f.text for f in facts_of(analysis, "가")]

    assert any("클릭이 적어" in t for t in texts)
    assert not any(
        "클릭 지수" in t or "클릭 성별" in t or "클릭 비중이 큰 연령" in t
        for t in texts
    )
    assert ("FEW_WEEKS", "가") in codes_of(analysis)
    # FEW_WEEKS의 근거는 부정 사실이다.
    caution = next(c for c in analysis.cautions if c.code == "FEW_WEEKS")
    assert analysis.polarity[caution.fact_id] == "negative"


def test_sparse_with_decided_direction_has_no_few_weeks_code() -> None:
    values = [10.0, 10.0, 10.0, 10.0, 20.0, 20.0, 20.0, None]  # 7주지만 방향은 정해진다
    analysis = analysed(request_body([element("가", values), element("나", FULL)]))[2]

    assert ("FEW_WEEKS", "가") not in codes_of(analysis)
    assert not any("클릭 지수" in f.text for f in facts_of(analysis, "가"))


def test_down_code_only_for_non_sparse_down_items() -> None:
    analysis = analysed(request_body([element("가", DOWN), element("나", FULL)]))[2]

    assert codes_of(analysis) == [("DOWN", "가")]


def test_low_interest_trend_is_neutral_and_codes_follow() -> None:
    body = request_body(
        [
            element("큰", [100.0] * 8),
            element("작은", [0.2, 0.2, 0.2, 0.2, 0.1, 0.1, 0.1, 0.1]),
        ]
    )
    analysis = analysed(body)[2]
    trend = next(f for f in facts_of(analysis, "작은") if "최근 4주" in f.text)

    # 내리는 요소지만 관심이 매우 적어 변화 폭이 크게 보일 수 있으므로 중립이다.
    assert trend.polarity == "neutral"
    assert "변화 폭이 크게 보일 수 있음" in trend.text
    assert ("LOW_INTEREST", "작은") in codes_of(analysis)
    assert ("DOWN", "작은") in codes_of(analysis)
    share = next(f for f in facts_of(analysis, "작은") if "식품 안 비중" in f.text)
    assert share.polarity == "negative"


def test_no_rank_facts_when_fewer_than_two_to_compare() -> None:
    analysis = analysed(request_body([element("가", FULL)]))[2]
    texts = [f.text for f in analysis.facts]

    assert not any("식품 안 비중" in t for t in texts)
    assert not any("위(" in t for t in texts)


def test_rank_facts_polarity_for_ingredient_and_form() -> None:
    body = request_body(
        [
            element("일등", [100.0] * 8),
            element("중간", [40.0] * 8),
            element("꼴찌", [5.0] * 8, type="form"),
        ]
    )
    analysis = analysed(body)[2]
    share = {f.term: f.polarity for f in analysis.facts if "식품 안 비중" in f.text}

    assert share == {"일등": "positive", "중간": "neutral", "꼴찌": "negative"}


def test_product_share_fact_is_neutral_with_structural_note() -> None:
    body = request_body(
        [element("재료", [100.0] * 8), element("상품", [2.0] * 8, type="product")]
    )
    analysis = analysed(body)[2]
    fact = next(f for f in facts_of(analysis, "상품") if "식품 안 비중" in f.text)

    assert fact.polarity == "neutral"
    assert "식품에서 상품 낱말 비중은 구조적으로 작게 나옴" in fact.text
    # 상품 종류는 비중 기반 코드를 갖지 않는다.
    assert "LOW_INTEREST" not in {c.code for c in analysis.cautions}


def test_search_rank_fact_first_is_positive() -> None:
    body = request_body(
        [element("가", FULL), element("나", FULL)],
        volumes=[volume("가", "element", 500, 500), volume("나", "element", 5, 5)],
    )
    analysis = analysed(body)[2]
    search = {f.term: f.polarity for f in analysis.facts if "월 검색 수" in f.text}

    assert search == {"가": "positive", "나": "neutral"}


def test_compound_facts_by_weeks_with_data() -> None:
    body = request_body(
        [element(t, FULL) for t in ("가", "나", "다", "라")],
        compounds=[
            compound("가", "가상품", FULL),
            compound("나", "나상품", [20.0] * 5 + [None] * 3),
            compound("다", "다상품", [20.0] * 2 + [None] * 6),
            compound("라", "라상품", [None] * 8),
        ],
    )
    analysis = analysed(body)[2]
    by_term = {
        t: next(f for f in facts_of(analysis, t) if "상품" in f.text and "'" in f.text)
        for t in "가나다라"
    }

    assert by_term["가"].polarity == "positive"
    assert "8주 내내" in by_term["가"].text
    assert by_term["나"].polarity == "negative"
    assert "클릭이 적음" in by_term["나"].text  # 3~7주
    assert by_term["다"].polarity == "negative"
    assert "값이 적음" in by_term["다"].text  # 1~2주
    assert by_term["라"].polarity == "negative"
    assert "클릭 값이 없음" in by_term["라"].text


def test_compound_rank_first_is_positive() -> None:
    body = request_body(
        [element("가", FULL), element("나", FULL)],
        compounds=[
            compound("가", "가상품", [40.0] * 8),
            compound("나", "나상품", [10.0] * 8),
        ],
    )
    analysis = analysed(body)[2]
    ranks = {f.term: f.polarity for f in analysis.facts if "합성어 중" in f.text}

    assert ranks == {"가": "positive", "나": "neutral"}


def test_weak_in_product_for_top_half_element_with_weak_compound() -> None:
    body = request_body(
        [
            element("강", [100.0] * 8),
            element("약", [5.0] * 8),
            element("더약", [1.0] * 8),
            element("최약", [0.5] * 8),
        ],
        compounds=[
            compound("강", "강상품", [None] * 8),
            compound("최약", "최약상품", [None] * 8),
        ],
    )
    analysis = analysed(body)[2]

    # 위쪽 절반인 강은 코드가 붙고, 아래쪽인 최약은 합성어가 없어도 붙지 않는다.
    assert ("WEAK_IN_PRODUCT", "강") in codes_of(analysis)
    assert ("WEAK_IN_PRODUCT", "최약") not in codes_of(analysis)


def test_weak_in_product_not_for_product_type_or_good_compound() -> None:
    body = request_body(
        [element("강", [100.0] * 8), element("약", [5.0] * 8)],
        compounds=[
            compound("강", "강상품", FULL),
            compound("약", "약상품", [None] * 8),
        ],
    )
    analysis = analysed(body)[2]

    assert ("WEAK_IN_PRODUCT", "강") not in codes_of(analysis)
    # 약은 식품 안 2위(2개 중 위쪽 절반은 1개)라 아래쪽이다.
    assert ("WEAK_IN_PRODUCT", "약") not in codes_of(analysis)


def test_weak_in_product_uses_search_rank_too() -> None:
    body = request_body(
        [element("가", [100.0] * 8), element("나", [5.0] * 8)],
        compounds=[compound("나", "나상품", [None] * 8)],
        volumes=[volume("가", "element", 1, 1), volume("나", "element", 9000, 9000)],
    )
    analysis = analysed(body)[2]

    # 식품 비중은 아래쪽이지만 검색 수 1위라 위쪽 절반이다.
    assert ("WEAK_IN_PRODUCT", "나") in codes_of(analysis)
    caution = next(c for c in analysis.cautions if c.code == "WEAK_IN_PRODUCT")
    assert caution.detail == "나상품"
    assert analysis.polarity[caution.fact_id] == "negative"


def test_missing_code_for_no_data_and_failed_elements() -> None:
    analysis = analysed(fixture("partial-failure"))[2]

    assert ("MISSING", "짜장") in codes_of(analysis)
    failed = next(c for c in analysis.cautions if c.code == "MISSING")
    assert analysis.polarity[failed.fact_id] == "negative"
    assert (
        "조회에 실패" in next(f for f in analysis.facts if f.id == failed.fact_id).text
    )

    no_data = analysed(request_body([element("가", FULL), element("나", [None] * 8)]))[
        2
    ]
    assert ("MISSING", "나") in codes_of(no_data)


def test_few_combination_searches_below_one_hundred() -> None:
    body = request_body(
        [element("가", FULL), element("나", FULL)],
        volumes=[
            volume("가나", "combination", 30, 60),
            volume("나가", "combination", 60, 60),
            volume("가가", "combination", "< 10", 50),
            volume("나나", "combination", "< 10", "< 10"),
        ],
    )
    analysis = analysed(body)[2]
    few = {c.term for c in analysis.cautions if c.code == "FEW_COMBINATION_SEARCHES"}

    assert few == {"가나", "가가", "나나"}
    assert analysis.combinations == {
        "가나": True,
        "나가": False,
        "가가": True,
        "나나": True,
    }
    positive = next(f for f in analysis.facts if f.term == "나가")
    assert positive.polarity == "positive"


def test_codes_are_in_table_order_and_labels_cover_them() -> None:
    analysis = analysed(fixture("ranked"))[2]

    assert analysis.codes == [c for c in CAUTION_LABELS if c in set(analysis.codes)]
    assert set(analysis.codes) <= set(CAUTION_LABELS)
    assert "UPPER_CATEGORY" not in CAUTION_LABELS
    assert "EXTRA" not in CAUTION_LABELS


def test_every_code_has_a_basis_fact_that_is_not_positive() -> None:
    for name in ("realistic", "sparse", "ranked", "partial-failure", "all-failed"):
        analysis = analysed(fixture(name))[2]
        ids = analysis.polarity
        for caution in analysis.cautions:
            assert caution.fact_id in ids
            # 코드의 근거는 약점의 근거가 되므로 긍정 사실뿐이면 안 된다.
            assert ids[caution.fact_id] != "positive", (name, caution)


def test_insight_count_is_one_for_single_element() -> None:
    assert analysed(fixture("single-element"))[2].insight_count == 1
    assert analysed(fixture("realistic"))[2].insight_count == 3


def test_element_without_compound_group_has_no_compound_facts() -> None:
    analysis = analysed(fixture("single-element"))[2]

    assert not any("합성어" in f.text for f in analysis.facts)
    assert analysis.compounds == {}
