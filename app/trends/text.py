"""문장·프롬프트에 넣는 이름 다루기."""

import re
import unicodedata

# 프롬프트가 쓰는 태그. 입력 값에 이 태그가 있으면 태그 밖으로 지시를 넣을 수 있다(ADR-017).
PROMPT_TAG = re.compile(r"<\s*/?\s*(?:입력|자료|사실)\s*>")
HANGUL_FIRST, HANGUL_LAST = ord("가"), ord("힣")
FINAL_CONSONANTS = 28  # 한글 음절의 받침 경우의 수(받침 없음 포함)


def strip_tags(text: str) -> str:
    """NFC로 맞춘 뒤 프롬프트 태그를 더 바뀌지 않을 때까지 지운다(<</입력>/입력> 같은 중첩도 지운다)."""
    text = unicodedata.normalize("NFC", text)
    while True:
        stripped = PROMPT_TAG.sub("", text)
        if stripped == text:
            return text
        text = stripped


def has_final(word: str) -> bool | None:
    """마지막 글자의 받침 유무. 한글이 아니면 None."""
    last = word.rstrip("'\" ")[-1:]
    if last and HANGUL_FIRST <= ord(last) <= HANGUL_LAST:
        return (ord(last) - HANGUL_FIRST) % FINAL_CONSONANTS != 0
    return None


def topic(word: str) -> str:
    """주제 조사(은·는)가 붙은 이름."""
    final = has_final(word)
    return word + ("은(는)" if final is None else "은" if final else "는")
