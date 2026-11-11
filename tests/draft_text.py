"""설명 초안은 공백 포함 100~500자다(ROC-279). 다른 동작을 보는 테스트의 짧은 초안을 범위 안으로 채운다."""

# 브랜드·숫자·부적절 표현이 없는 문장. 붙여도 숫자 목록·문구 검사 결과가 바뀌지 않는다.
FILLER = " 입력한 핵심 특징을 중심으로 소비자에게 상품을 소개하는 설명 초안입니다."


def in_range(text: str) -> str:
    while len(text.strip()) < 100:
        text += FILLER
    return text
