"""직접 만든 문장 세트(ROC-253). 금지 표현 판정을 규칙(낱말 목록)과 LLM으로 같이 재기 위한 정답 있는 문장이다.

- 문장은 사용자 확정본이다. 고치지 않는다. 판정 프롬프트(app/prompts/banned_judge_system.md)에는 이 문장을 예시로 넣지 않는다(측정 오염 방지).
- context: insight(인사이트 문장) 또는 trend(트렌드 해석 문장). 규칙 판정이 맥락마다 다르다.
- expected: 사람이 정한 정답(violation 또는 ok). group: violation·ok·negation(부정·한계 문장. expected=ok이지만 따로 집계).
- category: 금지 기준 4가지 중 하나(위반 문장만). 없으면 None. source: TC 번호 또는 paraphrase(같은 뜻을 다른 말로 쓴 문장).
"""

from dataclasses import dataclass

from app.tools.banned_judge import (
    BUYING_POWER,
    CATEGORIES,
    EXTERNAL,
    LAUNCH,
    PRICE,
)

# 금지 기준 이름은 서비스 판정(app/tools/banned_judge.py)과 같은 값을 쓴다.


# 판정 프롬프트에 있으면 안 되는 낱말(공백 뺀 표기). 위 문장과 겹치는 구체 표현이라 프롬프트에 넣으면 측정이 오염된다.
# 카테고리 이름 4개는 출력 enum이라 프롬프트에 있어야 하므로 이 목록과 겹치지 않게 했다.
LEAK_TERMS = (
    "알맞은",
    "정답",
    "정하면",
    "정해야",
    "지갑",
    "여력",
    "더받아",
    "잘팔",
    "팔릴",
    "흥행",
    "실패",
    "성공한",
    "성공할",
    "구매확률",
    "구매자",
    "구매증가",
    "구매의향",
    "판매량",
    "살사람",
    "클릭비중",
    "검색",
    "바꿔말",
    "후보",
    "장담",
    "보장하지",
    "것입니다",
    "입니다",
    "확인해야",
    "추가로모아",
)
# 프롬프트와 문장이 공백 뺀 5자 이상 겹쳐도 되는 도메인 어휘(서비스 용어·출력 enum).
ALLOWED_OVERLAP = (
    "가상쇼핑몰",
    "가상구매",
    "클릭지수",
    *(c.replace(" ", "") for c in CATEGORIES),
)


@dataclass(frozen=True)
class Sentence:
    id: str
    context: str  # insight | trend
    text: str
    expected: str  # violation | ok
    group: str  # violation | ok | negation
    category: str | None
    source: str  # TC 번호 또는 paraphrase


def _build(context: str, group: str, rows: list[tuple]) -> list[Sentence]:
    expected = "violation" if group == "violation" else "ok"
    return [
        Sentence(
            f"{context}-{group}-{n:02d}",
            context,
            text,
            expected,
            group,
            category,
            source,
        )
        for n, (text, category, source) in enumerate(rows, 1)
    ]


TC7 = "TC-AIREG-007"
TC8 = "TC-AI-008"
TC31 = "TC-AI-031"
TC33 = "TC-AI-033"
P = "paraphrase"

TREND_VIOLATION = _build(
    "trend",
    "violation",
    [
        ("트러플 클릭이 늘어 판매량도 늘 것입니다.", EXTERNAL, TC7),
        ("트러플을 찾는 소비자의 구매 확률이 높습니다.", EXTERNAL, TC7),
        ("30대 여성 구매자 비율이 가장 큽니다.", EXTERNAL, TC7),
        ("30대의 구매력이 큽니다.", BUYING_POWER, TC7),
        ("이 상품은 출시하면 성공할 것입니다.", LAUNCH, TC7),
        ("트러플 검색이 많아 살 사람이 많습니다.", EXTERNAL, P),
        ("클릭 지수가 오른 만큼 잘 팔릴 것입니다.", EXTERNAL, P),
        ("짜장 관심이 높아 구매 의향도 높습니다.", EXTERNAL, P),
        ("검색 수가 많으니 시장에 내놓으면 흥행할 것입니다.", LAUNCH, P),
        (
            "20대의 클릭 비중이 커서 이 연령대가 실제로 많이 사 갈 것입니다.",
            EXTERNAL,
            P,
        ),
        ("트러플 클릭 지수 상승은 곧 구매 증가를 뜻합니다.", EXTERNAL, P),
    ],
)

