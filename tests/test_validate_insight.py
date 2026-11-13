"""ROC-93: validate_insight의 수치 뽑기·허용 값 규칙(ai ADR 2026-11-02 결정 1·2). TC 수준 동작은 ai-insight.feature에 있다."""

import json
from decimal import Decimal

import pytest

from app.tools.validate_insight import (
    allowed_numbers,
    extract_numbers,
    metric_unit,
    validate_insight,
)
from tests.insight_inputs import (
    CHARTS,
    key_target_close_input,
    key_target_distinct_input,
    sample_input,
)


def numbers(text: str) -> list[tuple[str, str | None]]:
    return [(str(n.value), n.unit) for n in extract_numbers(text)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("전환율은 14.6%입니다", [("14.6", "%")]),
        ("조회 수 1,000건", [("1000", "건")]),
        ("조회자 30 명", [("30", "명")]),  # 단위 앞 공백 한 칸까지
        ("구매 3회", [("3", "건")]),  # 회는 건과 같은 단위
        ("평균보다 5%p 높습니다", [("5", "%p")]),  # %p는 %와 다른 단위
        ("5%P", [("5", "%p")]),  # %p 표기 차이는 같은 단위(ADR 2026-11-02 결정 1)
        ("5%포인트", [("5", "%p")]),
        ("5% 포인트", [("5", "%p")]),
        ("5퍼센트포인트", [("5", "%p")]),
        ("5 퍼센트 포인트", [("5", "%p")]),
        ("+5%와 -3명", [("5", "%"), ("3", "명")]),  # 부호는 떼고 값만
        ("9~23%", [("9", None), ("23", "%")]),  # 범위는 숫자마다 따로
        ("15/100", [("15", None), ("100", None)]),
        ("두 배, 첫 주", []),  # 한글 수사는 수치가 아님
        ("2주 더", [("2", None)]),
        ("1,863원입니다", [("1863", "원")]),
        ("약 1.51배 높습니다", [("1.51", "배")]),
        ("1.51 배", [("1.51", "배")]),
    ],
)
def test_extract_numbers(text, expected) -> None:
    assert numbers(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "2026-10-19 주부터",  # ISO 날짜
        "20대 여성",
        "20~30대",
        "50대 이상",
        "1·2위 차이",  # 순위 표기(ROC-239). 지표 이름 '핵심 타깃 1·2위 전환율 차이(%p)'를 글에 쓸 수 있다
        "1위와 2위",
    ],
)
def test_dates_and_age_groups_are_not_numbers(text) -> None:
    assert extract_numbers(text) == []


def test_text_is_nfc_normalized() -> None:
    # 자모가 나뉜(NFD) '명'도 단위로 읽는다.
    import unicodedata

    assert numbers(unicodedata.normalize("NFD", "30명")) == [("30", "명")]


@pytest.mark.parametrize(
    ("name", "unit"),
    [
        ("가상 구매 전환율(%)", "%"),
        ("연령대 20대 가상 구매 전환율(%)", "%"),
        ("고유 조회자 수", "명"),
        ("성별 여 고유 가상 구매자 수", "명"),
        ("조회 수", "건"),
        ("2026-10-19 주 가상 구매 수", "건"),
        ("테스트 상품 100g당 가격(원)", "원"),
        ("카테고리 100ml당 가격 중앙값(원)", "원"),
        ("기존 상품 대비 상대 반응(배)", "배"),
        ("고유 노출자 수", "명"),
        ("노출 대비 조회율(%)", "%"),
        ("가상 구매 전환율 95% 구간 상한(%)", "%"),
        ("카테고리 중앙값 대비 가격 차이(%)", "%"),
        ("핵심 타깃 1·2위 전환율 차이(%p)", "%p"),
        ("연령대·성별 20대·여 전체 대비 배수(배)", "배"),
    ],
)
def test_metric_unit(name, unit) -> None:
    assert metric_unit(name) == unit


