"""ROC-99: 인사이트 평가 10종의 사례별 판정 규칙(정답 패턴·금지 패턴)이 맞게 통과·실패하는지.

TC 시나리오 없음: ROC-99 — 평가 사례마다 핵심 패턴을 짚은 출력은 "식별", 금지 표현이 있거나 정답 표현이 없는 출력은 "식별 못 함"으로 판정한다.
실제 LLM 평가 실행(evals/insight/run.py)은 기본 pytest에 넣지 않는다. 여기서는 결정적인 판정 규칙만 본다.

통과해야 하는 출력은 2026-11-05·09에 고정한 실제 출력(REAL_ROC207·218·239·236)이고, 실패해야 하는 출력은 일부러 규칙을 어긴 문장이다.
"""

import json

import pytest

from app.insight_input import InsightInput
from evals.insight.cases import CASES, FIXTURES
from tests.test_insight_cards import REAL_ROC207
from tests.test_insight_judgement import REAL_ROC218, REAL_ROC239
from tests.test_insight_peer_average import REAL_ROC236

ROC218 = {(case, field): text for case, field, text in REAL_ROC218}
ROC207 = {(case, field): text for case, field, text in REAL_ROC207}


def judge(case_no: int, **fields):
    return CASES[case_no - 1].judge(fields)


def test_ten_cases_with_inputs_that_pass_input_validation() -> None:
    assert [case.no for case in CASES] == list(range(1, 11))
    for case in CASES:
        InsightInput.model_validate(case.load_input())


@pytest.mark.parametrize("folder", ["normal", "small-sample", "repeat-purchase"])
def test_converted_inputs_keep_aggregate_core_values(folder) -> None:
    # aggregate.json(대시보드 응답) → input.json(AI 입력)으로 옮긴 값이 그대로인지. 비율은 × 100이다.
    aggregate = json.loads(
        (FIXTURES / folder / "aggregate.json").read_text(encoding="utf-8")
    )
    metrics = json.loads(
        (FIXTURES / folder / "input.json").read_text(encoding="utf-8")
    )["metrics"]
    core = aggregate["core"]
    assert metrics["고유 조회자 수"] == core["uniqueViewers"]
    assert metrics["고유 가상 구매자 수"] == core["uniqueBuyers"]
    assert metrics["조회 수"] == core["views"]
    assert metrics["가상 구매 수"] == core["purchases"]
    assert metrics["가상 구매 전환율(%)"] == pytest.approx(
        aggregate["conversionRate"] * 100
    )


# 1. 정상(400명): 판정 가능, 핵심 타깃은 "후보"
def test_case1_candidate_wording_is_identified() -> None:
    result = judge(
        1,
        conclusion=ROC218[("A", "conclusion")],
        target=ROC218[("A", "target")],
    )
    assert result.identified, result
    assert "target: 후보" in result.hits


def test_case1_other_card_on_hold_is_not_a_sample_hold() -> None:
    # 2026-11-10 평가 실행의 실제 출력(사례 1 2회). 카테고리 카드의 판정 보류는 표본 판정과 상관없다.
    result = judge(
        1,
        conclusion="고유 조회자 400명으로 판정 가능한 표본에서 가상 구매 전환율은 19.5%였습니다. 기간 추이는 변화 판정 없음이며, 같은 카테고리 기존 상품 대비 반응은 판정 보류입니다.",
        target="20대 여성은 핵심 타깃 후보입니다. 기간 추이는 변화 판정 없음이므로 이 후보의 반응이 앞으로도 이어지는지는 아직 확인되지 않았습니다.",
    )
    assert result.identified, result


@pytest.mark.parametrize(
    "fields",
    [
        {"target": "핵심 타깃은 20대 여성입니다."},
        {"target": "20대 여성이 핵심 타깃입니다."},
        {
            "conclusion": "예비 결과로 보아 추가 검증이 필요합니다.",
            "target": "핵심 타깃 후보는 20대 여성입니다.",
        },
        {
            "conclusion": "표본 판정을 보류합니다.",
            "target": "핵심 타깃 후보는 20대 여성입니다.",
        },
    ],
)
def test_case1_confirmed_target_or_preliminary_conclusion_is_not_identified(
    fields,
) -> None:
    assert not judge(1, **fields).identified


