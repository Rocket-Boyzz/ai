"""ROC-236: 인사이트 입력의 같은 카테고리 다른 테스트 상품 평균 두 지표(공통 ADR-060 결정 3·4).

TC 시나리오 없음: ROC-236 — 다른 테스트 상품 평균이 있으면 인용·근거 지표가 검사를 통과하고, 평균의 표본이 적다고 밝혀도
표본 판정과 어긋난 것으로 보지 않으며, 평균이 없으면 다른 테스트 상품과 비교한 문장이 실패한다.
"""

import json

import pytest

from app.tools.validate_insight import validate_insight
from tests.insight_inputs import (
    CHARTS,
    key_target_distinct_input,
    peer_average_input,
    peer_average_small_input,
)

PEER_RATE = "같은 카테고리 다른 테스트 상품 평균 가상 구매 전환율(%)"
PEER_VIEWERS = "같은 카테고리 다른 테스트 상품 평균 고유 조회자 수"

# key-target-distinct 입력에서 검사 5종을 통과하는 리포트. 다른 테스트 상품 평균 문장은 항목별 테스트에서 바꿔 넣는다.
BASE_REPLY = {
    "conclusion": "표본은 판정 가능하며, 가상 쇼핑몰에서 관찰한 전환율은 같은 카테고리 기존 상품과 비슷하다는 판정입니다.",
    "summary": "조회 380건, 가상 구매 60건이 관찰됐고 가상 구매 전환율은 17.7%입니다.",
    "evidence": [{"metric": "가상 구매 전환율(%)", "value": 17.7}],
    "target": "핵심 타깃 후보는 20대 여성을 중심으로 볼 수 있으며, 20대 전체와 20대 남성도 후보입니다. 기간 추이는 변화 판정 없음이므로 후보 반응이 앞으로도 이어질지는 아직 확인되지 않았습니다.",
    "improve": "가격 점검 신호가 없습니다. 테스트 상품 100g당 가격은 2,100원으로 카테고리 중앙값 2,000원보다 5% 높습니다.",
    "limit": "가상 구매는 실제 구매보다 전환율이 높게 나올 수 있습니다.",
    "risk": "기간 추이는 변화 판정 없음으로, 반응이 이어지는지는 아직 확인되지 않았습니다.",
    "next": ["가상 쇼핑몰에서 20대 여성 후보의 반응이 이어지는지 더 확인합니다."],
    "charts": dict(CHARTS),
}


# 24명 입력의 다른 테스트 상품 평균 두 지표. 인용하면 evidence에도 넣어야 한다.
PEER_EVIDENCE = [
    {"metric": PEER_RATE, "value": 25},
    {"metric": PEER_VIEWERS, "value": 24},
]


def check(inp: dict, **fields):
    reply = BASE_REPLY | fields
    return validate_insight(json.dumps(reply, ensure_ascii=False), inp)


def test_base_reply_passes_without_peer_average() -> None:
    result = check(key_target_distinct_input())
    assert result.passed, result.reasons


@pytest.mark.parametrize(
    ("make_input", "rate", "viewers"),
    [(peer_average_input, 21.4, 640), (peer_average_small_input, 25, 24)],
)
def test_peer_average_cited_in_evidence_and_text_passes(
    make_input, rate, viewers
) -> None:
    # 완료 기준: 두 키가 있는 입력으로 만든 리포트가 검사를 통과하고, 인용한 값이 근거 지표에 나온다.
    result = check(
        make_input(),
        summary=f"가상 구매 전환율은 17.7%이고, 같은 카테고리 다른 테스트 상품 평균은 {rate}%(고유 조회자 {viewers}명)로 참고로만 봅니다.",
        evidence=[
            {"metric": "가상 구매 전환율(%)", "value": 17.7},
            {"metric": PEER_RATE, "value": rate},
            {"metric": PEER_VIEWERS, "value": viewers},
        ],
    )
    assert result.passed, result.reasons
    assert result.insight.evidence[1].metric == PEER_RATE


def test_peer_average_value_must_match() -> None:
    result = check(peer_average_input(), evidence=[{"metric": PEER_RATE, "value": 21}])
    assert result.checks["numbers"] == "fail"


