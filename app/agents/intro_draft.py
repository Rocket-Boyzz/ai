"""상품 설명 초안 에이전트(ROC-89). 기업 입력(상품명·카테고리·판매 단위·핵심 특징·키워드)으로 소비자용 설명을 만든다.

도구는 주지 않는다. 출력은 구조화 출력(JSON 스키마, strict) `{"description": str}` 하나다.
가격·용량(price·totalAmount·amountUnit)과 기업이 이미 쓴 설명(description)은 프롬프트에 넣지 않는다(ADR 2026-11-05-intro-draft).
LLM 출력은 그대로 믿지 않고, 숫자·브랜드·부적절 내용은 validate_product_content가 검사한다. 재시도는 ROC-97에서 붙인다.
"""

from pathlib import Path
from string import Template
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, ValidationError

from app import settings
from app.agents.elements import strip_input_tags
from app.llm import complete_json, json_schema_format

PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"
SYSTEM_PROMPT = (PROMPT_DIR / "intro_draft_system.md").read_text(encoding="utf-8")
USER_PROMPT = Template((PROMPT_DIR / "intro_draft_user.md").read_text(encoding="utf-8"))
# 프롬프트 파일(intro_draft_*.md)을 바꾸면 날짜를 고친다. 노드 로그에 남는다(ai-agent-rules).
PROMPT_VERSION = "intro-draft-2026-11-05-2"
SCHEMA_NAME = "intro_draft"
SCHEMA = {
    "type": "object",
    "properties": {"description": {"type": "string"}},
    "required": ["description"],
    "additionalProperties": False,
}
NO_KEYWORDS = "없음"


def not_blank(text: str) -> str:
    if not text.strip():
        raise ValueError("비어 있음")
    return text.strip()


class DraftReply(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    description: Annotated[str, AfterValidator(not_blank)]


class IntroDraftOutputError(ValueError):
    """LLM 응답이 초안 스키마에 맞지 않음. 메시지에는 실패한 필드 위치와 오류 종류만 담는다."""


def build_user_prompt(
    name: str,
    category_name: str,
    unit_label: str,
    key_features: str,
    keywords: list[str],
) -> str:
    """기업 입력은 <입력> 밖으로 빠져나가지 못하게 입력 태그를 지운 뒤 넣는다(ADR-017)."""
    return USER_PROMPT.substitute(
        name=strip_input_tags(name),
        category_name=strip_input_tags(category_name),
        unit_label=strip_input_tags(unit_label),
        key_features=strip_input_tags(key_features),
        keywords=", ".join(strip_input_tags(k) for k in keywords) or NO_KEYWORDS,
    )


def parse_draft(content: str | None) -> str:
    try:
        return DraftReply.model_validate_json(content or "").description
    except ValidationError as exc:
        # ValidationError 메시지에는 응답 원문(input_value)이 들어가므로 위치·종류만 옮긴다.
        errors = exc.errors(include_input=False, include_url=False)
        detail = ", ".join(
            f"{'.'.join(map(str, e['loc'])) or '(root)'}:{e['type']}" for e in errors
        )
        raise IntroDraftOutputError(f"설명 초안 스키마 불일치: {detail}") from None


async def generate_draft(
    name: str,
    category_name: str,
    unit_label: str,
    key_features: str,
    keywords: list[str],
) -> str:
    """LLM을 한 번 불러 초안 본문을 돌려준다. 형식이 맞지 않으면 IntroDraftOutputError를 올린다."""
    if settings.LLM_MOCK:
        # LLM_MODE=mock: 입력된 사실만 이어 붙인 3문장. 숫자·효능·브랜드를 새로 만들지 않는다.
        return (
            f"{name}은(는) {category_name} 상품입니다. {key_features}. "
            f"{unit_label} 단위로 만나 보실 수 있습니다."
        )
    content = await complete_json(
        settings.INTRO_DRAFT_MODEL,
        SYSTEM_PROMPT,
        build_user_prompt(name, category_name, unit_label, key_features, keywords),
        json_schema_format(SCHEMA_NAME, SCHEMA),
    )
    return parse_draft(content)