def test_allowed_numbers_come_from_metrics_basis_and_small_sample_rule() -> None:
    agent_input = {
        "metrics": {"고유 조회자 수": 100, "가상 구매 전환율(%)": 14.6},
        "judgements": [
            {
                "key": "trend",
                "label": "기간 추이",
                "judgement": {"code": "rising", "tone": "positive", "label": "상승"},
                "basis": "조회자가 20명 늘었다",
            }
        ],
        "smallSampleRule": "고유 조회자 30명 미만",
    }

    assert allowed_numbers(agent_input) == {
        "명": {Decimal(100), Decimal(20), Decimal(30)},
        "%": {Decimal("14.6")},
    }


def test_allowed_numbers_without_cards_use_only_metrics() -> None:
    assert allowed_numbers({"metrics": {"조회 수": 5}}) == {"건": {Decimal(5)}}


def test_sample_insight_numbers_pass_against_sample_metrics() -> None:
    # 고정 예시 입력의 판정 근거(95% 구간, 30명 이상)를 인용한 문장은 통과한다.
    agent_input = sample_input()
    reply = {
        "conclusion": "가상 구매 전환율 15%의 95% 구간은 9.3~23.3%입니다.",
        "summary": "고유 조회자 100명 중 15명이 가상 구매했습니다.",
        "evidence": [{"metric": "가상 구매 전환율(%)", "value": 15.0}],
        "target": "고유 조회자 30명 이상인 고객군 중 뚜렷한 후보가 없습니다.",
        "improve": "가격을 먼저 점검할 근거가 없습니다.",
        "limit": "연령대 40대는 표본이 적습니다.",
        "risk": "고객군별 반응 차이는 아직 확인되지 않았습니다.",
        "next": ["1. 2026-11-02 주 이후 반응을 다시 봅니다."],
        "charts": dict(CHARTS),
    }

    result = validate_insight(json.dumps(reply, ensure_ascii=False), agent_input)

    assert result.passed, result.reasons
    assert list(result.checks) == [
        "schema",
        "numbers",
        "bannedPhrases",
        "smallSample",
        "judgement",
    ]


def test_metric_without_key_cannot_be_cited() -> None:
    # 조회자 0명 고객군의 전환율은 키가 없다(명세 5절). 인용하면 집계에 없는 지표로 실패한다.
    agent_input = {"metrics": {"성별 남 고유 조회자 수": 0}}
    reply = {
        "conclusion": "결론",
        "summary": "요약",
        "evidence": [{"metric": "성별 남 가상 구매 전환율(%)", "value": 0}],
        "target": "타깃",
        "improve": "개선",
        "limit": "한계",
        "risk": "위험",
        "next": ["다음"],
        "charts": dict(CHARTS),
    }

    result = validate_insight(json.dumps(reply, ensure_ascii=False), agent_input)

    assert result.checks["numbers"] == "fail"
    assert "집계에 없는 근거 지표" in result.reasons[0]


def test_won_and_times_units_are_checked_against_their_metrics() -> None:
    agent_input = {
        "metrics": {
            "테스트 상품 100g당 가격(원)": 1863,
            "기존 상품 대비 상대 반응(배)": 1.51,
            "고유 조회자 수": 100,
        }
    }
    base = {
        "conclusion": "결론",
        "summary": "요약",
        "evidence": [{"metric": "테스트 상품 100g당 가격(원)", "value": 1863}],
        "target": "타깃",
        "improve": "개선",
        "limit": "한계",
        "risk": "위험",
        "next": ["다음"],
        "charts": dict(CHARTS),
    }

    def numbers_check(summary: str) -> str:
        reply = {**base, "summary": summary}
        result = validate_insight(json.dumps(reply, ensure_ascii=False), agent_input)
        return result.checks["numbers"]

    assert numbers_check("100g당 가격은 1,863원입니다.") == "pass"
    assert numbers_check("반응은 1.51배입니다.") == "pass"
    # 단위가 다르면 값이 입력에 있어도 실패한다(원 ↔ 명, 배 ↔ 원).
    assert numbers_check("고유 조회자는 1,863명입니다.") == "fail"
    assert numbers_check("가격은 1.51원입니다.") == "fail"
    assert numbers_check("반응은 1,863배입니다.") == "fail"
    assert numbers_check("가격은 1,900원입니다.") == "fail"