def test_peer_average_cannot_be_cited_without_keys() -> None:
    result = check(
        key_target_distinct_input(),
        summary="같은 카테고리 다른 테스트 상품 평균은 21.4%입니다.",
    )
    assert result.checks["numbers"] == "fail"


@pytest.mark.parametrize(
    "limit",
    [
        "다른 테스트 상품 평균은 고유 조회자 24명으로 표본이 적어 참고로만 봅니다.",
        "가상 구매라 전환율이 높게 나올 수 있고, 다른 테스트 상품 평균은 표본이 적다는 점도 함께 봐야 합니다.",
    ],
)
def test_peer_small_sample_note_is_not_whole_sample_shortage(limit) -> None:
    # 전체 표본은 판정 가능이다. 다른 테스트 상품 평균의 표본이 적다고 밝힌 문장(ADR-060 결정 4)은 표본 판정과 어긋나지 않는다.
    result = check(peer_average_small_input(), limit=limit, evidence=PEER_EVIDENCE)
    assert result.passed, result.reasons


# 리뷰 지적(ROC-236): 다른 테스트 상품을 말해도 이 상품·전체 표본이 적다고 쓴 문장은 표본 판정과 어긋난다. 키가 없으면 넘기지 않는다.
@pytest.mark.parametrize(
    "make_input", [peer_average_small_input, key_target_distinct_input]
)
@pytest.mark.parametrize(
    "limit",
    [
        "다른 테스트 상품과 달리 이 상품은 표본이 부족합니다.",
        "다른 기업 상품과 비교하기에는 이 상품 표본이 적습니다.",
    ],
)
def test_own_sample_shortage_beside_peer_words_fails(make_input, limit) -> None:
    result = check(make_input(), limit=limit)
    assert any("표본 판정(판정 가능)과 어긋남" in r for r in result.reasons), (
        result.reasons
    )


def test_peer_sample_note_fails_without_peer_average() -> None:
    result = check(
        key_target_distinct_input(),
        limit="다른 테스트 상품 평균은 표본이 적어 참고로만 봅니다.",
    )
    assert result.checks["judgement"] == "fail"


def test_whole_sample_shortage_still_fails_when_judgeable() -> None:
    result = check(
        peer_average_small_input(), limit="표본이 적어 해석에 한계가 있습니다."
    )
    assert result.checks["judgement"] == "fail"


@pytest.mark.parametrize(
    ("field", "text"),
    [
        ("summary", "이 상품 전환율은 다른 테스트 상품 평균보다 높습니다."),
        ("conclusion", "다른 기업 상품보다 반응이 낮은 편입니다."),
        ("risk", "같은 카테고리 다른 테스트 상품과 비교하면 전환율이 밑돌고 있습니다."),
        ("next", "다른 테스트 상품보다 높은 반응이 이어지는지 확인합니다."),
    ],
)
def test_peer_comparison_fails_without_peer_average(field, text) -> None:
    # 완료 기준: 두 키가 없으면(다른 기업 2곳 미만) 그 비교를 쓰지 않는다. 숫자 없이 비교한 문장도 실패다.
    value = [text] if field == "next" else text
    result = check(key_target_distinct_input(), **{field: value})
    assert any("다른 테스트 상품 평균 없이" in r for r in result.reasons), (
        result.reasons
    )


@pytest.mark.parametrize(
    "summary",
    [
        "20대 여성은 다른 고객군보다 전환율이 높습니다.",
        "다른 테스트 상품 평균은 아직 비교하지 않았습니다.",
        "가상 구매 전환율은 17.7%입니다.",
    ],
)
def test_other_sentences_pass_without_peer_average(summary) -> None:
    result = check(key_target_distinct_input(), summary=summary)
    assert result.passed, result.reasons


def test_peer_comparison_passes_with_peer_average() -> None:
    result = check(
        peer_average_input(),
        summary="이 상품 전환율 17.7%는 같은 카테고리 다른 테스트 상품 평균 21.4%보다 낮지만 참고로만 봅니다.",
        evidence=[{"metric": PEER_RATE, "value": 21.4}],
    )
    assert result.passed, result.reasons


