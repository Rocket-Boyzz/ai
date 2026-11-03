"""트렌드 해석의 서버 문장(ADR 초안 2026-11-03 4절 3단계·결과). LLM에 맡기지 않는 고정 문장과 문장 틀이다."""

from app.trends.facts import ItemFacts

NO_DATA_SUMMARY = "조회 기간에 분석 데이터가 없습니다."
FAILED_SUMMARY = "트렌드 조회 불가: 다시 시도해 주세요."
# 분석할 항목(ok)이 없는데 값 없음과 조회 실패가 섞여 있을 때의 전체 요약
NO_RESULT_OVERVIEW = (
    "조회한 요소 모두 분석 데이터가 없거나 트렌드를 조회하지 못했습니다."
)

LIMITS = [
    "네이버 쇼핑인사이트 클릭 추이이며, 같은 요청 안의 최댓값을 100으로 둔 상대 지수입니다. 실제 판매량이 아닙니다.",
    "다른 분야에서 조회한 값끼리는 비교할 수 없습니다.",
    "검색 수는 네이버 검색광고의 최근 한 달 PC·모바일 검색 수이며, 쇼핑 클릭과 다릅니다.",
    "성별·연령은 키워드 안의 클릭 비중이며 구매자 비율이 아닙니다.",
]
SOURCE = ["네이버 쇼핑인사이트", "네이버 검색광고"]

DIRECTION_LABELS = {
    "up": "상승",
    "down": "하락",
    "flat": "보합",
    "undetermined": "판단 보류",
}


def fixed_summary(status: str) -> str:
    """ok가 아닌 항목의 고정 문장."""
    return FAILED_SUMMARY if status == "failed" else NO_DATA_SUMMARY


def template_summary(item: ItemFacts) -> str:
    """LLM 해석이 3번 모두 검사에 실패했을 때 ok 항목에 쓰는 문장. 서버 계산값만 넣는다."""
    facts = item.facts
    change = facts["changePct"]
    match facts["direction"]:
        case "undetermined":
            body = "값이 있는 주가 적어 추이를 판단하지 않았습니다."
        case "up" if change is None:
            # 앞 4주 지수가 0이라 변화율이 없을 때
            body = f"최근 4주 평균 지수가 {facts['lastAvg']}로 이전 4주보다 올랐습니다(상승)."
        case "up":
            body = f"최근 4주 지수가 이전 4주보다 {change}% 올랐습니다(상승)."
        case "down":
            body = f"최근 4주 지수가 이전 4주보다 {abs(change)}% 내렸습니다(하락)."
        case _:
            detail = f"{change}%, " if change is not None else ""
            body = f"최근 4주 지수가 이전 4주와 비슷합니다({detail}보합)."
    return f"{item.term}: {body}"


def template_overview(items: list[ItemFacts]) -> str:
    """LLM 해석이 3번 모두 실패했을 때의 전체 요약. 그룹(분야)별로 나눠 쓰고 그룹끼리 비교하지 않는다."""
    groups: dict[tuple[str, str], list[str]] = {}
    for item in items:
        if item.facts is None:
            continue
        label = DIRECTION_LABELS[item.facts["direction"]]
        key = (item.group_scope, item.category_name)
        groups.setdefault(key, []).append(f"{item.term} {label}")
    parts = [
        f"{category} 분야에서 {'·'.join(terms)}"
        for (_, category), terms in groups.items()
    ]
    return f"최근 4주 추이는 {', '.join(parts)}입니다."


def no_result_overview(items: list[ItemFacts]) -> str:
    """ok 항목이 하나도 없을 때의 전체 요약. LLM을 부르지 않는다."""
    statuses = {item.status for item in items}
    if statuses == {"failed"}:
        return FAILED_SUMMARY
    if statuses == {"no_data"}:
        return NO_DATA_SUMMARY
    return NO_RESULT_OVERVIEW
