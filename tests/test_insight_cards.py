"""ROC-207: category·price 카드가 있는 입력(카드 5장)의 프롬프트·numbers·judgement 규칙.

카드가 있을 때의 항목별 검사는 TC-AI-030(판정 보류·점검 신호 없음)·TC-AI-031(가격을 정하는 문장)이, 지표 이름 속 %·가격 차이 부호는
TC-AI-006이 ai-insight.feature에서 확인한다. 여기에는 프롬프트 표, 시나리오에 없는 문장('전환' 비교·음수 가격 차이 등), 실제 출력만 둔다.
"""

import json
from pathlib import Path

import pytest

from app.tools.validate_insight import validate_insight
from tests.insight_inputs import CHARTS, five_card_input

PROMPT = (
    Path(__file__).parent.parent / "app" / "prompts" / "insight_system.md"
).read_text(encoding="utf-8")
BASE_REPLY = json.loads(
    (
        Path(__file__).parent / "fixtures" / "insight" / "real-insights-2026-11-05.json"
    ).read_text(encoding="utf-8")
)["cases"][0]["insight"] | {
    "charts": dict(CHARTS)
}  # 과거 실제 출력 기록에 charts를 붙여 쓴다

# backend develop JudgementLabels.java의 category·price 코드
BACKEND_CODES = {
    "category": ("higher", "lower", "similar", "insufficient"),
    "price": ("check_price", "no_signal", "insufficient"),
}


def with_codes(**codes: str) -> dict:
    data = five_card_input()
    for card in data["judgements"]:
        if card["key"] in codes:
            card["judgement"]["code"] = codes[card["key"]]
    return data


# price basis 문구. no_signal(반응은 낮고 가격 차이가 기준 미만) 문구는 backend check_price 문구(TC-AI-006)와 같은 틀로 만든 가정이다.
NO_SIGNAL_LOW_BASIS = "카테고리 대비 반응은 낮지만 카테고리 중앙값 대비 가격 차이 {}%가 점검 기준 15% 미만입니다."
NO_SIGNAL_BASIS = "카테고리 대비 반응이 낮지 않아 가격 점검 신호가 없습니다."
DIFF_METRIC = "카테고리 중앙값 대비 가격 차이(%)"


def price_input(code: str, diff: float, basis: str) -> dict:
    """five_card_input의 price 카드와 가격 차이를 바꾼다. fixture의 25는 기존 평균·이름 속 25%와 겹쳐 방향 검사를 가린다."""
    data = with_codes(price=code)
    data["metrics"][DIFF_METRIC] = diff
    for card in data["judgements"]:
        if card["key"] == "price":
            card["basis"] = basis
    return data


def reasons(field: str, text: str, inp: dict, check: str | None = None) -> list[str]:
    """1번째 실제 출력의 field만 바꿔 검사하고 그 항목을 가리키는 사유를 돌려준다. check를 주면 그 검사 사유만."""
    reply = BASE_REPLY | {field: [text] if field == "next" else text}
    result = validate_insight(json.dumps(reply, ensure_ascii=False), inp)
    return [
        r
        for r in result.reasons
        if r.split(": ", 1)[1].startswith(field) and (not check or r.startswith(check))
    ]


@pytest.mark.parametrize(("key", "codes"), BACKEND_CODES.items())
def test_prompt_table_has_every_backend_code(key, codes) -> None:
    [row] = [line for line in PROMPT.splitlines() if line.startswith(f"| `{key}`")]
    assert [code for code in codes if f"`{code}`" not in row] == []


def test_hundred_from_100g_is_not_an_allowed_percent() -> None:
    # 이름 속 100g의 100은 % 허용 값에 넣지 않는다. 이름 속 75%·83%는 TC-AI-006이 본다.
    text = "테스트 상품 가격은 카테고리 중앙값의 100% 수준입니다."
    assert reasons("improve", text, five_card_input(), "numbers")


NO_SIGNAL_MINUS_7 = ("no_signal", -7.3, NO_SIGNAL_LOW_BASIS.format(-7.3))


def test_negative_price_difference_direction_follows_sign() -> None:
    # TC-AI-006은 양수(18.2)만 본다. 음수면 '낮다'가 맞는 방향이고, price basis에 같은 값이 있어도 방향 검사를 건너뛰지 않는다.
    inp = price_input(*NO_SIGNAL_MINUS_7)
    assert reasons("improve", "카테고리 중앙값보다 7.3% 높습니다.", inp, "numbers")
    assert reasons("improve", "카테고리 중앙값보다 7.3% 낮습니다.", inp) == []


