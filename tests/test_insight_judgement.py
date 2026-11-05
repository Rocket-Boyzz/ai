"""ROC-206: judgement 검사의 항목별 규칙(문장 나누기)과 오탐 방지 회귀. TC 수준 동작은 ai-insight.feature TC-AI-021~027에 있다.

회귀 데이터는 2026-11-05 실제 gpt-5-mini 출력이다(fixtures/insight/real-insights-2026-11-05.json). 그때 검사 5종을 통과했으므로
새 규칙도 통과시켜야 한다. 2·3번째 건은 일부 항목만 기록돼 있어 그 항목을 가리키는 사유만 본다.
"""

import json
from pathlib import Path

import pytest

from app.tools.validate_insight import split_sentences, validate_insight
from tests.insight_inputs import sample_input

REAL_INSIGHTS = json.loads(
    (
        Path(__file__).parent / "fixtures" / "insight" / "real-insights-2026-11-05.json"
    ).read_text(encoding="utf-8")
)["cases"]


def five_card_input() -> dict:
    """sample-input에 category(lower)·price(check_price) 카드와 카테고리·가격 지표를 더한 입력. 숫자는 가짜다.

    카드 문구·지표 이름은 backend develop(ROC-199)의 JudgementLabels·InsightMetricNames와 같다.
    """
    data = sample_input()
    data["metrics"] |= {
        "같은 카테고리 기존 상품 평균 가상 구매 전환율(%)": 25,
        "기존 상품 대비 상대 반응(배)": 0.6,
        "테스트 상품 100g당 가격(원)": 2500,
        "카테고리 100g당 가격 중앙값(원)": 2000,
        "카테고리 100g당 가격 25% 값(원)": 1700,
        "카테고리 100g당 가격 75% 값(원)": 2400,
        "카테고리 중앙값 대비 가격 차이(%)": 25,
    }
    data["judgements"] += [
        {
            "key": "category",
            "label": "카테고리 대비 반응",
            "judgement": {"code": "lower", "tone": "caution", "label": "낮음"},
            "basis": "이 상품 전환율 15%의 95% 구간(9.3~23.3%) 상한이 같은 카테고리 기존 상품 평균(25%)보다 낮습니다.",
        },
        {
            "key": "price",
            "label": "가격 검토 방향",
            "judgement": {
                "code": "check_price",
                "tone": "caution",
                "label": "가격 먼저 점검",
            },
            "basis": "카테고리 대비 반응이 낮고, 카테고리 중앙값 대비 가격 차이 25%가 점검 기준 15% 이상이라 가격을 먼저 점검해 볼 수 있습니다.",
        },
    ]
    return data


@pytest.mark.parametrize(
    ("text", "count"),
    [
        ("전환율은 15%(95% 구간 9.3%~23.3%)입니다. 20대 전환율은 20%입니다.", 2),
        ("한 문장입니다.", 1),
        ("마침표 없이 끝남", 1),
        ("1. 목록 번호는 나누지 않습니다.", 1),
        ("첫째입니다! 둘째인가요? 셋째입니다.", 3),
    ],
)
def test_split_sentences(text, count) -> None:
    assert len(split_sentences(text)) == count


def judgement_reasons(field: str, text: str) -> list[str]:
    reply = REAL_INSIGHTS[0]["insight"] | {field: text}
    result = validate_insight(json.dumps(reply, ensure_ascii=False), sample_input())
    return [r for r in result.reasons if r.startswith(f"judgement: {field}")]


def test_negated_preliminary_is_not_a_preliminary_claim() -> None:
    # sample-input은 judgeable이다. '예비 결과가 아닌'은 예비 결과라고 쓴 것이 아니다.
    assert (
        judgement_reasons("conclusion", "예비 결과가 아닌 판정 가능한 표본입니다.")
        == []
    )
    assert judgement_reasons("conclusion", "예비 결과로는 반응이 좋은 편입니다.")


def test_real_full_insight_passes_all_checks() -> None:
    case = REAL_INSIGHTS[0]
    result = validate_insight(
        json.dumps(case["insight"], ensure_ascii=False), sample_input()
    )
    assert result.passed, result.reasons


@pytest.mark.parametrize("case", REAL_INSIGHTS[1:], ids=["five-card-1", "five-card-2"])
def test_real_partial_insights_pass_their_items(case) -> None:
    # 기록되지 않은 항목은 1번째 건으로 채우고, 기록된 항목을 가리키는 사유만 본다.
    partial = case["partial_insight"]
    reply = REAL_INSIGHTS[0]["insight"] | partial
    result = validate_insight(json.dumps(reply, ensure_ascii=False), five_card_input())
    assert [
        reason
        for reason in result.reasons
        if reason.split(": ", 1)[1].startswith(tuple(partial))
    ] == []
