"""트렌드 해석의 서버 문장(ADR 초안 2026-11-03 4절). LLM에 맡기지 않는 고정 문장과 문장 틀이다.

- 항목 trend: direction·changePct로 만드는 틀 문장(LLM이 쓰지 않는다)
- 항목 caution: 관심이 적은 항목에 붙는 고정 문장
- 문장 틀(template_texts): LLM이 3번 모두 검사에 실패했거나 일시 오류로 끝났을 때 같은 칸 구조를 서버가 채운다
"""

import re

from app.trends.cautions import (
    EXTRA,
    ServerCaution,
)
from app.trends.facts import ItemFacts

NO_DATA_SUMMARY = "조회 기간에 분석 데이터가 없습니다."
FAILED_SUMMARY = "트렌드 조회 불가: 다시 시도해 주세요."
# 분석할 항목(ok)이 없는데 값 없음과 조회 실패가 섞여 있을 때의 전체 요약
NO_RESULT_OVERVIEW = (
    "조회한 요소 모두 분석 데이터가 없거나 트렌드를 조회하지 못했습니다."
)
# 관심이 적은 항목(같은 그룹 최고 평균의 1% 미만)의 caution
LOW_INTEREST_NOTE = "관심이 적어 변화 폭이 크게 보일 수 있습니다."
# 세부 카테고리에 값이 없어 상위 카테고리로 올라가 조회한 그룹의 안내(ADR 초안 3·4절)
UPPER_CATEGORY_NOTICE = (
    "{requested} 분야 데이터가 부족해 {queried} 분야 기준으로 보여 줍니다."
)
# 서버 코드가 하나도 없을 때 문장 틀이 쓰는 EXTRA
EXTRA_TEMPLATE = "외부 관심도는 가상 쇼핑몰에서의 실제 반응과 다를 수 있습니다."
NEXT_CHECK_TEMPLATE = (
    "가상 쇼핑몰에서 조회·가상 구매 반응을 연령대별로 나눠 확인합니다."
)
NO_SIGNAL_TEMPLATE = "겹치는 연령이나 조합 검색 수로 말할 관심 신호는 아직 없습니다."
NO_AGE_NOTE = "성별·연령 값이 없어 관심 연령을 말하지 않습니다."

LIMITS = [
    "네이버 쇼핑인사이트 클릭 추이이며, 같은 요청 안의 최댓값을 100으로 둔 상대 지수입니다. 실제 판매량이 아닙니다.",
    "다른 분야에서 조회한 값끼리는 비교할 수 없습니다.",
    "검색 수는 네이버 검색광고의 최근 한 달 검색 횟수(PC·모바일 합계)이며, 트렌드 지수(쇼핑 클릭 상대값)와 기준이 달라 서로 비교할 수 없습니다.",
    "성별·연령은 키워드 안의 클릭 비중이며 구매자 비율이 아닙니다.",
]
SOURCE = ["네이버 쇼핑인사이트", "네이버 검색광고"]

PAREN_SUFFIX = re.compile(r"\([^)]*\)$")
HANGUL_FIRST, HANGUL_LAST = ord("가"), ord("힣")
FINAL_CONSONANTS = 28  # 한글 음절의 받침 경우의 수(받침 없음 포함)


def category_notice(requested: str | None, queried: str) -> str | None:
    """상위 카테고리로 올라가 조회했을 때만 안내 문장을 만든다. LLM에 맡기지 않는다."""
    if requested is None:
        return None
    return UPPER_CATEGORY_NOTICE.format(requested=requested, queried=queried)


def fixed_trend(status: str) -> str:
    """ok가 아닌 항목의 trend 고정 문장."""
    return FAILED_SUMMARY if status == "failed" else NO_DATA_SUMMARY


def trend_sentence(item: ItemFacts) -> str:
    """ok 항목의 trend. 서버가 direction·changePct로 만든다. 하락은 부호를 떼고 쓴다."""
    facts = item.facts
    change = facts["changePct"]
    match facts["direction"]:
        case "undetermined":
            return "값이 있는 주가 적어 오르내림을 판단하지 않았습니다."
        case "up" if change is None:
            # 앞 4주 지수가 0이라 변화율이 없을 때
            return f"최근 4주 평균 클릭 지수가 {facts['lastAvg']}로 이전 4주보다 올랐습니다."
        case "up":
            return f"최근 4주 클릭 지수가 이전 4주보다 {change}% 올랐습니다."
        case "down":
            return f"최근 4주 클릭 지수가 이전 4주보다 {abs(change)}% 내렸습니다."
        case _:
            detail = f"({change}%)" if change is not None else ""
            return f"최근 4주 클릭 지수가 이전 4주와 비슷합니다{detail}."


def item_caution(item: ItemFacts) -> str | None:
    """ok 항목의 caution. 관심이 적을 때만 서버 고정 문장이다."""
    if item.facts is not None and item.facts["lowInterest"]:
        return LOW_INTEREST_NOTE
    return None