def test_no_signal_allows_low_need_sentence_with_price_position() -> None:
    # 가격 위치 수치(낮은 편)와 '필요성'이 한 문장에 있어도 조정 권유로 보지 않는다. 수치 없는 문장은 TC-AI-030이 본다.
    text = (
        "가격 위치는 카테고리 중앙값보다 7.3% 낮은 편이라 가격 조정 필요성은 낮습니다."
    )
    assert reasons("improve", text, price_input(*NO_SIGNAL_MINUS_7)) == []


def test_no_signal_still_fails_price_change_by_percent() -> None:
    assert reasons(
        "improve", "가격을 10% 낮추세요.", price_input(*NO_SIGNAL_MINUS_7), "judgement"
    )


def test_check_price_does_not_allow_setting_price_to_median() -> None:
    # 가격 확정 금지: '중앙값인 2,000원으로 인하하는'처럼 수치 앞에 말이 끼어도 가격을 정한 것이다. 다른 모양은 TC-AI-031이 본다.
    text = "100g당 가격을 카테고리 중앙값인 2,000원으로 인하하는 것이 맞습니다."
    assert reasons("improve", text, five_card_input(), "judgement")


def test_category_insufficient_flags_conversion_comparison() -> None:
    # TC-AI-030은 '반응' 문장만 쓴다. 비교 말 '전환'(REACTION_WORDS)은 여기서만 본다.
    text = "같은 카테고리 기존 상품보다 전환이 낮은 것이 위험 요인입니다."
    assert reasons("risk", text, with_codes(category="insufficient"), "judgement")
    assert reasons("risk", text, with_codes(category="lower"), "judgement") == []


def test_check_price_allows_price_experiment() -> None:
    text = "가격 실험을 진행해 여러 가격대별 전환율을 비교해 보세요."
    assert reasons("improve", text, five_card_input()) == []


def category_higher_no_signal() -> dict:
    """실제 출력 B의 입력: category higher(기존 평균 8%, 상대 반응 1.9배), price no_signal."""
    data = with_codes(category="higher", price="no_signal")
    data["metrics"] |= {
        "같은 카테고리 기존 상품 평균 가상 구매 전환율(%)": 8,
        "기존 상품 대비 상대 반응(배)": 1.9,
    }
    for card in data["judgements"]:
        if card["key"] == "category":
            card["basis"] = (
                "이 상품 전환율 15%의 95% 구간(9.3~23.3%) 하한이 같은 카테고리 기존 상품 평균(8%)보다 높습니다."
            )
        if card["key"] == "price":
            card["basis"] = NO_SIGNAL_BASIS
    return data


# 2026-11-05 바뀐 프롬프트(9078d7f)로 받은 실제 gpt-5-mini 출력의 improve·next. (입력, 항목, 문장)
REAL_ROC207 = [
    (
        "A1",
        "improve",
        "가격을 먼저 점검해 볼 수 있습니다: 테스트 상품 100g당 가격은 2,500원이고 카테고리 중앙값은 2,000원이며 카테고리 상품 절반가량이 1,700~2,400원 사이입니다; 카테고리 중앙값보다 25% 높습니다.",
    ),
    (
        "A1",
        "next",
        "카테고리 내 가격 포지션을 확인하기 위해 가상 쇼핑몰에서 가격대를 달리해 가상 구매 반응을 비교해 보세요.",
    ),
    (
        "A2",
        "improve",
        "가격을 먼저 점검해 보십시오. 테스트 상품은 100g당 2,500원으로 카테고리 중앙값(2,000원)보다 25% 높고 카테고리 상품 절반가량은 1,700~2,400원 사이입니다.",
    ),
    (
        "A2",
        "next",
        "가격 실험을 진행해 여러 가격대별 전환율을 비교해 보세요(가상 쇼핑몰 내 A/B 테스트).",
    ),
    (
        "B",
        "improve",
        "가격 점검 신호는 없습니다. 상품은 100g당 2,500원이며 카테고리 중앙값보다 25% 높고, 카테고리 상품 절반가량이 1,700~2,400원 사이입니다.",
    ),
    (
        "B",
        "next",
        "카테고리 평균(8%)과 이번 기간 전체 전환율(15%)을 주기적으로 비교해 높은 반응이 지속되는지 확인하세요.",
    ),
]


@pytest.mark.parametrize(("case", "field", "text"), REAL_ROC207)
def test_real_outputs_with_new_prompt_pass(case, field, text) -> None:
    inp = category_higher_no_signal() if case == "B" else five_card_input()
    assert reasons(field, text, inp) == []