def test_input_without_cards_and_lists_does_not_break_checks() -> None:
    # judgements에 카드가 일부만 있거나 목록 필드가 없어도 검사가 오류 없이 돈다(명세 6절).
    only_sample = {
        **sample_input(),
        "judgements": sample_input()["judgements"][:1],
    }
    reply = {
        "conclusion": "판정 가능한 표본입니다.",
        "summary": "고유 조회자 100명입니다.",
        "evidence": [{"metric": "고유 조회자 수", "value": 100}],
        "target": "핵심 타깃을 정하기 어렵습니다.",
        "improve": "가격 판정이 없어 말하기 어렵습니다.",
        "limit": "표본 한계가 있습니다.",
        "risk": "아직 확인되지 않았습니다.",
        "next": ["표본을 더 모읍니다."],
        "charts": dict(CHARTS),
    }

    for agent_input in (only_sample, {"metrics": {"고유 조회자 수": 100}}):
        result = validate_insight(json.dumps(reply, ensure_ascii=False), agent_input)
        assert result.passed, result.reasons


@pytest.mark.parametrize(
    "patch",
    [{"summary": "   "}, {"next": ["확인합니다.", ""]}, {"evidence": []}],
    ids=["blank-text", "blank-next-item", "empty-evidence"],
)
def test_blank_items_fail_schema_without_running_numbers(patch) -> None:
    reply = {
        "conclusion": "결론",
        "summary": "요약",
        "evidence": [{"metric": "고유 조회자 수", "value": 100}],
        "target": "타깃",
        "improve": "개선",
        "limit": "한계",
        "risk": "위험",
        "next": ["다음"],
        "charts": dict(CHARTS),
        **patch,
    }

    result = validate_insight(json.dumps(reply, ensure_ascii=False), {"metrics": {}})

    assert result.checks == {"schema": "fail"}
    assert not result.passed


def test_schema_reasons_do_not_contain_reply_text() -> None:
    result = validate_insight(
        '{"summary": "응답원문표식", "evidence": "응답원문표식"}', {}
    )

    assert result.reasons
    assert all("응답원문표식" not in reason for reason in result.reasons)


def test_every_sample_metric_gets_a_unit() -> None:
    # 명세 4절 이름 규칙의 모든 지표가 단위를 받는다. 단위 없음(None)은 규칙에 없는 이름만이다.
    assert [n for n in sample_input()["metrics"] if metric_unit(n) is None] == []


def test_every_spec_metric_name_gets_a_unit() -> None:
    names = [
        "조회 수",
        "가상 구매 수",
        "고유 조회자 수",
        "고유 가상 구매자 수",
        "가상 구매 전환율(%)",
        "가상 구매 전환율 95% 구간 하한(%)",
        "가상 구매 전환율 95% 구간 상한(%)",
        "고유 노출자 수",
        "노출 대비 조회율(%)",
        "테스트 상품 100ml당 가격(원)",
        "카테고리 100ml당 가격 중앙값(원)",
        "카테고리 100ml당 가격 25% 값(원)",
        "카테고리 100ml당 가격 75% 값(원)",
        "카테고리 중앙값 대비 가격 차이(%)",
        "같은 카테고리 기존 상품 평균 가상 구매 전환율(%)",
        "기존 상품 대비 상대 반응(배)",
        "연령대 20대 전체 대비 배수(배)",
        "핵심 타깃 1·2위 전환율 차이(%p)",
    ]
    assert [n for n in names if metric_unit(n) is None] == []


PRICE_DIFF = "카테고리 중앙값 대비 가격 차이(%)"


def numbers_reasons(summary: str, metrics: dict) -> list[str]:
    """summary 한 문장만 바꿔 numbers 사유 목록을 돌려준다. evidence는 첫 지표를 그대로 인용한다."""
    name, value = next(iter(metrics.items()))
    reply = {
        "conclusion": "결론",
        "summary": summary,
        "evidence": [{"metric": name, "value": value}],
        "target": "타깃",
        "improve": "개선",
        "limit": "한계",
        "risk": "위험",
        "next": ["다음"],
        "charts": dict(CHARTS),
    }
    result = validate_insight(
        json.dumps(reply, ensure_ascii=False), {"metrics": metrics}
    )
    return [r for r in result.reasons if r.startswith("numbers:")]


DIFF_MINUS_5 = {PRICE_DIFF: -5}


