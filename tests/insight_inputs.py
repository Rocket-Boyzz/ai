"""인사이트 테스트용 입력. 명세(docs/api/insight-input.md 3절)의 `input`과 같은 모양이다.

SAMPLE_INPUT은 고정 예시(고유 조회자 100명, 고유 가상 구매자 15명, 전환율 15%)를 4절 이름 규칙으로 펼친 것이다.
카테고리·가격 카드와 비교 지표는 없다(있는 입력은 five_card_input). 구간 값은 윌슨 구간을 소수 첫째 자리로 적은 것이다.
"""

import copy
import json
from pathlib import Path

# 공통 ADR-061 charts. 판정이 모두 있는 정상 응답의 값(다섯 키 모두 true)이다.
CHARTS = {"summary": True, "target": True, "improve": True, "risk": True, "limit": True}

FIXTURES = Path(__file__).parent / "fixtures" / "insight"
SAMPLE_INPUT_PATH = FIXTURES / "sample-input.json"
# sample-input에 더하는 category(lower)·price(check_price) 카드와 카테고리·가격 지표 7개(ROC-207). 숫자는 가짜다.
# 카드 문구·지표 이름은 backend develop(ROC-199)의 JudgementLabels·InsightMetricNames와 같다.
FIVE_CARD_INPUT_PATH = FIXTURES / "five-card-input.json"
# ROC-218 대표 입력(전체 input). 핵심 타깃 후보 근소 차이, 추이 변화 판정 없음인데 주별 전환율이 내려가 보임. 숫자는 가짜다.
NEAR_TIE_INPUT_PATH = FIXTURES / "near-tie-input.json"
FLAT_OVERLAP_INPUT_PATH = FIXTURES / "flat-overlap-input.json"
# ROC-239 대표 입력. near-tie를 바탕으로 backend(ROC-212) 규칙대로 keyTargetGap·1·2위 차이(%p)·전체 대비 배수를 더했다. 숫자는 가짜다.
KEY_TARGET_CLOSE_INPUT_PATH = FIXTURES / "key-target-close-input.json"
KEY_TARGET_DISTINCT_INPUT_PATH = FIXTURES / "key-target-distinct-input.json"
# ROC-236 대표 입력. key-target-distinct에 같은 카테고리 다른 테스트 상품 평균 두 지표(공통 ADR-060 결정 3)만 더했다.
# 평균의 고유 조회자가 30명 이상(640명)·미만(24명)이다. 숫자는 가짜다.
TEST_PRODUCT_AVERAGE_INPUT_PATH = FIXTURES / "test-product-average-input.json"
TEST_PRODUCT_AVERAGE_SMALL_INPUT_PATH = (
    FIXTURES / "test-product-average-small-input.json"
)

REQUEST = {
    "productId": "3f2b8c1e-7d4a-4c9e-9b1a-2e6f5d8c0a17",
    "from": "2026-10-20",
    "to": "2026-11-02",
    "unit": "week",
}


def sample_input() -> dict:
    """고정 예시 input. 호출마다 새 사본이라 테스트가 고쳐도 다른 테스트에 번지지 않는다."""
    return json.loads(SAMPLE_INPUT_PATH.read_text(encoding="utf-8"))


def five_card_input() -> dict:
    """판정 카드 5장(sample·trend·target·category·price) 대표 입력. sample-input에 파일의 지표·카드를 더한다. 호출마다 새 사본이다."""
    data = sample_input()
    extra = json.loads(FIVE_CARD_INPUT_PATH.read_text(encoding="utf-8"))
    data["metrics"] |= extra["metrics"]
    data["judgements"] += extra["judgements"]
    return data


def near_tie_input() -> dict:
    """핵심 타깃 후보 3개(20대·여 34%, 연령대 20대 33%, 20대·남 32%), 추이 flat. 호출마다 새 사본이다."""
    return json.loads(NEAR_TIE_INPUT_PATH.read_text(encoding="utf-8"))


def flat_overlap_input() -> dict:
    """주별 전환율 22→17.8→13.8%이지만 구간이 겹쳐 추이 flat, 후보 없음. 호출마다 새 사본이다."""
    return json.loads(FLAT_OVERLAP_INPUT_PATH.read_text(encoding="utf-8"))


def key_target_close_input() -> dict:
    """후보 3개(20대·여 33.3%, 연령대 20대 33%, 20대·남 32.7%), 1·2위 차이 0.3%p라 close. 호출마다 새 사본이다."""
    return json.loads(KEY_TARGET_CLOSE_INPUT_PATH.read_text(encoding="utf-8"))


def key_target_distinct_input() -> dict:
    """후보 3개(20대·여 36%, 연령대 20대 34%, 20대·남 32%), 1·2위 차이 2%p라 distinct. 호출마다 새 사본이다."""
    return json.loads(KEY_TARGET_DISTINCT_INPUT_PATH.read_text(encoding="utf-8"))


def peer_average_input() -> dict:
    """key-target-distinct + 다른 테스트 상품 평균 전환율 21.4%·고유 조회자 640명. 호출마다 새 사본이다."""
    return json.loads(TEST_PRODUCT_AVERAGE_INPUT_PATH.read_text(encoding="utf-8"))


def peer_average_small_input() -> dict:
    """key-target-distinct + 다른 테스트 상품 평균 전환율 25%·고유 조회자 24명(30명 미만). 호출마다 새 사본이다."""
    return json.loads(TEST_PRODUCT_AVERAGE_SMALL_INPUT_PATH.read_text(encoding="utf-8"))


def sample_request() -> dict:
    return copy.deepcopy(REQUEST) | {"input": sample_input()}
