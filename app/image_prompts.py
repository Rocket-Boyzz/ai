"""대표 이미지 생성 프롬프트·버전·스타일 표. 서비스(ROC-302, app/agents/image_draft.py)와 시드 이미지 생성
스크립트(ROC-305, seed/idea_products/generate_images.py)가 같은 값을 쓰도록 한 곳에 둔다.

- 프롬프트 파일(app/prompts/image_draft_{package,combo}.md)은 실제 생성으로 검증된 버전이다. 바꾸면 PROMPT_VERSIONS의 날짜를 고친다.
  결과 `promptVersion`과 시드 manifest가 이 값을 그대로 쓴다. 값에 스타일(package·combo)이 들어 있다.
- 자리표시자는 $name·$category_name·$key_features·$keywords다. 값은 부르는 쪽이 프롬프트 태그를 지운 뒤 넣는다(app/prompt_tags.py).
"""

from pathlib import Path
from string import Template

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"
# 배경 참고 이미지(회색 콘크리트, 768×768)
BACKGROUND_NAME = "image_draft_background.png"
BACKGROUND_PATH = PROMPT_DIR / BACKGROUND_NAME

# 프롬프트 파일(image_draft_*.md)을 바꾸면 날짜를 고친다.
PROMPT_VERSIONS = {
    "package": "image-package-2026-11-12-1",
    "combo": "image-combo-2026-11-12-1",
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
