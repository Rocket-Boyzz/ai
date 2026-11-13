"""설명 초안은 공백 포함 100~500자다(ROC-279). 다른 동작을 보는 테스트의 짧은 초안을 범위 안으로 채운다."""

from app.agents.intro_draft import MIN_LENGTH, MOCK_FILLER, description_length


def in_range(text: str) -> str:
    """mock과 같은 채움 문장(브랜드·숫자·부적절 표현 없음)을 붙인다. 숫자 목록·문구 검사 결과가 바뀌지 않는다."""
    while description_length(text) < MIN_LENGTH:
        text += " " + MOCK_FILLER
    return text
