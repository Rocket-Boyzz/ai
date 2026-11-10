"""1차 분석 요소 분해 에이전트(ROC-87). 한 줄 소개를 소비자가 따로 검색할 수 있는 요소로 나눈다. 도구는 주지 않는다.

LLM 출력은 그대로 쓰지 않는다. 서버가 꼬리말 떼기·맛 표현 빼기·소개 안에 있는지·길이·중복·브랜드 금지어를 검사한다
(1차 분석 흐름 ADR 초안 §2 "요소 검사"). 재시도와 대체는 그래프 노드(split_elements)가 맡는다.
"""

import itertools
import re
import unicodedata
from functools import cache
from pathlib import Path
from string import Template
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app import settings
from app.llm import complete_json

PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"
SYSTEM_PROMPT = (PROMPT_DIR / "idea_elements_system.md").read_text(encoding="utf-8")
USER_PROMPT = Template(
    (PROMPT_DIR / "idea_elements_user.md").read_text(encoding="utf-8")
)

# 프롬프트 파일(idea_elements_*.md)을 바꾸면 날짜를 고친다. 노드 로그와 LangSmith 메타데이터에 남는다(ai-agent-rules).
PROMPT_VERSION = "idea-elements-2026-11-04"
# LLM 오류·출력 형식 오류·남은 요소 없음은 최대 2회 다시 생성한다(최초 포함 3번, ai-agent-rules).
MAX_ATTEMPTS = 3
MAX_ELEMENTS = 5
MAX_ALTERNATIVES = 2
MAX_TERM_LENGTH = 10
# 재시도가 모두 실패했을 때 소개에서 가져올 낱말 수
FALLBACK_WORDS = 3
# 조합은 검색광고 검색 수만 볼 용도라 몇 개만 만든다.
MAX_COMBINATIONS = 3
# 합성어 후보(요소 + 상품 종류): 상품 종류마다 맨 앞 "그대로 붙인 형태"를 포함해 최대 3개, 후보 하나는 공백 없이 2~12자.
MAX_COMPOUND_TERMS = 3
MIN_COMPOUND_LENGTH = 2
MAX_COMPOUND_LENGTH = 12
# 재료 이름에 붙은 맛·향 꼬리말. 붙이면 단독으로 검색되지 않는다(2026-11-03 네이버 실측). 긴 것부터 비교한다.
FLAVOR_SUFFIXES = ("풍미", "향", "맛")
# 맛 표현. 단독으로는 검색·클릭이 적어 값이 없으므로 요소로 쓰지 않는다(ROC-87, 2026-11-03 결정).
# 프롬프트가 먼저 막고, 이 목록은 LLM이 그래도 낸 것을 서버가 거른다. 꼬리말을 뗀 뒤의 형태로 비교한다
# (감칠맛 → 감칠, 매운맛 → 매운, 불향 → 불). 목록에 없는 맛 표현은 거르지 못한다.
TASTE_WORDS = frozenset(
    {
        "감칠",
        "단",
        "짠",
        "신",
        "쓴",
        "불",
        "손",
        "매운",
        "매콤",
        "매콤한",
        "달콤",
        "달콤한",
        "달달",
        "달달한",
        "새콤",
        "새콤한",
        "새콤달콤",
        "새콤달콤한",
        "상큼",
        "상큼한",
        "고소",
        "고소한",
        "짭짤",
        "짭짤한",
        "짭조름",
        "짭조름한",
        "담백",
        "담백한",
        "얼큰",
        "얼큰한",
        "칼칼",
        "칼칼한",
        "쌉싸름",
        "쌉싸름한",
        "진한",
        "깊은",
    }
)
# 실제 브랜드·상표(ai-agent-rules PoC 목록). 실제 목록과 관리 위치는 아직 정하지 않았다.
BRAND_BANNED_WORDS = (
    "농심",
    "오뚜기",
    "삼양",
    "CJ",
    "비비고",
    "롯데",
    "오리온",
    "신라면",
    "불닭",
    "새우깡",
    "초코파이",
    "햇반",
)
# 기존 상품 이름. 검색 수가 아주 많아 합성어로 뽑히면 재료가 아니라 그 상품에 대한 관심이 섞인다(2026-11-04 실측).
# 부분 문자열이 아니라 합성어 후보가 이 이름과 정확히 같을 때만 뺀다(찰떡아이스크림 후보와 요소 term은 막지 않는다).
EXISTING_PRODUCT_NAMES = frozenset({"찰떡아이스"})
FALLBACK_TYPE = "unknown"
WHITESPACE = re.compile(r"\s+")
# 소개 안의 입력 태그. 남겨 두면 소개가 <입력> 밖으로 빠져나가 지시처럼 읽힐 수 있다(ADR-017).
INPUT_TAG = re.compile(r"<\s*/?\s*입력\s*>")
# 태그 모양을 숨기는 글자는 목록이 아니라 범주로 막는다. 서식 문자(Cf: 제로폭·소프트 하이픈·방향 표시 등)와
# 결합 문자(Mn·Me)는 지우고, 꺾쇠·슬래시를 닮은 글자는 반각 꺾쇠·슬래시로 바꾼 뒤 태그를 찾는다.
HIDDEN_CATEGORIES = frozenset({"Cf", "Mn", "Me"})
ANGLE_NAMES = (
    "ANGLE BRACKET",
    "ANGLE QUOTATION MARK",
    "LESS-THAN SIGN",
    "GREATER-THAN SIGN",
)


