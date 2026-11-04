"""인사이트 테스트용 입력. 명세(docs/api/insight-input.md 3절)의 `input`과 같은 모양이다.

SAMPLE_INPUT은 고정 예시(고유 조회자 100명, 고유 가상 구매자 15명, 전환율 15%)를 4절 이름 규칙으로 펼친 것이다.
카테고리·가격 카드(ROC-161 전)와 비교 지표는 없다. 구간 값은 윌슨 구간을 소수 첫째 자리로 적은 것이다.
"""

import copy
import json
from pathlib import Path

SAMPLE_INPUT_PATH = Path(__file__).parent / "fixtures" / "insight" / "sample-input.json"

REQUEST = {
    "productId": "3f2b8c1e-7d4a-4c9e-9b1a-2e6f5d8c0a17",
    "from": "2026-10-20",
    "to": "2026-11-02",
    "unit": "week",
}


def sample_input() -> dict:
    """고정 예시 input. 호출마다 새 사본이라 테스트가 고쳐도 다른 테스트에 번지지 않는다."""
    return json.loads(SAMPLE_INPUT_PATH.read_text(encoding="utf-8"))


def sample_request() -> dict:
    return copy.deepcopy(REQUEST) | {"input": sample_input()}
