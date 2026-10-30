"""ROC-92: get_aggregated_metrics가 백엔드 대시보드 집계를 에이전트 입력(한국어 지표 이름 → 값)으로 바꾼다."""

import asyncio
import copy
from datetime import date

from app.tools.metrics import (
    SMALL_SAMPLE_MIN_VIEWERS,
    get_aggregated_metrics,
    to_agent_input,
)
from app.tools.sample_metrics import SAMPLE_METRICS


def run_tool() -> dict:
    return asyncio.run(
        get_aggregated_metrics(
            "3f2b8c1e-7d4a-4c9e-9b1a-2e6f5d8c0a17",
            date(2026, 10, 20),
            date(2026, 11, 2),
            "week",
        )
    )


def segment(group: str, viewers: int, buyers: int, rate: float) -> dict:
    return {
        "group": group,
        "uniqueViewers": viewers,
        "uniqueBuyers": buyers,
        "rate": rate,
        "smallSample": viewers < 30,
    }


def test_fixed_example_core_metrics_use_feature_names() -> None:
    metrics = run_tool()["지표"]

    # ai-insight.feature Background와 같은 이름·값
    assert metrics["고유 조회자 수"] == 100
    assert metrics["고유 가상 구매자 수"] == 15
    assert metrics["가상 구매 전환율(%)"] == 15


def test_fixed_example_has_period_and_collection_basis() -> None:
    agent_input = run_tool()

    assert agent_input["기간"] == {
        "시작일": "2026-10-20",
        "종료일": "2026-11-02",
        "집계 단위": "주",
        "시간대": "Asia/Seoul",
    }
    assert agent_input["수집 기준"] == "로그인한 소비자의 상세 조회·가상 구매"
    assert agent_input["소표본 기준"] == "고유 조회자 30명 미만"


def test_fixed_example_has_large_and_small_sample_segments() -> None:
    agent_input = run_tool()

    assert agent_input["지표"]["연령대 20대 고유 조회자 수"] >= SMALL_SAMPLE_MIN_VIEWERS
    assert "연령대 20대" not in agent_input["소표본 고객군"]
    assert agent_input["지표"]["연령대 40대 고유 조회자 수"] < SMALL_SAMPLE_MIN_VIEWERS
    assert "연령대 40대" in agent_input["소표본 고객군"]


def test_rates_become_percent_without_float_noise() -> None:
    raw = copy.deepcopy(SAMPLE_METRICS)
    raw["segments"] = {
        "ageGroup": [segment("30대", 12, 5, 0.417)],
        "gender": [segment("여", 22, 9, 0.143)],
        "ageGroupGender": [segment("30대·여", 7, 0, 0.0)],
    }

    metrics = to_agent_input(raw)["지표"]

    # 0.417 * 100 = 41.699999999999996 같은 오차를 소수 첫째 자리 반올림으로 없앤다.
    assert metrics["연령대 30대 가상 구매 전환율(%)"] == 41.7
    assert metrics["성별 여 가상 구매 전환율(%)"] == 14.3
    # 정수가 되는 값은 정수로 둔다(feature의 "15"와 같은 모양).
    assert metrics["연령대·성별 30대·여 가상 구매 전환율(%)"] == 0
    assert isinstance(metrics["연령대·성별 30대·여 가상 구매 전환율(%)"], int)


def test_small_sample_uses_unique_viewer_threshold() -> None:
    raw = copy.deepcopy(SAMPLE_METRICS)
    raw["segments"] = {
        "ageGroup": [segment("20대", 29, 3, 0.103), segment("30대", 30, 3, 0.1)],
        "gender": [segment("여", 31, 3, 0.097)],
        "ageGroupGender": [],
    }

    assert to_agent_input(raw)["소표본 고객군"] == ["연령대 20대"]


def test_segment_and_trend_and_comparison_metrics_are_named() -> None:
    metrics = run_tool()["지표"]

    assert metrics["연령대·성별 20대·여 고유 가상 구매자 수"] == 6
    assert metrics["2026-10-26 주 고유 조회자 수"] == 48
    assert metrics["2026-10-26 주 가상 구매 전환율(%)"] == 14.6
    assert metrics["같은 카테고리 출시 예정 상품 평균 가상 구매 전환율(%)"] == 31
    assert metrics["같은 카테고리 기존 상품 평균 가상 구매 전환율(%)"] == 20


def test_personal_level_fields_are_not_passed_to_agent() -> None:
    raw = copy.deepcopy(SAMPLE_METRICS)
    raw["userIds"] = ["user-1", "user-2"]
    raw["events"] = [{"userId": "user-1", "type": "VIEW"}]
    raw["segments"]["gender"][0]["userIds"] = ["user-1"]

    text = str(to_agent_input(raw))

    # 정한 집계 필드만 옮기므로 백엔드 응답에 다른 필드가 섞여도 에이전트로 가지 않는다.
    assert "user-1" not in text
    assert "VIEW" not in text


JUDGMENT_ITEMS = [
    "표본 충분도",
    "카테고리 대비 반응",
    "기간 추이",
    "핵심 타깃",
    "가격 검토 방향",
]


def test_fixed_example_has_five_server_judgments() -> None:
    # ROC-92: 고정 예시(백엔드 응답 모양)에 대시보드 시안의 판정 5종이 행마다 {item, level, basis}로 있다.
    judgments = SAMPLE_METRICS["judgments"]

    assert [j["item"] for j in judgments] == JUDGMENT_ITEMS
    assert all(set(j) == {"item", "level", "basis"} for j in judgments)


def test_fixed_example_judgments_match_example_numbers() -> None:
    # ROC-92: 예시 판정은 예시 수치에 ADR-029(제안) 규칙을 적용한 고정값이다.
    # 고유 조회자 100명, 전환율 15%(기존 평균 20%가 구간 안), 첫·마지막 주 구간 겹침, 조건을 만족하는 고객군 없음.
    levels = {item: value["level"] for item, value in run_tool()["서버 판정"].items()}

    assert levels == {
        "표본 충분도": "판정 가능",
        "카테고리 대비 반응": "비슷함",
        "기간 추이": "변화 판정 없음",
        "핵심 타깃": "후보 없음",
        "가격 검토 방향": "가격 조정 근거 없음",
    }


def test_server_judgments_pass_to_agent_unchanged() -> None:
    # ROC-92: 판정은 백엔드가 계산하고(ADR-029) AI 서버는 값을 고치지 않고 에이전트 입력에 넘긴다.
    raw = copy.deepcopy(SAMPLE_METRICS)
    raw["judgments"] = [
        {"item": "표본 충분도", "level": "예비", "basis": "고유 조회자가 45명입니다."},
        {"item": "핵심 타깃", "level": "연령대 20대", "basis": "조건을 만족합니다."},
    ]

    assert to_agent_input(raw)["서버 판정"] == {
        "표본 충분도": {"level": "예비", "basis": "고유 조회자가 45명입니다."},
        "핵심 타깃": {"level": "연령대 20대", "basis": "조건을 만족합니다."},
    }


def test_server_judgments_drop_extra_fields() -> None:
    # ROC-92: 판정 행에 다른 필드가 섞여도 item·level·basis만 넘긴다(개인 단위 데이터 차단).
    raw = copy.deepcopy(SAMPLE_METRICS)
    raw["judgments"][0]["userIds"] = ["user-1"]

    text = str(to_agent_input(raw)["서버 판정"])

    assert "user-1" not in text