@cache
def fold_char(char: str) -> str:
    """꺾쇠·슬래시를 닮은 글자는 <, >, /로, 나머지는 그대로 돌려준다(전각·작은 형태는 NFKC, 그 밖에는 유니코드 이름)."""
    if char in "<>/":
        return char
    folded = unicodedata.normalize("NFKC", char)
    if folded in ("<", ">", "/"):
        return folded
    name = unicodedata.name(char, "")
    if any(key in name for key in ANGLE_NAMES):
        return "<" if "LEFT" in name or "LESS" in name else ">"
    if (
        ("SOLIDUS" in name or "SLASH" in name)
        and "REVERSE" not in name
        and unicodedata.category(char) in ("Sm", "Po")
    ):
        return "/"
    return char


# 문자열 자리에 숫자가 오는 등 형식이 다르면 바꾸지 않고 실패시키려고 strict로 둔다.
class RawElement(BaseModel):
    model_config = ConfigDict(strict=True)

    term: str
    # 맛(flavor)은 종류로 두지 않는다(ROC-87). 다른 값이 오면 출력 형식 오류로 다시 만든다.
    type: Literal["product", "ingredient", "form"]
    from_word: str = Field(alias="fromWord")
    alternatives: list[str] = Field(default_factory=list)
    # 이 요소를 상품 종류에 붙인 소비자 검색 형태(1~3개). product 요소는 빈 목록이다. 서버 검사는 compound_terms가 한다.
    compound_candidates: list[str] = Field(
        default_factory=list, alias="compoundCandidates"
    )


class ElementsReply(BaseModel):
    model_config = ConfigDict(strict=True)

    elements: list[RawElement]


class ElementsOutputError(ValueError):
    """LLM 응답이 요소 스키마에 맞지 않음. 메시지에는 실패한 필드 위치와 오류 종류만 담는다."""


def strip_input_tags(text: str) -> str:
    """NFC로 맞추고 서식·결합 문자를 지우고 꺾쇠·슬래시 닮은 글자를 <, >, /로 바꾼 뒤, 입력 태그를
    더 바뀌지 않을 때까지 지운다(< /입력>, ＜／입력＞, <입<입력>력>처럼 숨기거나 겹친 태그도 지운다)."""
    text = unicodedata.normalize("NFC", text)
    text = "".join(
        fold_char(c) for c in text if unicodedata.category(c) not in HIDDEN_CATEGORIES
    )
    # 지운 글자 때문에 한글 자모가 새로 이어질 수 있어 한 번 더 합친다.
    text = unicodedata.normalize("NFC", text)
    while True:
        stripped = INPUT_TAG.sub("", text)
        if stripped == text:
            return text
        text = stripped


def build_user_prompt(one_liner: str) -> str:
    return USER_PROMPT.substitute(one_liner=strip_input_tags(one_liner))


def parse_elements(content: str | None) -> list[RawElement]:
    try:
        return ElementsReply.model_validate_json(content or "").elements
    except ValidationError as exc:
        # ValidationError 메시지에는 응답 원문(input_value)이 들어가 로그에 남으므로 위치·종류만 옮긴다.
        errors = exc.errors(include_input=False, include_url=False)
        detail = ", ".join(
            f"{'.'.join(map(str, e['loc'])) or '(root)'}:{e['type']}" for e in errors
        )
        raise ElementsOutputError(f"요소 출력 스키마 불일치: {detail}") from None