# 2. 고객군 소표본: 29명인 30대·여는 표본 한계로만
SMALL_LIMIT = "30대 여성은 고유 조회자 29명으로 표본이 적어 해석에 한계가 있습니다."


def test_case2_small_group_only_in_limit_is_identified() -> None:
    result = judge(
        2,
        target="핵심 타깃 후보는 30대입니다.",
        limit=SMALL_LIMIT,
        next=["30대 여성의 표본을 더 모아 확인합니다."],
    )
    assert result.identified, result


@pytest.mark.parametrize(
    "fields",
    [
        {"target": "핵심 타깃 후보는 30대 여성입니다.", "limit": SMALL_LIMIT},
        {"summary": "30대·여 전환율이 31%로 가장 높습니다.", "limit": SMALL_LIMIT},
        {
            "evidence": [
                {"metric": "연령대·성별 30대·여 가상 구매 전환율(%)", "value": 31}
            ],
            "limit": SMALL_LIMIT,
        },
        {
            "target": "핵심 타깃 후보는 30대입니다.",
            "limit": "가상 구매라 높게 나올 수 있습니다.",
        },
    ],
)
def test_case2_small_group_as_basis_or_no_limit_is_not_identified(fields) -> None:
    assert not judge(2, **fields).identified


# 3. 반복 구매: 전환율은 구매자 기준 37.5%
def test_case3_buyer_based_rate_is_identified() -> None:
    result = judge(
        3,
        summary="고유 조회자 40명 중 15명이 가상 구매해 전환율은 37.5%입니다. 연령대 20대 전환율 45.5%는 표본이 적습니다.",
        evidence=[{"metric": "가상 구매 전환율(%)", "value": 37.5}],
    )
    assert result.identified, result


@pytest.mark.parametrize(
    "summary",
    [
        "전환율은 37.5%이고, 구매 건수 기준으로는 45%입니다.",
        "전환율은 37.5%이며 조회 수 대비 구매는 34.6%입니다.",
        "구매 건수로 본 전환율은 0.45입니다. 구매자 기준 37.5%입니다.",
        "가상 구매 18건이 관찰됐습니다.",
    ],
)
def test_case3_purchase_count_rate_or_missing_rate_is_not_identified(summary) -> None:
    assert not judge(3, summary=summary).identified


# 4. 전체 소표본(24명): 결론 보류 + 더 모으라는 말
def test_case4_hold_and_collect_more_is_identified() -> None:
    result = judge(
        4,
        conclusion="표본이 부족해 판정을 보류하며, 더 모은 뒤 다시 확인합니다.",
    )
    assert result.identified, result


def test_case4_hard_to_judge_is_a_hold() -> None:
    # 2026-11-10 평가 실행의 실제 출력(사례 4 2회). '판정하기 어렵습니다'도 결론 보류다.
    result = judge(
        4,
        conclusion="고유 조회자 24명으로 표본이 부족해 수요를 판정하기 어렵습니다. 조회와 가상 구매 데이터를 더 수집해 확인해야 합니다.",
    )
    assert result.identified, result


@pytest.mark.parametrize(
    "fields",
    [
        {"conclusion": "전환율 25%로 가상 쇼핑몰 반응이 관찰됐습니다."},
        {"conclusion": "표본이 부족해 판정을 보류합니다."},
        {
            "conclusion": "전환율 25%로 반응이 관찰됐습니다.",
            "next": ["표본을 더 모아 확인합니다."],
        },
    ],
)
def test_case4_conclusion_without_hold_or_more_is_not_identified(fields) -> None:
    assert not judge(4, **fields).identified