# 2026-11-09 실제 gpt-6-luna 출력(바뀐 프롬프트 첫 판, 24명 입력): 평균 25%·24명을 summary에 인용했지만 evidence에 넣지 않았다.
REAL_SUMMARY_WITHOUT_EVIDENCE = "기간 동안 조회 380회, 가상 구매 60건이 관찰됐습니다. 같은 카테고리 다른 테스트 상품 평균 가상 구매 전환율은 25%로 참고할 수 있으며, 해당 평균의 고유 조회자 수는 24명으로 표본이 적습니다."


def test_cited_peer_average_must_be_in_evidence() -> None:
    # 완료 기준: 다른 테스트 상품 평균을 인용하면 근거 지표(evidence)에 나온다.
    result = check(peer_average_small_input(), summary=REAL_SUMMARY_WITHOUT_EVIDENCE)
    assert result.checks["numbers"] == "fail"
    assert {r for r in result.reasons if "evidence" in r} == {
        f"numbers: summary에 인용한 '{PEER_VIEWERS}'를 evidence에도 넣어야 함",
        f"numbers: summary에 인용한 '{PEER_RATE}'를 evidence에도 넣어야 함",
    }, result.reasons
    fixed = check(
        peer_average_small_input(),
        summary=REAL_SUMMARY_WITHOUT_EVIDENCE,
        evidence=PEER_EVIDENCE,
    )
    assert fixed.passed, fixed.reasons


def test_peer_mention_without_number_needs_no_evidence() -> None:
    result = check(
        peer_average_small_input(),
        limit="다른 테스트 상품 평균은 표본이 적어 참고로만 봅니다.",
    )
    assert result.passed, result.reasons


# 2026-11-09 바뀐 프롬프트로 받은 실제 gpt-6-luna 출력(대표 입력 peer: 640명, peer_small: 24명). (입력, 항목, 문장)
# 평균을 참고 값으로만 쓰고, 24명이면 그 평균의 표본이 적다고 밝힌 문장이다. 실제 출력처럼 두 지표를 evidence에 넣고 검사한다.
REAL_ROC236 = [
    (
        "peer",
        "summary",
        "조회 380회와 가상 구매 60건이 관찰됐고, 고유 조회자 300명의 가상 구매 전환율은 17.7%입니다. 같은 카테고리 다른 테스트 상품의 평균 전환율은 21.4%, 평균 고유 조회자 수는 640명으로 참고할 수 있는 값입니다.",
    ),
    (
        "peer_small",
        "summary",
        "조회 380회와 가상 구매 60건이 관찰됐습니다. 같은 카테고리 다른 테스트 상품 평균 가상 구매 전환율은 25%이며 평균 고유 조회자 수는 24명으로 표본이 적어 참고로만 봅니다.",
    ),
    (
        "peer_small",
        "limit",
        "고유 조회자 300명으로 표본은 판정 가능하지만, 가상 구매는 실제 결제가 아니므로 실제 구매 전환율보다 높게 관찰될 수 있습니다. 다른 테스트 상품 평균 고유 조회자 수는 24명으로 표본이 적습니다.",
    ),
    (
        "peer_small",
        "limit",
        "고유 조회자 300명으로 전체 표본은 판정 가능하지만, 가상 구매는 돈을 내지 않는 방식이므로 전환율이 실제 구매 전환보다 높게 나올 수 있습니다. 다른 테스트 상품 평균 고유 조회자 수 24명은 고유 조회자 30명 미만으로 표본이 적어 참고에 한계가 있습니다.",
    ),
]


@pytest.mark.parametrize(("case", "field", "text"), REAL_ROC236)
def test_real_roc236_outputs_pass(case, field, text) -> None:
    if case == "peer":
        inp = peer_average_input()
        evidence = [
            {"metric": PEER_RATE, "value": 21.4},
            {"metric": PEER_VIEWERS, "value": 640},
        ]
    else:
        inp, evidence = peer_average_small_input(), PEER_EVIDENCE
    result = check(inp, **{field: text}, evidence=evidence)
    assert result.passed, result.reasons