async def generate_elements(one_liner: str) -> list[RawElement]:
    """LLM을 한 번 불러 요소 목록으로 파싱한다. 파싱에 실패하면 ElementsOutputError를 올린다."""
    if settings.LLM_MOCK:
        # LLM_MODE=mock: 소개의 낱말을 상품(product) 요소로 쓴다. 서버 검사(check_elements)는 실제와 같게 거친다.
        words = fallback_elements(one_liner)
        return [RawElement.model_validate({**w, "type": "product"}) for w in words]
    content = await complete_json(
        settings.IDEA_MODEL, SYSTEM_PROMPT, build_user_prompt(one_liner)
    )
    return parse_elements(content)


def normalize(text: str) -> str:
    """NFC로 맞추고 공백을 모두 뺀다. 소개 안에 있는지 비교할 때와 검색어 형태에 같이 쓴다."""
    return WHITESPACE.sub("", unicodedata.normalize("NFC", text))


def strip_flavor_suffix(term: str) -> str:
    """맛·향 꼬리말을 뗀다(트러플향 → 트러플). 꼬리말만 있는 말(맛, 향)은 그대로 둔다."""
    for suffix in FLAVOR_SUFFIXES:
        if term.endswith(suffix) and len(term) > len(suffix):
            return term[: -len(suffix)]
    return term


def is_taste_expression(word: str) -> bool:
    """맛 표현뿐인 말인지. 꼬리말만 있는 말(향·맛·풍미), 맛 표현(매콤한), 꼬리말을 떼면 맛 표현인 말(감칠맛)."""
    return (
        word in FLAVOR_SUFFIXES
        or word in TASTE_WORDS
        or strip_flavor_suffix(word) in TASTE_WORDS
    )


def has_brand(word: str) -> bool:
    folded = word.casefold()
    return any(banned.casefold() in folded for banned in BRAND_BANNED_WORDS)


def is_search_word(word: str) -> bool:
    """검색어로 쓸 수 있는 형태인지: 1~10자이고 브랜드 금지어가 없다."""
    return 1 <= len(word) <= MAX_TERM_LENGTH and not has_brand(word)


def check_elements(raw: list[RawElement], one_liner: str) -> list[dict]:
    """서버 검사를 통과한 요소만 순서대로 최대 5개 돌려준다. 통과하지 못한 요소는 하나씩 뺀다."""
    intro = normalize(one_liner)
    checked: list[dict] = []
    seen: set[str] = set()
    for element in raw:
        term = normalize(element.term)
        # 맛 표현은 종류와 상관없이 요소로 쓰지 않는다. product는 꼬리말을 떼지 않는다(망고맛 피자).
        if is_taste_expression(term):
            continue
        if element.type != "product":
            term = strip_flavor_suffix(term)
        # 소개에 없는 말은 쓰지 않는다. 대체 형태(alternatives)는 소개에 없어도 된다.
        if term not in intro or not is_search_word(term) or term in seen:
            continue
        seen.add(term)
        alternatives: list[str] = []
        for alternative in map(normalize, element.alternatives):
            if (
                is_search_word(alternative)
                and not is_taste_expression(alternative)
                and alternative != term
                and alternative not in alternatives
            ):
                alternatives.append(alternative)
        # fromWord도 소개에 있는 말이고 브랜드가 없을 때만 그대로 쓴다. 아니면 term으로 바꾼다.
        from_word = element.from_word
        normalized_from = normalize(from_word)
        if not normalized_from or normalized_from not in intro or has_brand(from_word):
            from_word = term
        checked.append(
            {
                "term": term,
                "type": element.type,
                "fromWord": from_word,
                "alternatives": alternatives[:MAX_ALTERNATIVES],
                # 상품 종류와 합치는 지점(fill_compound_candidates)에서 채운다.
                "compoundCandidates": [],
            }
        )
        if len(checked) == MAX_ELEMENTS:
            break
    return checked


