"""생성 이미지 검사 에이전트(ROC-302). 비전 LLM이 이미지를 보고 브랜드 흔적·제목 밖 글자·제목 불일치·소품·(combo만) 음식 불일치를 판정한다.

검사는 경고만 한다(ai ADR 2026-11-12-product-image-generation 결정 2). warn이어도 다시 만들지 않고, 호출 실패·형식 오류는
작업을 실패시키지 않고 `unchecked`로 돌려준다. 도구는 주지 않는다. 출력은 구조화 출력(JSON 스키마, strict)이다.
이미지는 data URL로 보내고, LangSmith 입력과 로그에는 본문을 남기지 않는다(app/llm.py).
"""

import logging
from pathlib import Path
from string import Template

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app import settings
from app.llm import complete_json, is_config_error, json_schema_format
from app.prompt_tags import strip_prompt_tags as strip_input_tags

logger = logging.getLogger(__name__)

PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"
# 서비스용 검사 프롬프트다. 시드 이미지 생성(ROC-305)의 image_check_system.md와는 별개 파일이다.
SYSTEM_TEMPLATE = Template(
    (PROMPT_DIR / "image_draft_check_system.md").read_text(encoding="utf-8")
)
USER_PROMPT = Template(
    (PROMPT_DIR / "image_draft_check_user.md").read_text(encoding="utf-8")
)
# 프롬프트 파일(image_draft_check_*.md)을 바꾸면 날짜를 고친다. 로그에 남는다(ai-agent-rules).
PROMPT_VERSION = "image-draft-check-2026-11-12-1"
# 음식 판정(dish_ok)은 combo(조리된 음식 앞 + 패키지 뒤)에서만 묻는다. package는 항상 true로 적게 한다.
DISH_RULES = {
    "combo": "앞쪽에 조리된 음식이 있고, 그 음식이 `<입력>`의 상품 종류·상품명과 맞는 음식인가. 아니면 false다.",
    "package": "이 스타일(package)에서는 판정하지 않는다. 항상 true로 적는다.",
}
DISH_WORDS = {"combo": "·음식", "package": ""}
SCHEMA_NAME = "image_check"
SCHEMA = {
    "type": "object",
    "properties": {
        # 글자를 먼저 적게 해 판정이 읽은 글자에 근거하게 한다(원본 검사 프롬프트와 같다).
        "text_found": {"type": "string"},
        "title_exact": {"type": "boolean"},
        "extra_text": {"type": "boolean"},
        "brand_trace": {"type": "boolean"},
        "dish_ok": {"type": "boolean"},
        "props_found": {"type": "boolean"},
        "problems": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "text_found",
        "title_exact",
        "extra_text",
        "brand_trace",
        "dish_ok",
        "props_found",
        "problems",
    ],
    "additionalProperties": False,
}
# 검사 결과 이유(reasons)의 순서. 결과에는 이 순서로 걸린 것만 담는다.
REASON_ORDER = (
    "brand_trace",
    "extra_text",
    "title_mismatch",
    "props",
    "dish_mismatch",
)


class CheckReply(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    text_found: str
    title_exact: bool
    extra_text: bool
    brand_trace: bool
    dish_ok: bool
    props_found: bool
    # 선택. 걸린 문제의 설명이라 결과에는 싣지 않는다(기록용).
    problems: list[str] = Field(default_factory=list)


class ImageCheckOutputError(ValueError):
    """LLM 응답이 검사 스키마에 맞지 않음. 메시지에는 실패한 필드 위치와 오류 종류만 담는다."""


def parse_check(content: str | None) -> CheckReply:
    try:
        return CheckReply.model_validate_json(content or "")
    except ValidationError as exc:
        # ValidationError 메시지에는 응답 원문(input_value)이 들어가므로 위치·종류만 옮긴다.
        errors = exc.errors(include_input=False, include_url=False)
        detail = ", ".join(
            f"{'.'.join(map(str, e['loc'])) or '(root)'}:{e['type']}" for e in errors
        )
        raise ImageCheckOutputError(f"이미지 검사 스키마 불일치: {detail}") from None


def system_prompt(style: str) -> str:
    """스타일별 검사 지시. 서버가 정한 문장만 들어가고 기업 입력은 들어가지 않는다."""
    return SYSTEM_TEMPLATE.substitute(
        style=style, dish_rule=DISH_RULES[style], dish_word=DISH_WORDS[style]
    )


def reasons_of(reply: CheckReply, style: str) -> list[str]:
    """판정 항목을 결과 이유로 옮긴다: brand_trace→brand_trace, extra_text→extra_text, !title_exact→title_mismatch,
    props_found→props, combo에서 !dish_ok→dish_mismatch. package에서는 dish_ok를 무시한다."""
    hit = {
        "brand_trace": reply.brand_trace,
        "extra_text": reply.extra_text,
        "title_mismatch": not reply.title_exact,
        "props": reply.props_found,
        "dish_mismatch": style == "combo" and not reply.dish_ok,
    }
    return [reason for reason in REASON_ORDER if hit[reason]]


def check_result(reasons: list[str]) -> dict:
    """걸린 이유가 하나라도 있으면 warn, 없으면 pass."""
    return {"result": "warn" if reasons else "pass", "reasons": reasons}


def unchecked() -> dict:
    return {"result": "unchecked", "reasons": []}


async def check_image(
    name: str, category_name: str, style: str, webp_base64: str
) -> dict:
    """생성 이미지(WebP base64)를 한 번 검사해 `{result, reasons}`를 돌려준다. 어떤 실패에도 예외를 올리지 않는다.

    호출 오류·시간 초과·출력 형식 오류·예산 기록 같은 내부 오류는 unchecked다(검사는 작업 결과를 막지 않는다).
    """
    if settings.LLM_MOCK:
        return check_result([])  # LLM_MODE=mock: 이미지 검사 LLM을 부르지 않는다.
    try:
        content = await complete_json(
            settings.IMAGE_CHECK_MODEL,
            system_prompt(style),
            USER_PROMPT.substitute(
                name=strip_input_tags(name),
                category_name=strip_input_tags(category_name),
            ),
            json_schema_format(SCHEMA_NAME, SCHEMA),
            image_data_url=f"data:image/webp;base64,{webp_base64}",
        )
        reply = parse_check(content)
    except ImageCheckOutputError as exc:
        logger.warning("이미지 검사 출력 형식 오류 %s", exc)
        return unchecked()
    except Exception as exc:  # noqa: BLE001  검사는 경고만 하므로 어떤 실패도 이미지 결과를 막지 않는다
        # LLM 오류 메시지에는 요청 원문(이미지 포함)이 섞일 수 있어 종류만 남긴다.
        logger.warning(
            "이미지 검사 실패 config=%s error=%s",
            is_config_error(exc),
            type(exc).__name__,
        )
        return unchecked()
    result = check_result(reasons_of(reply, style))
    logger.info(
        "이미지 검사 result=%s reasons=%s problems=%d",
        result["result"],
        ",".join(result["reasons"]) or "-",
        len(reply.problems),
    )
    return result
