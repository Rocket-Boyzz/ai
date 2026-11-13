"""상품을 서비스 세부 카테고리 하나로 분류한다.

- 선택지는 호출하는 쪽이 넘긴 서비스 카테고리 목록과 '해당 없음'뿐이다. 새 카테고리를 만들지 않는다.
- 맞는 카테고리가 없으면 category_code는 비우고 code=CATEGORY_UNMAPPED를 돌려준다(ai-agent-rules).
- confidence가 AUTO_ACCEPT 미만이면 needs_review=True. 기존 상품은 적재하지 않고(ROC-162),
  상품 등록 도우미는 기업 확인으로 넘긴다(ROC-86).
- 이름이 비슷한 정답 라벨 상품을 예시로 함께 넘긴다(2026-10-30 표본 평가 89 → 95/100).
"""

import csv
import math
import re
from pathlib import Path

from pydantic import BaseModel, Field

from app import settings

from .decisions import Choice, DecisionUnavailable, ask_choice, default_client
from .prompts import (
    CATEGORY_NOTES,
    DEVELOPER_PROMPT,
    INSTRUCTIONS,
    PROMPT_VERSION,
    UNMAPPED_LABEL,
    UNMAPPED_NOTE,
)

CATEGORY_UNMAPPED = "CATEGORY_UNMAPPED"
# 사람이 확정한 기존 상품 정답 라벨(상품명, 네이버 카테고리 코드). 비어 있으면 '해당 없음'
LABELED_EXAMPLES_CSV = Path(__file__).resolve().parent / "data" / "labeled_examples.csv"
# 제안값. 정답 라벨로 신뢰도 구간별 정답률을 재서 다시 정한다
AUTO_ACCEPT = 0.8
EXAMPLE_LIMIT = 5
EXAMPLE_MIN_SIMILARITY = 0.2
# 용량·괄호 표기는 이름 비교에서 뺀다
NAME_NOISE = re.compile(
    r"\[[^\]]*\]|\([^)]*\)|[\d.,]+\s*(kg|g|ml|l|입|개)?", re.IGNORECASE
)


class Category(BaseModel):
    code: str  # 네이버 카테고리 코드 (category.naverCategoryCode)
    path: str  # 예: "식품 > 스낵/과자 > 일반스낵"


class ProductInput(BaseModel):
    name: str
    brand: str = ""
    source_category_path: list[str] = Field(default_factory=list)
    image_urls: list[str] = Field(default_factory=list)


class LabeledExample(BaseModel):
    name: str
    category_code: str | None  # None이면 사람이 '해당 없음'으로 확정한 상품


class CategoryResult(BaseModel):
    category_code: str | None
    code: str | None = None  # 맞는 카테고리가 없으면 CATEGORY_UNMAPPED
    confidence: float | None
    needs_review: bool
    probabilities: dict[str, float]
    prompt_version: str = PROMPT_VERSION


def load_labeled_examples(path: Path = LABELED_EXAMPLES_CSV) -> list[LabeledExample]:
    with open(path, encoding="utf-8", newline="") as f:
        return [
            LabeledExample(name=row["name"], category_code=row["category_code"] or None)
            for row in csv.DictReader(f)
        ]


def _bigrams(name: str) -> set[str]:
    core = re.sub(r"\s+", "", NAME_NOISE.sub("", name).lower())
    return {core[i : i + 2] for i in range(len(core) - 1)}


def similar_examples(
    name: str,
    examples: list[LabeledExample],
    categories: list[Category],
    limit: int = EXAMPLE_LIMIT,
) -> list[dict]:
    """이름이 비슷한(글자 2개 단위 자카드 유사도) 정답 라벨 상품을 유사도 순으로 돌려준다."""
    paths = {c.code: c.path for c in categories}
    grams = _bigrams(name)
    scored = []
    for example in examples:
        other = _bigrams(example.name)
        if not grams or not other:
            continue
        score = len(grams & other) / len(grams | other)
        if score < EXAMPLE_MIN_SIMILARITY:
            continue
        # 지금 목록에 없는 카테고리의 예시는 쓰지 않는다
        if example.category_code is not None and example.category_code not in paths:
            continue
        label = (
            paths[example.category_code] if example.category_code else UNMAPPED_LABEL
        )
        scored.append((score, example.name, label))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [{"상품명": n, "정답 카테고리": label} for _, n, label in scored[:limit]]


def classify_category(
    product: ProductInput,
    categories: list[Category],
    examples: list[LabeledExample] | None = None,
    client=None,
) -> CategoryResult:
    """서비스 카테고리 목록 안에서 하나를 고른다. 결정 모델을 쓸 수 없으면 DecisionUnavailable."""
    if settings.LLM_MOCK:
        # LLM_MODE=mock: 결정 모델을 부르지 않고 목록의 첫 카테고리를 확신도 1로 고른다. 목록이 비면 해당 없음이다.
        first = categories[0].code if categories else None
        return CategoryResult(
            category_code=first,
            code=None if first else CATEGORY_UNMAPPED,
            confidence=1.0 if first else None,
            needs_review=first is None,
            probabilities={first: 1.0} if first else {},
        )
    choices = {
        c.code: f"{c.path} — {CATEGORY_NOTES[c.code]}"
        if c.code in CATEGORY_NOTES
        else c.path
        for c in categories
    }
    choices[CATEGORY_UNMAPPED] = UNMAPPED_NOTE
    data = {
        "상품명": product.name,
        "브랜드": product.brand,
        "원 사이트 카테고리": " > ".join(product.source_category_path),
    }
    similar = similar_examples(product.name, examples or [], categories)
    if similar:
        data["비슷한 상품의 정답 예시"] = similar

    answer = ask_choice(
        client or default_client(),
        DEVELOPER_PROMPT,
        data,
        Choice(instructions=INSTRUCTIONS, choices=choices),
        image_urls=product.image_urls,
    )
    if answer.refused:
        return CategoryResult(
            category_code=None,
            code=CATEGORY_UNMAPPED,
            confidence=None,
            needs_review=True,
            probabilities={},
        )
    # NaN·무한대·범위 밖 값은 자동 확정 판단(AUTO_ACCEPT)을 틀리게 하므로 응답 형식 오류로 본다(재시도 없음).
    if answer.confidence is None or not (
        math.isfinite(answer.confidence) and 0 <= answer.confidence <= 1
    ):
        raise DecisionUnavailable("결정 모델 응답 형식이 올바르지 않습니다: confidence")
    known = answer.choice in choices and answer.choice != CATEGORY_UNMAPPED
    confident = answer.confidence is not None and answer.confidence >= AUTO_ACCEPT
    return CategoryResult(
        category_code=answer.choice if known else None,
        code=None if known else CATEGORY_UNMAPPED,
        confidence=answer.confidence,
        # 선택지 밖의 값을 돌려받았으면 확신도와 상관없이 사람이 본다
        needs_review=not confident or answer.choice not in choices,
        probabilities=answer.probabilities,
    )