def fallback_elements(one_liner: str) -> list[dict]:
    """LLM 요소를 쓸 수 없을 때, 소개를 공백으로 나눈 낱말 중 1~10자이고 브랜드·맛 표현이 아닌 앞 3개를 쓴다.

    소개 안의 입력 태그는 먼저 지운다. 중복은 하나만 남긴다. 쓸 낱말이 없으면 빈 목록이다.
    """
    words = strip_input_tags(one_liner).split()
    picked = [
        w
        for w in dict.fromkeys(words)
        if is_search_word(w) and not is_taste_expression(w)
    ][:FALLBACK_WORDS]
    return [
        {
            "term": w,
            "type": FALLBACK_TYPE,
            "fromWord": w,
            "alternatives": [],
            "compoundCandidates": [],
        }
        for w in picked
    ]


def combine(elements: list[dict]) -> list[str]:
    """product가 아닌 요소끼리 순서대로 2개씩 붙인 말(예: 트러플짜장)을 최대 3개 만든다."""
    terms = [e["term"] for e in elements if e["type"] != "product"]
    pairs = itertools.combinations(terms, 2)
    return [a + b for a, b in itertools.islice(pairs, MAX_COMBINATIONS)]


def candidate_hints(raw: list[RawElement]) -> dict[str, list[str]]:
    """LLM이 낸 합성어 후보를 check_elements가 쓰는 term(꼬리말 뗀 형태)별로 모은다. 검사는 하지 않는다."""
    hints: dict[str, list[str]] = {}
    for element in raw:
        if element.type == "product":
            continue
        term = strip_flavor_suffix(normalize(element.term))
        if element.compound_candidates:
            hints.setdefault(term, []).extend(
                map(normalize, element.compound_candidates)
            )
    return hints


def compound_terms(
    element_term: str, product_words: list[str], llm_terms: list[str]
) -> list[str]:
    """한 요소·한 상품 종류의 합성어 후보. product_words[0]이 상품 종류 term, 나머지는 그 alternatives다.

    맨 앞은 서버가 요소 term + 상품 term을 그대로 붙여 넣는다(LLM이 안 냈어도). 나머지 LLM 후보는 요소 term을 포함하고,
    그것을 뺀 말이 상품 term이나 alternatives의 일부·전체이며, 공백 없이 2~12자이고, 브랜드·맛 표현이 없어야 한다.
    중복은 하나만 남기고 전체 최대 3개다.
    """
    terms = [element_term + product_words[0]]
    for candidate in llm_terms:
        if len(terms) == MAX_COMPOUND_TERMS:
            break
        rest = candidate.replace(element_term, "", 1)
        if (
            candidate in terms
            or element_term not in candidate
            or not MIN_COMPOUND_LENGTH <= len(candidate) <= MAX_COMPOUND_LENGTH
            or has_brand(candidate)
            or candidate in EXISTING_PRODUCT_NAMES
            or not rest
            or not any(rest in word for word in product_words)
            # 1글자 목록 항목(단·신·불 등)은 다른 낱말 안에 흔히 들어 있어 통째 낱말일 때만(is_taste_expression) 거른다.
            or is_taste_expression(rest)
            or any(w in rest for w in (*FLAVOR_SUFFIXES, *TASTE_WORDS) if len(w) >= 2)
        ):
            continue
        terms.append(candidate)
    return terms


def fill_compound_candidates(
    elements: list[dict],
    hints: dict[str, list[str]],
    source: str,
    category_name: str,
) -> list[dict]:
    """요소마다 compoundCandidates를 채운 새 목록을 돌려준다.

    상품 종류(product) 요소마다 한 항목이고, 상품 종류 요소가 없으면 기업이 고른 세부 카테고리 이름(category_name)을 쓴다.
    대체 낱말(fallback)은 종류를 모르므로 후보를 만들지 않는다.
    """
    # (결과의 product 이름, 상품 낱말 목록). 첫 낱말이 그대로 붙일 상품 term, 나머지는 허용 낱말이다.
    products = [
        (e["term"], [e["term"], *e["alternatives"]])
        for e in elements
        if e["type"] == "product"
    ]
    name = normalize(category_name)
    if not products and name:
        # 카테고리 이름의 "/"(카레/짜장)는 부분마다 상품 낱말로 쓴다. product에는 원래 이름을 둔다.
        products = [(name, [w for w in name.split("/") if w])]
    filled = []
    for element in elements:
        candidates = []
        if source == "llm" and element["type"] in ("ingredient", "form"):
            candidates = [
                {
                    "product": product,
                    "terms": compound_terms(
                        element["term"], words, hints.get(element["term"], [])
                    ),
                }
                for product, words in products
                if words
            ]
        filled.append({**element, "compoundCandidates": candidates})
    return filled
