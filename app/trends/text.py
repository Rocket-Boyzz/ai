"""문장·프롬프트에 넣는 이름 다루기."""

from app.prompt_tags import strip_prompt_tags

HANGUL_FIRST, HANGUL_LAST = ord("가"), ord("힣")
FINAL_CONSONANTS = 28  # 한글 음절의 받침 경우의 수(받침 없음 포함)


def strip_tags(text: str) -> str:
    """프롬프트 태그를 지운다. 기업 입력과 같은 규칙(app/prompt_tags.py)을 쓴다(ADR-017·ROC-96)."""
    return strip_prompt_tags(text)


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
