"""트렌드 해석의 서버 문장(ADR 초안 2026-11-03 4절). LLM에 맡기지 않는 고정 문장과 문장 틀이다.

- 항목 trend: direction·changePct로 만드는 틀 문장(LLM이 쓰지 않는다)
- 한계(limits)·출처(source): 고정 문장
- 문장 틀(template_interpretation): LLM이 3번 모두 검사에 실패했거나 일시 오류로 끝났을 때, 또는 LLM을 부르지 않을 때
  같은 칸 구조를 서버가 사실 목록으로 채운다
"""

from app.trends.factlist import POSITIVE, Analysis, Caution
from app.trends.facts import Card
from app.trends.text import strip_tags, topic

NO_DATA_SUMMARY = "조회 기간에 클릭 값이 없습니다."
FAILED_SUMMARY = "트렌드 조회 불가: 다시 시도해 주세요."
# 분석할 항목(ok)이 없는데 값 없음과 조회 실패가 섞여 있을 때의 전체 요약
NO_RESULT_VERDICT = "조회한 요소 모두 값이 없거나 트렌드를 조회하지 못했습니다."
UNDETERMINED_TREND = "값이 있는 주가 적어 오르내림을 판단하지 않았습니다."
NO_MOVEMENT_VERDICT = "값이 있는 주가 적어 최근 4주 추이를 판단한 요소가 없습니다."

LIMITS = [
    "클릭 지수는 네이버 쇼핑인사이트 클릭의 상대값이며 실제 판매량이 아닙니다.",
    "재료·형태는 식품 분야에서 조회합니다. 식품 값에는 그 재료가 들어간 다른 상품 클릭도 섞입니다.",
    '"이 상품과 함께"는 재료·형태를 상품에 붙인 검색어의 클릭입니다. 값이 없으면 그 조합으로 찾는 소비자가 아직 적다는 뜻이며, 수요가 없다는 뜻은 아닙니다. 이미 알려진 상품 이름과 같은 검색어는 그 상품에 대한 관심일 수 있습니다.',
    "서로 다른 요청의 지수끼리는 크기를 비교할 수 없습니다.",
    "검색 수는 네이버 검색광고의 최근 한 달 검색 횟수(PC·모바일 합계)이며 분야를 가리지 않습니다.",
    "성별·연령은 키워드 안의 클릭 비중이며 구매자 비율이 아닙니다.",
]
SOURCE = ["네이버 쇼핑인사이트", "네이버 검색광고"]

# 틀 문장의 actions. 판단 근거가 없는 고정 문장이다.
TEMPLATE_ACTIONS = [
    {
        "kind": "제안",
        "text": "관심이 큰 요소를 앞세운 상품명과 그렇지 않은 상품명을 함께 준비합니다.",
        "basis": [],
    },
    {
        "kind": "가상 쇼핑몰 확인",
        "text": "가상 쇼핑몰에서 관심이 큰 요소를 앞세운 상품명과 그렇지 않은 상품명의 조회·가상 구매 반응을 비교합니다.",
        "basis": [],
    },
    {
        "kind": "가상 쇼핑몰 확인",
        "text": "가상 쇼핑몰에서 연령대별 조회·가상 구매 반응을 나눠 확인합니다.",
        "basis": [],
    },
]


def trend_sentence(card: Card) -> str:
    """항목 trend. ok면 direction·changePct로, 아니면 상태별 고정 문장으로 서버가 만든다. 하락은 부호를 떼고 쓴다."""
    facts = card.facts
    if facts is None:
        return FAILED_SUMMARY if card.status == "failed" else NO_DATA_SUMMARY
    change = facts["changePct"]
    match facts["direction"]:
        case "undetermined":
            return UNDETERMINED_TREND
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