def template_note(item: ItemFacts) -> str:
    """LLM note를 쓰지 못할 때 ok 항목에 쓰는 문장. ageTop으로 만든다."""
    ages = item.facts["ageTop"]
    if not ages:
        return NO_AGE_NOTE
    if all(age.endswith("대") for age in ages):
        joined = f"{'·'.join(age[:-1] for age in ages)}대"
    else:
        joined = "·".join(ages)
    return f"{joined} 클릭 비중이 높습니다."


def topic(terms: str) -> str:
    """주제 조사(은·는). 마지막 요소 이름의 마지막 글자 받침으로 고른다. 괄호 설명("(식품 분야)")은 뺀다."""
    last = PAREN_SUFFIX.sub("", terms.split("·")[-1])[-1:]
    if last and HANGUL_FIRST <= ord(last) <= HANGUL_LAST:
        return "은" if (ord(last) - HANGUL_FIRST) % FINAL_CONSONANTS else "는"
    return "은(는)"


def template_caution(caution: ServerCaution) -> str:
    """서버 코드별 틀 문장(ADR 초안 4절 표). 같은 코드의 요소는 한 문장에 함께 쓴다."""
    terms = "·".join(caution.terms)
    match caution.code:
        case "DOWN":
            return (
                f"{terms}{topic(terms)} 최근 4주 관심이 이전 4주보다 내려가고 있습니다."
            )
        case "LOW_INTEREST":
            return (
                f"{terms}{topic(terms)} 같은 분야에서 관심이 매우 적어, "
                "변화 폭이 실제보다 크게 보일 수 있습니다."
            )
        case "FEW_WEEKS":
            return f"{terms}{topic(terms)} 값이 있는 주가 적어 오르내림을 판단하지 않았습니다."
        case "UPPER_CATEGORY":
            return upper_category_caution(caution)
        case "MISSING":
            return f"{terms}{topic(terms)} 조회되지 않아 해석에서 빠졌습니다."
        case "FEW_COMBINATION_SEARCHES":
            return few_searches_caution(caution)
    raise ValueError(f"틀 문장이 없는 코드: {caution.code}")


def upper_category_caution(caution: ServerCaution) -> str:
    tail = "세부 카테고리의 흐름과 다를 수 있습니다."
    if len(caution.pairs) == 1:
        requested, queried = caution.pairs[0]
        return (
            f"{requested} 분야 데이터가 부족해 {queried} 분야 기준으로 보았으며, {tail}"
        )
    pairs = "·".join(f"{requested}({queried})" for requested, queried in caution.pairs)
    return f"{pairs} 분야 데이터가 부족해 상위 분야 기준으로 보았으며, {tail}"


def few_searches_caution(caution: ServerCaution) -> str:
    tail = "두 요소를 함께 찾는 소비자는 아직 적습니다."
    if len(caution.searches) == 1:
        term, searches = caution.searches[0]
        text = searches_text(searches)
        # "20회 미만"·"175회 이상"은 이라, "50회"는 라가 붙는다.
        suffix = "라" if text.endswith("회") else "이라"
        return f"{term} 검색은 한 달 {text}{suffix}, {tail}"
    each = "·".join(
        f"{term}({searches_text(searches)})" for term, searches in caution.searches
    )
    return f"{each} 검색은 한 달 검색 수가 적어, {tail}"


def template_texts(
    items: list[ItemFacts], evidence: dict, cautions: list[ServerCaution]
) -> dict:
    """LLM이 쓰는 모든 칸을 서버 문장 틀로 채운다. 칸 구조는 LLM일 때와 같다.

    notes는 items의 위치 → note(ok 항목만)다. cautions는 코드 → 문장이며, 서버 코드가 없으면 EXTRA 틀 하나다.
    ok 항목이 하나도 없으면 headline은 고정 요약이고 signals는 조합 검색 수가 있을 때만 있다.
    """
    rated = [item for item in items if item.facts is not None]
    return {
        "headline": direction_sentence(evidence)
        if rated
        else no_result_overview(items),
        "signals": template_signals(rated, evidence),
        "cautions": {c.code: template_caution(c) for c in cautions}
        or {EXTRA: EXTRA_TEMPLATE},
        "nextChecks": [NEXT_CHECK_TEMPLATE],
        "notes": {
            index: template_note(item)
            for index, item in enumerate(items)
            if item.facts is not None
        },
    }


def template_signals(rated: list[ItemFacts], evidence: dict) -> list[str]:
    """겹치는 비중 상위 연령, 조합 월 검색 수. 둘 다 없으면 첫 요소의 월 검색 수 하나."""
    signals = []
    if evidence["sharedAgeTop"]:
        signals.append(shared_age_sentence(evidence))
    if evidence["combinations"]:
        counts = ", ".join(
            f"{c['term']} {searches_text(c['monthlySearches'])}"
            for c in evidence["combinations"]
        )
        signals.append(f"조합의 월 검색 수는 {counts}입니다.")
    if signals or not rated:
        return signals
    for item in rated:
        searches = item.facts["monthlySearches"]
        if searches is not None:
            return [f"{item.term}의 월 검색 수는 {searches_text(searches)}입니다."]
    return [NO_SIGNAL_TEMPLATE]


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