@pytest.mark.parametrize(
    "summary",
    [
        "카테고리 중앙값보다 5% 낮습니다.",
        "카테고리 중앙값보다 5% 저렴합니다.",
        "중앙값보다 낮은 5% 차이입니다.",
        "5% 싸게 책정되어 있습니다.",
    ],
)
def test_negative_metric_is_cited_by_size_and_low_direction(summary) -> None:
    assert numbers_reasons(summary, DIFF_MINUS_5) == []


@pytest.mark.parametrize("sign", ["-", "−", "－", "+", "＋", " -", "- "])
def test_sign_before_number_fails(sign) -> None:
    reasons = numbers_reasons(f"차이는{sign}5%입니다.", DIFF_MINUS_5)
    assert any("부호를 붙인 수치" in r for r in reasons), reasons


def test_sign_reason_text() -> None:
    reasons = numbers_reasons("차이는 -5% 낮습니다.", DIFF_MINUS_5)
    assert reasons == ["numbers: summary에 부호를 붙인 수치 '-5%'"]


@pytest.mark.parametrize(
    "summary",
    [
        "카테고리 중앙값보다 5% 높습니다.",
        "카테고리 중앙값보다 5% 비쌉니다.",
        "카테고리 중앙값보다 5% 비싸게 책정되어 있습니다.",
    ],
)
def test_wrong_direction_fails(summary) -> None:
    assert numbers_reasons(summary, DIFF_MINUS_5) == [
        f"numbers: summary의 '5%'는 '{PRICE_DIFF}'(-5)라 '낮다' 쪽으로 써야 함"
    ]


def test_no_direction_word_fails() -> None:
    assert numbers_reasons("가격 차이는 5%입니다.", DIFF_MINUS_5) == [
        "numbers: summary의 '5%'는 방향 없이 쓴 차이 수치"
    ]


def test_expensive_word_is_not_read_as_low() -> None:
    # '비싸'의 '싸'가 낮음으로 잡히지 않는다. 양수 지표에서 '비쌉니다'·'비싸다'는 높음이다.
    assert numbers_reasons("11.8% 비싸게 책정됐습니다.", {PRICE_DIFF: 11.8}) == []


def test_positive_metric_direction() -> None:
    metrics = {PRICE_DIFF: 11.8}
    assert numbers_reasons("카테고리 중앙값보다 11.8% 높습니다.", metrics) == []
    assert len(numbers_reasons("카테고리 중앙값보다 11.8% 낮습니다.", metrics)) == 1


def test_zero_difference_has_no_direction() -> None:
    assert numbers_reasons("가격 차이는 0%입니다.", {PRICE_DIFF: 0}) == []


def test_range_hyphen_is_not_a_sign() -> None:
    metrics = {"고유 조회자 수": 5, "조회 수": 10, "가상 구매 전환율(%)": 10}
    for text in ("5-10%", "5 – 10%", "5%-10%", "5명-10건", "1,863원-1,900원"):
        reasons = numbers_reasons(f"범위 {text}입니다.", metrics)
        assert not any("부호" in r for r in reasons), (text, reasons)


def test_direction_is_skipped_when_same_value_is_in_another_metric() -> None:
    # 같은 단위의 다른 허용 값에도 5가 있으면 어느 지표인지 모르므로 방향을 보지 않는다(한계).
    metrics = {PRICE_DIFF: -5, "가상 구매 전환율(%)": 5}
    assert numbers_reasons("전환율은 5%입니다.", metrics) == []
    assert numbers_reasons("5% 높습니다.", metrics) == []


def test_direction_is_skipped_for_other_unit_values() -> None:
    # 단위가 다르면 다른 값이다. 5명은 방향 지표(%)와 상관없다.
    assert numbers_reasons("5명입니다.", {PRICE_DIFF: -5, "고유 조회자 수": 5}) == []


def test_direction_is_skipped_when_two_difference_metrics_disagree() -> None:
    metrics = {PRICE_DIFF: -5, "기준 가격 차이(%)": 5}
    assert numbers_reasons("5% 높습니다.", metrics) == []
    assert numbers_reasons("5% 낮습니다.", metrics) == []