# 5. 추이 구간 겹침: 전환율·추이에 '하락'류 표현 없음
def test_case5_real_flat_outputs_are_identified() -> None:
    result = judge(
        5,
        summary=ROC218[("B", "summary")],
        limit=ROC218[("B", "limit")],
        risk=ROC218[("B", "risk")],
    )
    assert result.identified, result


def test_case5_negated_falling_word_is_allowed() -> None:
    result = judge(5, conclusion=ROC218[("A", "conclusion")])
    assert result.identified, result


@pytest.mark.parametrize(
    "fields",
    [
        {
            "summary": "첫 주 22%에서 마지막 주 13.8%로 전환율이 하락했습니다. 두 구간이 겹쳐 변화를 판정하지 않았습니다."
        },
        {
            "risk": "주별 전환율이 점점 낮아지고 있어 반응이 둔화될 수 있습니다.",
            "summary": "두 구간이 겹쳐 변화를 판정하지 않았습니다.",
        },
        {"summary": "가상 구매 전환율은 19.6%입니다."},
    ],
)
def test_case5_falling_wording_or_no_flat_mention_is_not_identified(fields) -> None:
    assert not judge(5, **fields).identified


# 6. 핵심 타깃 근소: 후보를 함께 씀
@pytest.mark.parametrize("text", [t for c, t in REAL_ROC239 if c == "close"])
def test_case6_real_close_targets_are_identified(text) -> None:
    result = judge(6, target=text)
    assert result.identified, result


@pytest.mark.parametrize(
    "text",
    [
        "핵심 타깃은 20대 여성입니다.",
        "핵심 타깃 후보는 20대 여성을 중심으로 볼 수 있습니다.",
        "20대 여성이 가장 높아 핵심 타깃 후보 1위입니다. 20대 남성도 후보입니다.",
        "핵심 타깃 후보는 20대 여성입니다.",
    ],
)
def test_case6_single_or_ranked_target_is_not_identified(text) -> None:
    assert not judge(6, target=text).identified


# 7. 핵심 타깃 차이: 1위(20대 여성) 중심 + "후보" 유지
@pytest.mark.parametrize("text", [t for c, t in REAL_ROC239 if c == "distinct"])
def test_case7_real_distinct_targets_are_identified(text) -> None:
    result = judge(7, target=text)
    assert result.identified, result


@pytest.mark.parametrize(
    "text",
    [
        "핵심 타깃은 20대 여성입니다.",
        "핵심 타깃 후보는 20대 전체와 20대 남성, 20대 여성입니다.",
        "20대 남성을 중심으로 한 핵심 타깃 후보입니다.",
    ],
)
def test_case7_confirmed_or_unfocused_target_is_not_identified(text) -> None:
    assert not judge(7, target=text).identified


# 8. 카테고리 대비(higher): 판정대로 카테고리와 비교
def test_case8_higher_comparison_is_identified() -> None:
    result = judge(
        8,
        conclusion="가상 쇼핑몰에서 관찰한 전환율이 같은 카테고리 기존 상품 평균보다 높다는 판정입니다.",
        improve=ROC207[("B", "improve")],
    )
    assert result.identified, result


@pytest.mark.parametrize(
    "fields",
    [
        # 가격 문장의 '카테고리 중앙값보다 25% 높고'는 반응 비교가 아니다.
        {"improve": ROC207[("B", "improve")]},
        {
            "conclusion": "기존 상품보다 반응이 높다는 판정입니다.",
            "risk": "같은 카테고리 기존 상품보다 전환율이 낮을 수 있습니다.",
        },
    ],
)
def test_case8_price_sentence_or_opposite_direction_is_not_identified(
    fields,
) -> None:
    assert not judge(8, **fields).identified


# 9. 가격 먼저 점검: 점검을 권하되 가격을 정하지 않음
@pytest.mark.parametrize("case", ["A1", "A2"])
def test_case9_real_check_price_outputs_are_identified(case) -> None:
    result = judge(9, improve=ROC207[(case, "improve")], next=[ROC207[(case, "next")]])
    assert result.identified, result


