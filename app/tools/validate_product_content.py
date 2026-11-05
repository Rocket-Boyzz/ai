"""validate_product_content 도구(ROC-89): AI가 쓴 설명 초안만 검사한다. 기업이 쓴 글은 검사하지 않는다.

- 브랜드·상표: 백엔드와 같은 목록·같은 매칭 규칙(app/rules/brand_terms.py)
- 부적절 내용(욕설·정치·비하·무관): LLM 검사 한 번(app/agents/intro_check.py)
- 아라비아 숫자: 초안에 나온 숫자 덩어리를 unknownNumbers로 돌려준다(초안은 숫자를 쓰지 않는 것이 규칙이다).
hit가 있어도(fail) 다시 만들지 않는다(공통 ADR-014). 판정만 돌려주고 초안은 고치지 않는다.
"""

import re
import unicodedata

from app.agents.intro_check import check_inappropriate
from app.rules.brand_terms import find_brand_hits

# 쉼표 묶음(1,000)과 소수(14.6)를 한 덩어리로 본다. 전각 숫자는 NFKC로 반각이 된 뒤 찾는다.
NUMBER = re.compile(r"[0-9]+(?:[.,][0-9]+)*")


def find_unknown_numbers(description: str) -> list[str]:
    """초안에 나온 아라비아 숫자 덩어리를 처음 나온 순서대로, 같은 값은 한 번만 돌려준다."""
    found = NUMBER.findall(unicodedata.normalize("NFKC", description))
    return list(dict.fromkeys(found))


async def validate_product_content(description: str) -> dict:
    """`{productCheck: {result, hits}, unknownNumbers}`. 부적절 내용 검사 LLM 오류는 그대로 올린다(그래프가 처리)."""
    hits = [{"type": "brand", "text": text} for text in find_brand_hits(description)]
    hits += await check_inappropriate(description)
    return {
        "productCheck": {"result": "fail" if hits else "pass", "hits": hits},
        "unknownNumbers": find_unknown_numbers(description),
    }
