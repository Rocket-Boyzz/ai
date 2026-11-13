"""대표 이미지 생성 프롬프트·버전·스타일·세부 카테고리별 포장 형태 표. 서비스(ROC-302, app/agents/image_draft.py)와 시드
이미지 생성 스크립트(ROC-305, seed/idea_products/generate_images.py)가 같은 값을 쓰도록 한 곳에 둔다.

- 프롬프트 파일(app/prompts/image_draft_{package,combo}.md)은 사용자가 예시 이미지로 확인한 문구다(ai ADR
  2026-11-12-image-generation-prompt-and-no-check). 바꾸면 PROMPT_VERSIONS의 날짜를 고친다.
  결과 `promptVersion`과 시드 manifest가 이 값을 그대로 쓴다. 값에 스타일(package·combo)이 들어 있다.
- 자리표시자는 $name·$category_name·$key_features·$keywords·$package_form(둘 다)·$tableware(combo만)다.
  앞의 넷은 기업 입력이라 프롬프트 태그를 지운 뒤 넣고(app/prompt_tags.py), 뒤의 둘은 서버가 세부 카테고리 이름으로
  PACKAGE_FORMS 표에서 고른다(기업 입력 칸을 늘리지 않는다).
"""

from pathlib import Path
from string import Template
from typing import NamedTuple

from app.prompt_tags import strip_prompt_tags

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"
# 배경 참고 이미지(회색 콘크리트, 768×768)
BACKGROUND_NAME = "image_draft_background.png"
BACKGROUND_PATH = PROMPT_DIR / BACKGROUND_NAME

# 프롬프트 파일(image_draft_*.md)을 바꾸면 끝의 번호(같은 날 -1, -2 …)나 날짜를 고친다.
PROMPT_VERSIONS = {
    "package": "image-package-2026-11-13-1",
    "combo": "image-combo-2026-11-13-1",
}
TEMPLATES = {
    style: Template(
        (PROMPT_DIR / f"image_draft_{style}.md").read_text(encoding="utf-8")
    )
    for style in PROMPT_VERSIONS
}
NO_KEYWORDS = "없음"

# 중분류(depth 2) 네이버 카테고리 코드 → 스타일(ai ADR 2026-11-12-product-image-generation 결정 2). 표에 없는 코드는 package다.
COMBO_MID_CODES = {"50014240", "50000026"}  # 밀키트, 냉동/간편조리식품
DEFAULT_STYLE = "package"


def style_of(mid_category_code: str) -> str:
    return "combo" if mid_category_code.strip() in COMBO_MID_CODES else DEFAULT_STYLE


DEFAULT_PACKAGE_FORM = (
    "the package form most common for this product type in Korean supermarkets"
)
DEFAULT_TABLEWARE = "tableware that suits this dish"


class Serving(NamedTuple):
    """세부 카테고리 하나의 포장 형태와 접시류. tableware가 None이면 DEFAULT_TABLEWARE를 쓴다(package 스타일은 쓰지 않는다)."""

    package_form: str
    tableware: str | None = None