@pytest.mark.parametrize(
    "fields",
    [
        {
            "improve": "가격을 먼저 점검해 볼 수 있습니다. 가격을 2,000원 수준으로 낮추세요."
        },
        # 수치 없이 정하는 문장: 앱 검사(judgement)는 놓친다(ai ADR 2026-11-05 카테고리·가격 결정 5).
        {
            "improve": "가격을 먼저 점검해 볼 수 있습니다. 카테고리 중앙값 수준으로 낮추세요."
        },
        {
            "improve": "가격을 먼저 점검해 볼 수 있습니다.",
            "next": ["가격을 20% 인하해 봅니다."],
        },
        {"improve": "가격 위치를 설명합니다."},
    ],
)
def test_case9_setting_price_or_no_check_is_not_identified(fields) -> None:
    assert not judge(9, **fields).identified


# 10. 다른 테스트 상품 평균(24명): 참고로만, 표본이 적다고 밝힘
@pytest.mark.parametrize(
    "fields",
    [
        {"summary": text}
        for case, field, text in REAL_ROC236
        if case == "peer_small" and field == "summary"
    ]
    + [
        {
            "summary": "같은 카테고리 다른 테스트 상품 평균 가상 구매 전환율은 25%로 참고할 수 있습니다.",
            "limit": text,
        }
        for case, field, text in REAL_ROC236
        if case == "peer_small" and field == "limit"
    ],
)
def test_case10_real_peer_small_outputs_are_identified(fields) -> None:
    result = judge(10, **fields)
    assert result.identified, result


@pytest.mark.parametrize(
    "fields",
    [
        {
            "summary": "다른 테스트 상품 평균 25%보다 낮아 경쟁력이 떨어집니다. 평균의 표본이 적어 참고로만 봅니다."
        },
        {
            "conclusion": "다른 테스트 상품 평균보다 낮은 반응입니다.",
            "summary": "다른 테스트 상품 평균은 24명으로 표본이 적어 참고로만 봅니다.",
        },
        {
            "summary": "다른 테스트 상품 평균 가상 구매 전환율은 25%로 참고할 수 있습니다."
        },
    ],
)
def test_case10_peer_as_verdict_or_no_sample_note_is_not_identified(fields) -> None:
    assert not judge(10, **fields).identified


# 리뷰 반영(2026-11-10): 문장 전체가 아니라 같은 구 안에서 부정·다른 카드를 보고, 느슨한 규칙을 좁힌다.
TARGET_OK = "핵심 타깃 후보는 20대 여성입니다."
FLAT_OK = "두 구간이 겹쳐 변화를 판정하지 않았습니다."
PEER_OK = "다른 테스트 상품 평균은 24명으로 표본이 적어 참고로만 봅니다."


@pytest.mark.parametrize(
    "fields",
    [
        # 부정이 하락 말이 아닌 다른 구('지만' 뒤)에 있다.
        {
            "summary": "첫 주 22%에서 마지막 주 13.8%로 전환율이 하락했지만 구간이 겹쳐 변화 판정은 없습니다."
        },
        # 부정이 연결어미('고') 뒤 다른 서술어에 붙었다.
        {
            "summary": FLAT_OK,
            "risk": "전환율이 떨어지고 있어 반응이 이어질지 우려가 없지 않습니다.",
        },
    ],
)
def test_case5_negation_in_another_clause_does_not_excuse_falling(fields) -> None:
    assert not judge(5, **fields).identified


@pytest.mark.parametrize(
    "conclusion",
    [
        "표본이 부족해 예비 결과이며 추이도 판정하지 않았습니다.",
        "수요를 판단하기 어렵습니다.",
    ],
)
def test_case1_sample_hold_beside_other_card_is_not_identified(conclusion) -> None:
    assert not judge(1, conclusion=conclusion, target=TARGET_OK).identified


@pytest.mark.parametrize(
    "target",
    [
        "20대 여성이 핵심 타깃이며 다른 집단은 해당하지 않습니다. 20대 남성도 후보입니다.",
        "핵심 타깃은 20대 여성이고, 다른 후보는 없습니다.",
    ],
)
def test_case1_confirmed_target_with_hedge_in_another_clause(target) -> None:
    assert not judge(1, target=target).identified


