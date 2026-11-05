"""ROC-207: category·price 카드가 있는 입력(카드 5장)의 프롬프트·numbers·judgement 규칙.

TC 시나리오 없음: qa TC-AI-021~027은 카드가 없을 때만 다룬다. 카드가 있을 때는 이 단위 테스트로 본다.
"""

import json
from pathlib import Path

import pytest

from app.tools.validate_insight import validate_insight
from tests.insight_inputs import five_card_input

PROMPT = (
    Path(__file__).parent.parent / "app" / "prompts" / "insight_system.md"
).read_text(encoding="utf-8")
BASE_REPLY = json.loads(
    (
        Path(__file__).parent / "fixtures" / "insight" / "real-insights-2026-11-05.json"
    ).read_text(encoding="utf-8")
)["cases"][0]["insight"]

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


def reasons(field: str, text: str, inp: dict, check: str) -> list[str]:
    """1번째 실제 출력의 field만 바꿔 검사하고 그 항목을 가리키는 check 사유를 돌려준다."""
    reply = BASE_REPLY | {field: [text] if field == "next" else text}
    result = validate_insight(json.dumps(reply, ensure_ascii=False), inp)
    return [r for r in result.reasons if r.startswith(f"{check}: {field}")]


@pytest.mark.parametrize(("key", "codes"), BACKEND_CODES.items())
def test_prompt_table_has_every_backend_code(key, codes) -> None:
    [row] = [line for line in PROMPT.splitlines() if line.startswith(f"| `{key}`")]
    assert [code for code in codes if f"`{code}`" not in row] == []


def test_percent_in_metric_name_is_citable() -> None:
    # '카테고리 100g당 가격 75% 값(원)'의 75%를 문장에 써도 집계에 있는 수치로 본다.
    text = "카테고리 100g당 가격 75% 값은 2,400원입니다."
    assert reasons("improve", text, five_card_input(), "numbers") == []


@pytest.mark.parametrize(
    "text",
    [
        "카테고리 100g당 가격 83% 값은 2,400원입니다.",
        # 이름 속 100g의 100은 % 허용 값에 넣지 않는다.
        "테스트 상품 가격은 카테고리 중앙값의 100% 수준입니다.",
    ],
)
def test_percent_not_in_metric_name_still_fails(text) -> None:
    assert reasons("improve", text, five_card_input(), "numbers")


@pytest.mark.parametrize(
    ("field", "text"),
    [
        ("conclusion", "같은 카테고리 기존 상품보다 반응이 낮습니다."),
        ("risk", "같은 카테고리 기존 상품보다 전환이 낮은 것이 위험 요인입니다."),
    ],
)
def test_category_insufficient_is_read_as_no_card(field, text) -> None:
    assert reasons(field, text, with_codes(category="insufficient"), "judgement")
    assert reasons(field, text, with_codes(category="lower"), "judgement") == []


@pytest.mark.parametrize(
    ("field", "text"),
    [
        ("improve", "가격 인하를 권합니다."),
        ("next", "가격 실험으로 가상 구매 반응이 달라지는지 확인하세요."),
    ],
)
@pytest.mark.parametrize("code", ["insufficient", "no_signal"])
def test_price_without_check_signal_does_not_allow_price_change(
    field, text, code
) -> None:
    # 판정 보류는 카드 없음과 같고, 점검 신호 없음도 가격 점검을 요구하지 않으므로 같은 규칙이다.
    assert reasons(field, text, with_codes(price=code), "judgement")
    assert reasons(field, text, with_codes(price="check_price"), "judgement") == []