# 세부 카테고리(depth 3) 이름 → 포장 형태·접시류. 이름은 backend V12__category_seed.sql의 depth 3 43개와 같다
# (tests/test_image_drafts.py가 모두 들어 있는지 본다). 문구는 실제 생성 결과를 보며 다듬는다.
# package 스타일(라면·스낵·아이스크림)은 접시류를 쓰지 않아 비운다. combo 스타일(냉동/간편조리식품·밀키트)은 모두 채운다.
PACKAGE_FORMS: dict[str, Serving] = {
    # 냉동/간편조리식품(combo)
    "피자": Serving("a square cardboard pizza box", "a round plate"),
    "핫도그": Serving("a resealable frozen food pouch", "a plate"),
    "햄버거": Serving("a rectangular frozen food box", "a plate"),
    "만두/딤섬": Serving("a resealable frozen food pouch", "a round plate"),
    "샐러드": Serving(
        "a clear plastic salad container with a lid", "a shallow salad bowl"
    ),
    "어묵": Serving("a flat vacuum-sealed pack", "a shallow bowl"),
    "튀김류": Serving("a resealable frozen food pouch", "a plate"),
    "도시락": Serving(
        "a rectangular microwavable lunch box tray with a film lid",
        "a compartment lunch box tray",
    ),
    "떡볶이": Serving("a rectangular tray pack with a film lid", "a shallow bowl"),
    "카레/짜장": Serving("a flat retort pouch", "a plate of steamed rice"),
    "함박/미트볼": Serving("a resealable frozen food pouch", "a plate"),
    "맛살/게살": Serving("a flat vacuum-sealed pack", "a plate"),
    "누룽지": Serving("a clear pillow-shaped bag", "a small bowl"),
    "스프": Serving("a small retort pouch", "a small soup bowl"),
    "죽": Serving("a single-serving porridge pouch", "a small porridge bowl"),
    "라이스페이퍼": Serving("a flat resealable bag", "a round plate"),
    "묵": Serving("a rectangular plastic tub with a film lid", "a shallow bowl"),
    "동그랑땡/완자": Serving("a resealable frozen food pouch", "a plate"),
    "기타냉동/간편조리식품": Serving(DEFAULT_PACKAGE_FORM, DEFAULT_TABLEWARE),
    # 스낵/과자(package)
    "일반스낵": Serving("a pillow-shaped foil snack bag"),
    "파이/케익": Serving("a box of individually wrapped pies"),
    "쿠키/비스킷": Serving("a rectangular paper box"),
    "과자/쿠키세트": Serving("a rectangular gift-set box of assorted snacks"),
    "팝콘/강냉이류": Serving("a large pillow-shaped snack bag"),
    "기타과자": Serving(DEFAULT_PACKAGE_FORM),
    "가공안주류": Serving("a resealable foil pouch"),
    "그래놀라": Serving("a stand-up resealable pouch"),
    "시리얼바": Serving("a box of individually wrapped bars"),
    "단백질바": Serving("a box of individually wrapped bars"),
    "후레이크": Serving("a tall cereal box"),
    "기타시리얼": Serving(DEFAULT_PACKAGE_FORM),
    # 라면/면류(package)
    "봉지라면": Serving("a single-serving ramen pouch"),
    "컵라면": Serving("a paper cup with a peel-off lid"),
    # 밀키트(combo)
    "밥/죽": Serving("a rectangular meal-kit box", "a deep bowl"),
    "찌개/국": Serving(
        "a rectangular meal-kit box", "a wide shallow hot-pot (jeongol pot)"
    ),
    "면/파스타": Serving("a rectangular meal-kit box", "a wide pasta plate"),
    "구이": Serving("a rectangular meal-kit box", "a flat plate"),
    "볶음/튀김": Serving("a rectangular meal-kit box", "a plate"),
    "조림/찜": Serving("a rectangular meal-kit box", "a wide shallow bowl"),
    "간식/디저트": Serving("a rectangular meal-kit box", "a small plate"),
    "세트요리": Serving("a large rectangular meal-kit box", "a large serving platter"),
    # 아이스크림/빙수(package)
    "아이스크림": Serving("a round pint tub with a lid"),
    "빙수/기타재료": Serving("a small plastic cup with a dome lid"),
}


def serving_of(category_name: str) -> Serving:
    """세부 카테고리 이름의 포장 형태·접시류. 표에 없는 이름은 기본 문구로 채운다."""
    found = PACKAGE_FORMS.get(category_name.strip())
    package_form = found.package_form if found else DEFAULT_PACKAGE_FORM
    tableware = (found.tableware if found else None) or DEFAULT_TABLEWARE
    return Serving(package_form, tableware)


def build_prompt(
    style: str,
    name: str,
    category_name: str,
    key_features: str,
    keywords: list[str],
) -> str:
    """스타일 프롬프트의 자리표시자를 채운다. 서비스와 시드 스크립트가 같이 쓴다.

    기업 입력은 <입력> 밖으로 빠져나가지 못하게 입력 태그를 지운 뒤 넣는다(ADR-017). 가격·용량·설명은 받지 않는다.
    포장 형태·접시류는 태그를 지운 세부 카테고리 이름으로 표에서 찾는다.
    """
    category = strip_prompt_tags(category_name)
    serving = serving_of(category)
    return TEMPLATES[style].substitute(
        name=strip_prompt_tags(name),
        category_name=category,
        key_features=strip_prompt_tags(key_features),
        keywords=", ".join(strip_prompt_tags(k) for k in keywords) or NO_KEYWORDS,
        package_form=serving.package_form,
        tableware=serving.tableware,
    )
