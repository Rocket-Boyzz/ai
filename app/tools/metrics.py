"""인사이트 도구 get_aggregated_metrics. 서버 집계를 가져와(fetch_metrics) 에이전트 입력으로 바꾼다(to_agent_input).

에이전트는 수치를 계산하지 않으므로, 인용할 수 있는 값을 모두 '한국어 지표 이름 → 값'으로 펼쳐 준다.
정한 집계 필드만 옮기므로 사용자 ID·개별 이벤트 같은 개인 단위 데이터는 응답에 섞여 있어도 넘어가지 않는다.
"""

import copy
import logging
from datetime import date

from app.tools.sample_metrics import SAMPLE_METRICS

logger = logging.getLogger(__name__)

# 고유 조회자가 이 수보다 적은 고객군은 소표본이다. 30명은 제안값(ADR-016).
SMALL_SAMPLE_MIN_VIEWERS = 30

UNIT_LABELS = {"day": "일", "week": "주"}
SEGMENT_DIMENSIONS = {
    "ageGroup": "연령대",
    "gender": "성별",
    "ageGroupGender": "연령대·성별",
}
COMPARISONS = {
    "upcomingAvgConversion": "같은 카테고리 출시 예정 상품",
    "existingAvgConversion": "같은 카테고리 기존 상품",
}
VIEWS = "조회 수"
PURCHASES = "가상 구매 수"
UNIQUE_VIEWERS = "고유 조회자 수"
UNIQUE_BUYERS = "고유 가상 구매자 수"
CONVERSION_RATE = "가상 구매 전환율(%)"


async def fetch_metrics(
    product_id: str, date_from: date, date_to: date, unit: str
) -> dict:
    """상품의 기간별 집계를 백엔드 대시보드 응답 모양으로 가져온다.

    ponytail: 지금은 상품·기간과 상관없이 고정 예시를 돌려준다. ROC-94에서 백엔드 집계 API 호출로 바꾼다.
    """
    return copy.deepcopy(SAMPLE_METRICS)


async def get_aggregated_metrics(
    product_id: str, date_from: date, date_to: date, unit: str
) -> dict:
    """인사이트 에이전트에 넘길 집계 입력을 만든다."""
    return to_agent_input(await fetch_metrics(product_id, date_from, date_to, unit))


def to_agent_input(raw: dict) -> dict:
    """백엔드 대시보드 응답을 에이전트 입력으로 바꾼다. 비율은 퍼센트로 바꾸는 것 말고는 값을 고치지 않는다."""
    unit_label = UNIT_LABELS[raw["range"]["unit"]]
    core = raw["core"]
    metrics: dict[str, int | float] = {
        VIEWS: core["views"],
        PURCHASES: core["purchases"],
        UNIQUE_VIEWERS: core["uniqueViewers"],
        UNIQUE_BUYERS: core["uniqueBuyers"],
        CONVERSION_RATE: to_percent(raw["conversionRate"]),
    }
    for point in raw["trend"]:
        prefix = f"{point['period']} {unit_label}"
        metrics[f"{prefix} {VIEWS}"] = point["views"]
        metrics[f"{prefix} {PURCHASES}"] = point["purchases"]
        metrics[f"{prefix} {UNIQUE_VIEWERS}"] = point["uniqueViewers"]
        metrics[f"{prefix} {UNIQUE_BUYERS}"] = point["uniqueBuyers"]
        metrics[f"{prefix} {CONVERSION_RATE}"] = to_percent(point["conversionRate"])

    small_sample_groups = []
    for key, dimension in SEGMENT_DIMENSIONS.items():
        for segment in raw["segments"][key]:
            name = f"{dimension} {segment['group']}"
            metrics[f"{name} {UNIQUE_VIEWERS}"] = segment["uniqueViewers"]
            metrics[f"{name} {UNIQUE_BUYERS}"] = segment["uniqueBuyers"]
            metrics[f"{name} {CONVERSION_RATE}"] = to_percent(segment["rate"])
            # 백엔드 smallSample 표시 대신 기준값으로 판단한다. 소표본 검사(ROC-95, customer_groups)와 같은 기준을 쓰기 위해서다.
            if segment["uniqueViewers"] < SMALL_SAMPLE_MIN_VIEWERS:
                small_sample_groups.append(name)

    for key, label in COMPARISONS.items():
        comparison = raw["comparison"][key]
        metrics[f"{label} 평균 {CONVERSION_RATE}"] = to_percent(comparison["rate"])
        metrics[f"{label} {UNIQUE_VIEWERS}"] = comparison["uniqueViewers"]

    return {
        "기간": {
            "시작일": raw["range"]["from"],
            "종료일": raw["range"]["to"],
            "집계 단위": unit_label,
            "시간대": raw["range"]["timezone"],
        },
        "수집 기준": raw["collection"]["basis"],
        "소표본 기준": f"고유 조회자 {SMALL_SAMPLE_MIN_VIEWERS}명 미만",
        "지표": metrics,
        "소표본 고객군": small_sample_groups,
        "핵심 타깃 후보": to_key_target_candidates(raw),
        "서버 판정": to_judgments(raw["judgments"]),
    }


def to_key_target_candidates(raw: dict) -> list[str]:
    """백엔드 핵심 타깃 후보(그룹 라벨 "20대", "여", "20대·여")에 지표 이름과 같은 앞말을 붙인다.

    라벨이 어느 segments 차원에 있는지로 앞말을 정한다. segments에 없는 라벨은 지표가 없어 인용할 수 없으므로 뺀다.
    """
    names = []
    missing = []
    for label in raw["keyTargetGroups"]:
        for key, dimension in SEGMENT_DIMENSIONS.items():
            if any(segment["group"] == label for segment in raw["segments"][key]):
                names.append(f"{dimension} {label}")
                break
        else:
            missing.append(label)
    if missing:
        logger.warning(
            "핵심 타깃 후보 라벨 %d개가 segments에 없어 뺐습니다: %s",
            len(missing),
            missing,
        )
    return names


def to_judgments(judgments: list[dict]) -> dict[str, dict[str, str]]:
    """백엔드 판정 행을 '판정 항목 → {level, basis}'로 옮긴다.

    판정은 백엔드가 계산한다(ADR-029 제안). 여기서는 다시 계산하거나 값을 바꾸지 않고 정한 필드만 옮긴다.
    """
    return {j["item"]: {"level": j["level"], "basis": j["basis"]} for j in judgments}


def to_percent(rate: float) -> int | float:
    """0~1 비율을 퍼센트로 바꾼다.

    0.417 * 100 = 41.699999999999996 같은 부동소수 오차를 소수 첫째 자리 반올림으로 없앤다.
    명세 예시의 비율이 소수 셋째 자리까지라 그 범위에서는 이 반올림으로 잃는 값이 없다. 인용값 허용 범위는 ROC-158에서 정한다.
    정수가 되는 값(15.0)은 정수(15)로 둔다.
    """
    percent = round(rate * 100, 1)
    return int(percent) if percent.is_integer() else percent
