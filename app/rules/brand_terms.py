"""소개문 초안의 브랜드·상표 금지어 찾기. 백엔드 BannedTermMatcher(ADR 2026-10-29-content-check)와 같은 규칙이다.

목록은 backend `banned-terms.txt`를 복사한 `brand_terms.txt` 한 곳에서 읽는다. 규칙:
- 대소문자를 가리지 않고, 공백 문자(유니코드 공백 포함)를 무시한 부분 일치로 찾는다("신 라 면"도 "신라면"에 걸림).
- 공백을 하나라도 건너뛴 일치는 시작이 덩어리(공백으로 나뉜 말)의 시작이고 끝이 덩어리의 끝일 때만 인정한다
  ("청정 원료"는 청정원에 걸리지 않음).
- 영문·숫자로만 된 3자 이하 금지어(CJ)는 원문에서 바로 앞뒤 글자가 영문·숫자가 아닐 때만 걸린다.
- 같은 위치의 중복은 하나만 남기고 시작·끝 위치 순으로 돌려준다.
백엔드 규칙을 바꾸면 이 파일도 같이 바꾼다(확인 필요: 두 곳을 하나로 맞추는 방법).

백엔드 Java 구현과 알려진 차이(한국어 설명에서는 사실상 나오지 않아 코드는 그대로 둔다):
- U+0085(NEL)는 Python `isspace()`만 True라 Python에서만 공백으로 무시된다.
- U+0130(İ)은 Java `toLowerCase`가 i로 바꾸지만 Python `lower()`는 두 글자가 되어 원문을 그대로 둔다.
  이 글자가 든 금지어는 판정이 백엔드와 다를 수 있다.
"""

import unicodedata
from functools import cache
from pathlib import Path

BRAND_TERMS_FILE = Path(__file__).resolve().parent / "brand_terms.txt"
# 이 길이 이하의 영문·숫자 금지어는 단어 경계에서만 건다(백엔드 SHORT_TERM_MAX_LENGTH).
SHORT_TERM_MAX_LENGTH = 3
BYTE_ORDER_MARK = "\ufeff"


def is_ignorable(char: str) -> bool:
    """공백·탭·줄바꿈과 유니코드 공백(전각 공백, NBSP 등)."""
    return char.isspace() or unicodedata.category(char) in ("Zs", "Zl", "Zp")


def lower(char: str) -> str:
    """글자 수가 바뀌면 위치를 되돌릴 수 없으므로, 소문자가 한 글자일 때만 바꾼다."""
    lowered = char.lower()
    return lowered if len(lowered) == 1 else char


def normalize(text: str) -> str:
    return "".join(lower(c) for c in text if not is_ignorable(c))


def is_ascii_alphanumeric(char: str) -> bool:
    return char.isascii() and char.isalnum()


@cache
def load_terms() -> tuple[str, ...]:
    """공백을 빼고 소문자로 바꾼 금지어. 같은 말은 하나만 남긴다. '#' 줄과 빈 줄은 건너뛴다."""
    lines = BRAND_TERMS_FILE.read_text(encoding="utf-8").splitlines()
    terms: dict[str, None] = {}
    for index, line in enumerate(lines):
        value = line.removeprefix(BYTE_ORDER_MARK) if index == 0 else line
        stripped = value.strip()
        if not stripped or stripped.startswith("#"):
            continue
        term = normalize(stripped)
        if term:
            terms[term] = None
    return tuple(terms)


def is_short_alphanumeric(term: str) -> bool:
    return len(term) <= SHORT_TERM_MAX_LENGTH and all(
        is_ascii_alphanumeric(c) for c in term
    )


def is_word_boundary(text: str, start: int, end: int) -> bool:
    before = start == 0 or not is_ascii_alphanumeric(text[start - 1])
    after = end == len(text) or not is_ascii_alphanumeric(text[end])
    return before and after


def covers_whole_tokens(text: str, start: int, end: int) -> bool:
    starts_token = start == 0 or is_ignorable(text[start - 1])
    ends_token = end == len(text) or is_ignorable(text[end])
    return starts_token and ends_token


def find_brand_hits(text: str) -> list[str]:
    """text에서 걸린 금지어 표현(원문에서 잘라 낸 부분)을 위치 순으로 돌려준다."""
    terms = load_terms()
    if not text or not terms:
        return []
    # 공백을 뺀 소문자 문자열과, 그 각 글자의 원문 위치
    original_index: list[int] = []
    compact: list[str] = []
    for i, char in enumerate(text):
        if is_ignorable(char):
            continue
        original_index.append(i)
        compact.append(lower(char))
    haystack = "".join(compact)

    spans: set[tuple[int, int]] = set()
    for term in terms:
        needs_boundary = is_short_alphanumeric(term)
        at = haystack.find(term)
        while at >= 0:
            start = original_index[at]
            end = original_index[at + len(term) - 1] + 1
            at = haystack.find(term, at + 1)
            if needs_boundary and not is_word_boundary(text, start, end):
                continue
            # 공백을 건너뛴 일치는 덩어리를 통째로 덮을 때만 인정한다.
            if end - start > len(term) and not covers_whole_tokens(text, start, end):
                continue
            spans.add((start, end))
    return [text[start:end] for start, end in sorted(spans)]
