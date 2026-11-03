"""1차 분석 요소 분해 에이전트(ROC-87). 한 줄 소개를 소비자가 따로 검색할 수 있는 요소로 나눈다. 도구는 주지 않는다.

LLM 출력은 그대로 쓰지 않는다. 서버가 꼬리말 떼기·소개 안에 있는지·길이·중복·브랜드 금지어를 검사한다
(1차 분석 흐름 ADR 초안 §2 "요소 검사"). 재시도와 대체는 그래프 노드(split_elements)가 맡는다.
"""

import itertools
import re
import unicodedata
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

# LLM 오류·출력 형식 오류·남은 요소 없음은 최대 2회 다시 생성한다(최초 포함 3번, ai-agent-rules).
MAX_ATTEMPTS = 3
MAX_ELEMENTS = 5
MAX_ALTERNATIVES = 2
MAX_TERM_LENGTH = 10
# 재시도가 모두 실패했을 때 소개에서 가져올 낱말 수
FALLBACK_WORDS = 3
# 조합은 검색광고 검색 수만 볼 용도라 몇 개만 만든다.
MAX_COMBINATIONS = 3
# 맛·향 표현은 꼬리말을 붙이면 단독으로 검색되지 않는다(2026-11-03 네이버 실측). 긴 것부터 비교한다.
FLAVOR_SUFFIXES = ("풍미", "향", "맛")
# 떼고 남는 말이 이보다 짧으면(단맛·불맛·손맛) 떼지 않는다. 뗀 말이 뜻을 잃는다.
MIN_STRIPPED_LENGTH = 2
# 꼬리말이 낱말의 일부라 떼면 뜻이 없어지는 말. 길이 기준만으로는 걸러지지 않는다(감칠맛 → 감칠).
SUFFIX_KEPT_WORDS = frozenset({"감칠맛"})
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
FALLBACK_TYPE = "unknown"
WHITESPACE = re.compile(r"\s+")
# 소개 안의 입력 태그. 남겨 두면 소개가 <입력> 밖으로 빠져나가 지시처럼 읽힐 수 있다(ADR-017).
INPUT_TAG = re.compile(r"</?\s*입력\s*>")


# 문자열 자리에 숫자가 오는 등 형식이 다르면 바꾸지 않고 실패시키려고 strict로 둔다.
class RawElement(BaseModel):
    model_config = ConfigDict(strict=True)

    term: str
    type: Literal["product", "ingredient", "flavor", "form"]
    from_word: str = Field(alias="fromWord")
    alternatives: list[str] = Field(default_factory=list)


class ElementsReply(BaseModel):
    model_config = ConfigDict(strict=True)

    elements: list[RawElement]


class ElementsOutputError(ValueError):
    """LLM 응답이 요소 스키마에 맞지 않음. 메시지에는 실패한 필드 위치와 오류 종류만 담는다."""


def strip_input_tags(text: str) -> str:
    """NFC로 맞춘 뒤 입력 태그를 더 바뀌지 않을 때까지 지운다(<입<입력>력>처럼 겹친 태그도 지운다)."""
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
    content = await complete_json(
        settings.IDEA_MODEL, SYSTEM_PROMPT, build_user_prompt(one_liner)
    )
    return parse_elements(content)


def normalize(text: str) -> str:
    """NFC로 맞추고 공백을 모두 뺀다. 소개 안에 있는지 비교할 때와 검색어 형태에 같이 쓴다."""
    return WHITESPACE.sub("", unicodedata.normalize("NFC", text))


def strip_flavor_suffix(term: str) -> str:
    if term in SUFFIX_KEPT_WORDS:
        return term
    for suffix in FLAVOR_SUFFIXES:
        if term.endswith(suffix) and len(term) - len(suffix) >= MIN_STRIPPED_LENGTH:
            return term[: -len(suffix)]
    return term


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
            }
        )
        if len(checked) == MAX_ELEMENTS:
            break
    return checked


def fallback_elements(one_liner: str) -> list[dict]:
    """LLM 요소를 쓸 수 없을 때, 소개를 공백으로 나눈 낱말 중 1~10자이고 브랜드가 없는 앞 3개를 쓴다.

    중복은 하나만 남긴다. 쓸 낱말이 없으면 빈 목록이다.
    """
    words = unicodedata.normalize("NFC", one_liner).split()
    picked = [w for w in dict.fromkeys(words) if is_search_word(w)][:FALLBACK_WORDS]
    return [
        {"term": w, "type": FALLBACK_TYPE, "fromWord": w, "alternatives": []}
        for w in picked
    ]


def combine(elements: list[dict]) -> list[str]:
    """product가 아닌 요소끼리 순서대로 2개씩 붙인 말(예: 트러플짜장)을 최대 3개 만든다."""
    terms = [e["term"] for e in elements if e["type"] != "product"]
    pairs = itertools.combinations(terms, 2)
    return [a + b for a, b in itertools.islice(pairs, MAX_COMBINATIONS)]