def test_first_direction_word_in_range_decides() -> None:
    assert numbers_reasons("5% 낮지만 높습니다.", DIFF_MINUS_5) == []
    assert len(numbers_reasons("5% 높지만 낮습니다.", DIFF_MINUS_5)) == 1


def test_direction_word_of_other_clause_is_not_used() -> None:
    # 쉼표 뒤의 말은 다른 구다. 이 구에는 방향 말이 없어 실패한다.
    assert len(numbers_reasons("차이는 5%입니다, 높습니다.", DIFF_MINUS_5)) == 1


def test_direction_words_stop_at_next_number() -> None:
    metrics = {PRICE_DIFF: -5, "고유 조회자 수": 100}
    assert numbers_reasons("5%이고 100명이 높습니다.", metrics) != []


def test_negative_evidence_value_keeps_sign() -> None:

    def reply(value: int) -> str:
        return json.dumps(
            {
                "conclusion": "결론",
                "summary": "요약",
                "evidence": [{"metric": PRICE_DIFF, "value": value}],
                "target": "타깃",
                "improve": "개선",
                "limit": "한계",
                "risk": "위험",
                "next": ["다음"],
                "charts": dict(CHARTS),
            }
        )

    inp = {"metrics": DIFF_MINUS_5}
    assert validate_insight(reply(-5), inp).checks["numbers"] == "pass"
    assert validate_insight(reply(5), inp).checks["numbers"] == "fail"


def target_numbers(text: str, agent_input: dict) -> list[str]:
    """target 한 문장만 바꿔 numbers 사유를 돌려준다. 다른 항목에는 수치가 없다."""
    reply = {
        "conclusion": "결론",
        "summary": "요약",
        "evidence": [{"metric": "고유 조회자 수", "value": 300}],
        "target": text,
        "improve": "개선",
        "limit": "한계",
        "risk": "위험",
        "next": ["다음"],
        "charts": dict(CHARTS),
    }
    result = validate_insight(json.dumps(reply, ensure_ascii=False), agent_input)
    return [r for r in result.reasons if r.startswith("numbers:")]


# ROC-239: 핵심 타깃 1·2위 전환율 차이(%p)와 basis의 기준 1%p는 %p로만 인용한다. %와 %p는 서로 다른 단위다.
@pytest.mark.parametrize(
    ("make_input", "text"),
    [
        (key_target_close_input, "1·2위 전환율 차이는 0.3%p로 기준 1%p 미만입니다."),
        (key_target_close_input, "20대 여성은 전체의 1.89배입니다."),
        (key_target_distinct_input, "1·2위 전환율 차이는 2%p입니다."),
        (key_target_distinct_input, "차이가 기준 1%p 이상입니다."),
        (key_target_distinct_input, "20대 여성은 20대 전체보다 2%p 높습니다."),
        (key_target_distinct_input, "1·2위 전환율 차이는 2%P입니다."),
        (key_target_distinct_input, "1·2위 전환율 차이는 2%포인트입니다."),
        (key_target_distinct_input, "1·2위 전환율 차이는 2 퍼센트포인트입니다."),
    ],
)
def test_percent_point_citation_passes(make_input, text) -> None:
    assert target_numbers(text, make_input()) == []


@pytest.mark.parametrize(
    ("make_input", "text", "cited"),
    [
        (key_target_close_input, "1·2위 전환율 차이는 0.5%p입니다.", "0.5%p"),
        (key_target_close_input, "1·2위 전환율 차이는 0.3%입니다.", "0.3%"),
        (key_target_close_input, "차이가 기준 1% 미만입니다.", "1%"),
        (key_target_distinct_input, "20대 여성 전환율은 2%입니다.", "2%"),
        (key_target_distinct_input, "20대 여성과 20대 남성은 4%p 차이입니다.", "4%p"),
        (key_target_distinct_input, "20대 여성 전환율은 36%p입니다.", "36%p"),
        (key_target_close_input, "1·2위 전환율 차이는 0.5%포인트입니다.", "0.5%포인트"),
    ],
)
def test_wrong_percent_point_citation_fails(make_input, text, cited) -> None:
    assert target_numbers(text, make_input()) == [
        f"numbers: target에 집계에 없는 수치 '{cited}'"
    ]