def caution_sentence(caution: Caution) -> str:
    """서버 코드별 틀 문장(ADR 초안 4절 표)."""
    t = caution.term
    match caution.code:
        case "DOWN":
            return f"{topic(t)} 최근 4주 관심이 이전 4주보다 내려가고 있습니다."
        case "FEW_WEEKS":
            return f"{topic(t)} 값이 있는 주가 적어 오르내림을 판단하지 않았습니다."
        case "LOW_INTEREST":
            return f"{topic(t)} 식품에서 관심이 매우 적어, 변화 폭이 실제보다 크게 보일 수 있습니다."
        case "WEAK_IN_PRODUCT":
            return (
                f"{topic(t)} 재료 자체의 관심은 위쪽이지만 이 상품과 붙인 검색 '{caution.detail}'로 "
                "찾는 소비자는 아직 적습니다."
            )
        case "MISSING":
            return f"{topic(t)} 조회되지 않아 해석에서 빠졌습니다."
        case "FEW_COMBINATION_SEARCHES":
            detail = caution.detail or ""
            # "20회 미만"·"175회 이상"은 이라, "50회"는 라가 붙는다.
            suffix = "라" if detail.endswith("회") else "이라"
            return f"{t} 검색은 한 달 {detail}{suffix}, 두 요소를 함께 찾는 소비자는 아직 적습니다."
    raise ValueError(f"틀 문장이 없는 코드: {caution.code}")


def template_interpretation(analysis: Analysis, cards: list[Card]) -> dict:
    """LLM이 쓰는 모든 칸을 서버 문장 틀로 채운다. 칸 구조는 LLM일 때와 같다(weaknesses의 label은 조립 단계에서 붙인다).

    - verdict: 오르는·내리는 요소 나열
    - insights: ok 요소마다 사실 목록에서 한 문장씩
    - strengths: 긍정 사실 문장 1~2개(없으면 0개)
    - weaknesses: 서버 코드마다 틀 문장
    - actions: 고정 문장
    """
    elements = [c for c in cards if c.scope == "elements"]
    ok = [c for c in elements if c.facts is not None]
    return {
        "verdict": direction_sentence(ok) if ok else no_result_verdict(elements),
        "insights": [
            insight for card in ok if (insight := template_insight(analysis, card))
        ],
        "strengths": [
            {"text": f.sentence, "basis": [f.id]}
            for f in [
                f for f in analysis.facts if f.polarity == POSITIVE and f.sentence
            ][:2]
        ],
        "weaknesses": [
            {
                "code": c.code,
                "text": caution_sentence(c),
                "basis": [c.fact_id],
            }
            for c in analysis.cautions
        ],
        "actions": [dict(a) for a in TEMPLATE_ACTIONS],
    }


def template_insight(analysis: Analysis, card: Card) -> dict | None:
    """요소의 사실 중 문장이 있는 것(추이·식품 안 비중·월 검색 수) 앞 둘을 이어 한 문장 묶음으로 쓴다."""
    term = strip_tags(card.term)
    own = [f for f in analysis.facts if f.term == term and f.sentence][:2]
    if not own:
        return None
    return {
        "title": term,
        "body": " ".join(f.sentence for f in own),
        "basis": [f.id for f in own],
    }


def direction_sentence(ok: list[Card]) -> str:
    parts = []
    for direction, word in (("up", "오른"), ("down", "내린"), ("flat", "비슷한")):
        names = [
            strip_tags(c.term)
            for c in ok
            if c.facts["direction"] == direction and not c.facts["sparse"]
        ]
        if names:
            parts.append(f"{word} 요소는 {'·'.join(names)}")
    if not parts:
        return NO_MOVEMENT_VERDICT
    return f"최근 4주 관심이 {'이고, '.join(parts)}입니다."


def no_result_verdict(elements: list[Card]) -> str:
    """ok 요소가 하나도 없을 때의 한 줄. LLM을 부르지 않는다."""
    statuses = {c.status for c in elements}
    if statuses == {"failed"}:
        return FAILED_SUMMARY
    if statuses == {"no_data"}:
        return NO_DATA_SUMMARY
    return NO_RESULT_VERDICT