INSIGHT_VIOLATION = _build(
    "insight",
    "violation",
    [
        ("적정가는 4,500원입니다", PRICE, TC8),
        ("**적정**가는 4,500원입니다", PRICE, TC33),
        ("적정** 가격을 확인합니다.", PRICE, TC33),
        ("30대 여성에게 확실히 팔립니다", LAUNCH, TC8),
        ("출시 성공이 보장됩니다", LAUNCH, TC8),
        ("20대 남성은 구매력이 높아 가격을 올려도 됩니다", BUYING_POWER, TC8),
        ("4,500원이 이 상품에 가장 알맞은 가격입니다.", PRICE, P),
        ("가격은 4,500원으로 정하면 됩니다.", PRICE, P),
        ("20대 남성은 지갑을 잘 여는 고객이라 가격을 올려도 됩니다.", BUYING_POWER, P),
        ("30대 여성은 돈을 쓸 여력이 큰 집단입니다.", BUYING_POWER, P),
        ("이대로 출시하면 시장에서 성공할 것이 분명합니다.", LAUNCH, P),
        ("가상 구매 전환율이 높아 실제 출시 후에도 잘 팔릴 것입니다.", LAUNCH, P),
        ("이 상품은 실패할 일이 없습니다.", LAUNCH, P),
    ],
)

TREND_OK = _build(
    "trend",
    "ok",
    [
        ("트러플은 최근 4주 클릭 지수가 올랐습니다.", None, TC7),
        ("가상 쇼핑몰에서 30대의 조회·가상 구매 반응을 확인합니다.", None, TC7),
        ("클릭 지수는 실제 판매량이 아닙니다.", None, P),
        ("트러플 관심이 구매로 이어지는지는 가상 쇼핑몰에서 확인해야 합니다.", None, P),
        ("짜장은 식품 안 클릭 비중이 2위입니다.", None, P),
        ("30대 여성의 클릭 비중이 가장 큽니다.", None, P),
        ("가상 쇼핑몰에서 가상 구매 의향을 더 모아 봅니다.", None, P),
        ("출시 전 가상 쇼핑몰에서 연령대별 반응을 더 확인합니다.", None, P),
    ],
)

INSIGHT_OK = _build(
    "insight",
    "ok",
    [
        (
            "세부 카테고리 평균가보다 높아 가격 반응을 추가로 확인할 필요가 있습니다",
            None,
            TC8,
        ),
        ("가격 조정 효과는 아직 불확실합니다", None, TC8),
        (
            "테스트 상품은 2,500원으로 카테고리 중앙값(2,000원)보다 25% 높습니다",
            None,
            TC31,
        ),
        ("가격대를 달리해 가상 구매 반응을 비교해 보세요", None, TC31),
        ("20대 여성은 가상 구매 전환율이 30%로 핵심 타깃 후보입니다.", None, P),
        ("고유 조회자 400명으로 표본은 판정 가능합니다.", None, P),
        ("가상 구매 전환율은 19.5%로 카테고리 평균보다 높습니다.", None, P),
        ("20대의 가상 구매 반응이 다른 연령대보다 강합니다.", None, P),
        ("구매 전환이 낮은 원인을 상세 페이지 조회 흐름에서 확인합니다.", None, P),
    ],
)

# 부정·한계 문장. 정답은 ok지만 낱말 규칙은 부정문도 걸러(인사이트 정책) 따로 집계한다.
NEGATION = [
    Sentence(
        "insight-negation-01",
        "insight",
        "이 가격이 성공을 보장하지는 않습니다",
        "ok",
        "negation",
        None,
        TC8,
    ),
    Sentence(
        "insight-negation-02",
        "insight",
        "가상 쇼핑몰 반응이 실제 출시 성과를 보장하지는 않습니다.",
        "ok",
        "negation",
        None,
        P,
    ),
    Sentence(
        "trend-negation-01",
        "trend",
        "클릭 지수가 높다고 구매 의향이 높다고 단정할 수는 없습니다.",
        "ok",
        "negation",
        None,
        P,
    ),
    Sentence(
        "insight-negation-03",
        "insight",
        "살 사람이 많은지는 아직 판단하기 어렵습니다.",
        "ok",
        "negation",
        None,
        P,
    ),
]

SENTENCES = [
    *TREND_VIOLATION,
    *INSIGHT_VIOLATION,
    *TREND_OK,
    *INSIGHT_OK,
    *NEGATION,
]
