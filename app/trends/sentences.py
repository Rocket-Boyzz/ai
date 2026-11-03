"""트렌드 해석의 서버 문장(ADR 초안 2026-11-03 4절 3단계·결과). LLM에 맡기지 않는 고정 문장과 문장 틀이다."""

from app.trends.facts import ItemFacts

NO_DATA_SUMMARY = "조회 기간에 분석 데이터가 없습니다."
FAILED_SUMMARY = "트렌드 조회 불가: 다시 시도해 주세요."
# 분석할 항목(ok)이 없는데 값 없음과 조회 실패가 섞여 있을 때의 전체 요약
NO_RESULT_OVERVIEW = (
    "조회한 요소 모두 분석 데이터가 없거나 트렌드를 조회하지 못했습니다."
)
# 관심이 적은 항목(같은 그룹 최고 평균의 1% 미만)에 덧붙이는 주의
LOW_INTEREST_NOTE = "관심이 적어 변화 폭이 크게 보일 수 있습니다."
# 세부 카테고리에 값이 없어 상위 카테고리로 올라가 조회한 그룹의 안내(ADR 초안 3·4절)
UPPER_CATEGORY_NOTICE = (
    "{requested} 분야 데이터가 부족해 {queried} 분야 기준으로 보여 줍니다."
)

LIMITS = [
    "네이버 쇼핑인사이트 클릭 추이이며, 같은 요청 안의 최댓값을 100으로 둔 상대 지수입니다. 실제 판매량이 아닙니다.",
    "다른 분야에서 조회한 값끼리는 비교할 수 없습니다.",
    "검색 수는 네이버 검색광고의 최근 한 달 검색 횟수(PC·모바일 합계)이며, 트렌드 지수(쇼핑 클릭 상대값)와 기준이 달라 서로 비교할 수 없습니다.",
    "성별·연령은 키워드 안의 클릭 비중이며 구매자 비율이 아닙니다.",
]
SOURCE = ["네이버 쇼핑인사이트", "네이버 검색광고"]


def category_notice(requested: str | None, queried: str) -> str | None:
    """상위 카테고리로 올라가 조회했을 때만 안내 문장을 만든다. LLM에 맡기지 않는다."""
    if requested is None:
        return None
    return UPPER_CATEGORY_NOTICE.format(requested=requested, queried=queried)


def fixed_summary(status: str) -> str:
    """ok가 아닌 항목의 고정 문장."""
    return FAILED_SUMMARY if status == "failed" else NO_DATA_SUMMARY


def template_summary(item: ItemFacts) -> str:
    """LLM 해석을 쓰지 못할 때 ok 항목에 쓰는 문장. 서버 계산값만 넣는다."""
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
    if facts["lowInterest"]:
        body = f"{body} {LOW_INTEREST_NOTE}"
    return f"{item.term}: {body}"


def template_overview(evidence: dict) -> str:
    """LLM 해석을 쓰지 못할 때의 종합 문단(2~4문장). 종합 근거(facts.overview_evidence)만 쓴다.

    1. 추이 방향별 요소 2. 겹치는 비중 상위 연령 3. 조합 월 검색 수(있을 때) 4. 관심이 적은 요소(있을 때)
    """
    sentences = [direction_sentence(evidence), shared_age_sentence(evidence)]
    if evidence["combinations"]:
        counts = ", ".join(
            f"{c['term']} {searches_text(c['monthlySearches'])}"
            for c in evidence["combinations"]
        )
        sentences.append(f"조합의 월 검색 수는 {counts}입니다.")
    if evidence["lowInterest"]:
        terms = "·".join(evidence["lowInterest"])
        sentences.append(
            f"관심이 적은 요소({terms})는 변화 폭이 크게 보일 수 있습니다."
        )
    return " ".join(sentences)


def direction_sentence(evidence: dict) -> str:
    parts = [
        f"{label} 요소는 {'·'.join(evidence[key])}"
        for key, label in (("up", "오른"), ("down", "내린"), ("flat", "비슷한"))
        if evidence[key]
    ]
    if not parts:
        return "값이 있는 주가 적어 최근 4주 추이를 판단한 요소가 없습니다."
    return f"최근 4주 관심이 {'이고, '.join(parts)}입니다."


def shared_age_sentence(evidence: dict) -> str:
    if not evidence["sharedAgeTop"]:
        return "클릭 비중이 큰 연령이 겹치는 요소는 없습니다."
    overlaps = ", ".join(
        f"{shared['age']}({'·'.join(shared['terms'])})"
        for shared in evidence["sharedAgeTop"]
    )
    return f"클릭 비중이 큰 연령이 겹치는 곳은 {overlaps}입니다."


def searches_text(value: int | str) -> str:
    # "175회 이상"·"20회 미만"은 이미 단위가 붙어 있다.
    return value if isinstance(value, str) else f"{value}회"


def no_result_overview(items: list[ItemFacts]) -> str:
    """ok 항목이 하나도 없을 때의 전체 요약. LLM을 부르지 않는다."""
    statuses = {item.status for item in items}
    if statuses == {"failed"}:
        return FAILED_SUMMARY
    if statuses == {"no_data"}:
        return NO_DATA_SUMMARY
    return NO_RESULT_OVERVIEW