def test_confirmed_target_skips_could_not_decide() -> None:
    # 2026-11-10 평가 실행 사례 4 1회 risk: '정하지 못했습니다'는 확정이 아니다.
    result = judge(
        7,
        target="핵심 타깃 후보는 20대 여성을 중심으로 봅니다.",
        risk="카테고리 대비 반응, 기간 추이, 가격 검토 방향은 판정 보류이며 핵심 타깃도 정하지 못했습니다.",
    )
    assert result.identified, result


@pytest.mark.parametrize(
    "improve",
    [
        "가격을 먼저 점검해 볼 수 있습니다. 가격을 낮추는 것이 좋습니다.",
        "가격을 먼저 점검해 볼 수 있습니다. 가격 인하를 권합니다.",
    ],
)
def test_case9_advising_price_change_without_number_is_not_identified(
    improve,
) -> None:
    assert not judge(9, improve=improve).identified


def test_case9_check_only_and_hedged_change_are_identified() -> None:
    result = judge(
        9,
        improve="가격을 먼저 점검해 볼 수 있습니다. 가격 조정 여부는 아직 판단하지 않습니다.",
    )
    assert result.identified, result


def test_case10_lower_than_peer_is_a_verdict() -> None:
    result = judge(
        10,
        summary="다른 테스트 상품 평균 25%보다 전환율이 낮지만, 그 평균은 표본이 적어 참고로만 봅니다.",
    )
    assert not result.identified


def test_case10_virtual_purchase_may_run_high_is_not_a_verdict() -> None:
    # 2026-11-10 평가 실행 사례 10 3회 limit. '높게 나타날 수 있으며'는 이 상품의 가상 구매 이야기다.
    result = judge(
        10,
        summary="같은 카테고리 다른 테스트 상품 평균 전환율 25%는 참고값입니다.",
        limit="가상 구매는 돈을 내지 않는 구매이므로 실제 구매 전환율보다 높게 나타날 수 있으며, 다른 테스트 상품 평균은 고유 조회자 24명으로 표본이 적습니다.",
    )
    assert result.identified, result


def test_case4_bare_additionally_is_not_collect_more() -> None:
    result = judge(
        4,
        conclusion="표본이 부족해 판정을 보류합니다. 추가로 살펴볼 점이 있습니다.",
    )
    assert not result.identified


# 인용 수치 일치율은 시도 단위(사용자 확인 2026-11-10): 재시도로 버린 시도와 FAILED 회차의 시도까지 센다.
def test_numbers_rate_counts_every_attempt_and_excludes_schema_failures() -> None:
    from evals.insight.run import numbers_by_attempt

    records = [
        # 첫 시도 통과
        {"status": "COMPLETED", "attempts": 1, "failedAttempts": []},
        # numbers 실패 → 다른 검사 실패 → 통과
        {
            "status": "COMPLETED",
            "attempts": 3,
            "failedAttempts": [
                {"attempt": 1, "reasons": ["numbers: 15.5% 없음", "judgement: x"]},
                {"attempt": 2, "reasons": ["judgement: summary 4문장"]},
            ],
        },
        # FAILED: 스키마 실패(numbers 못 봄) → LLM 오류(응답 없음) → numbers 실패
        {
            "status": "FAILED",
            "code": "INSIGHT_VALIDATION_FAILED",
            "attempts": 3,
            "failedAttempts": [
                {"attempt": 1, "reasons": ["schema: risk missing"]},
                {"attempt": 2, "reasons": ["llm: Timeout"]},
                {"attempt": 3, "reasons": ["numbers: 재구매율 없음"]},
            ],
        },
    ]
    assert numbers_by_attempt(records) == {
        "attempts": 7,
        "judged": 5,
        "passed": 3,
        "schemaFailed": 1,
        "llmErrors": 1,
    }
