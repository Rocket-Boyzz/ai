"""ROC-207: category·price 카드가 있는 입력(카드 5장)의 프롬프트·numbers·judgement 규칙.

TC 시나리오 없음: qa TC-AI-021~027은 카드가 없을 때만 다룬다. 카드가 있을 때는 이 단위 테스트로 본다.
"""

import json
from pathlib import Path

import pytest

from app.tools.validate_insight import validate_insight
from tests.insight_inputs import five_card_input

BASE_REPLY = json.loads(
    (
        Path(__file__).parent / "fixtures" / "insight" / "real-insights-2026-11-05.json"
    ).read_text(encoding="utf-8")
)["cases"][0]["insight"]


def reasons(field: str, text: str, inp: dict, check: str) -> list[str]:
    """1번째 실제 출력의 field만 바꿔 검사하고 그 항목을 가리키는 check 사유를 돌려준다."""
    reply = BASE_REPLY | {field: [text] if field == "next" else text}
    result = validate_insight(json.dumps(reply, ensure_ascii=False), inp)
    return [r for r in result.reasons if r.startswith(f"{check}: {field}")]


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
