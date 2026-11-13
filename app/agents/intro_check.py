"""설명 초안의 부적절 내용 검사 에이전트(ROC-89). 욕설·정치적 표현·비하·상품과 무관한 내용만 판정한다.

맛·영양·효능·과장 표현은 걸지 않는다(프롬프트에 적음, 2026-11-05 결정). 브랜드·숫자는 이 검사 몫이 아니다.
출력은 구조화 출력(JSON 스키마, strict) `{"hits": [{"type", "text"}]}`다. 도구는 주지 않는다.
"""

from pathlib import Path
from string import Template
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from app import settings
from app.agents.elements import strip_input_tags
from app.llm import complete_json, json_schema_format

PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"
SYSTEM_PROMPT = (PROMPT_DIR / "intro_check_system.md").read_text(encoding="utf-8")
USER_PROMPT = Template((PROMPT_DIR / "intro_check_user.md").read_text(encoding="utf-8"))
# 프롬프트 파일(intro_check_*.md)을 바꾸면 날짜를 고친다.
PROMPT_VERSION = "intro-check-2026-11-05"
SCHEMA_NAME = "intro_check"
HIT_TYPES = ["profanity", "political", "demeaning", "unrelated"]
SCHEMA = {
    "type": "object",
    "properties": {
        "hits": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": HIT_TYPES},
                    "text": {"type": "string"},
                },
                "required": ["type", "text"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["hits"],
    "additionalProperties": False,
}


class CheckHit(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    type: Literal["profanity", "political", "demeaning", "unrelated"]
    text: str


class CheckReply(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    hits: list[CheckHit]


class IntroCheckOutputError(ValueError):
    """LLM 응답이 검사 스키마에 맞지 않음. 메시지에는 실패한 필드 위치와 오류 종류만 담는다."""


def parse_check(content: str | None) -> list[dict]:
    try:
        reply = CheckReply.model_validate_json(content or "")
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_url=False)
        detail = ", ".join(
            f"{'.'.join(map(str, e['loc'])) or '(root)'}:{e['type']}" for e in errors
        )
        raise IntroCheckOutputError(f"문구 검사 스키마 불일치: {detail}") from None
    # 글자가 없는 hit는 걸린 표현을 보여 줄 수 없어 뺀다.
    return [h.model_dump() for h in reply.hits if h.text.strip()]


async def check_inappropriate(description: str) -> list[dict]:
    """LLM을 한 번 불러 부적절 내용 hit 목록 `[{type, text}]`을 돌려준다. 형식이 틀리면 IntroCheckOutputError."""
    if settings.LLM_MOCK:
        return []  # LLM_MODE=mock: 부적절 내용 없음. 브랜드·숫자 검사는 서버 코드라 그대로 돈다.
    content = await complete_json(
        settings.INTRO_CHECK_MODEL,
        SYSTEM_PROMPT,
        USER_PROMPT.substitute(description=strip_input_tags(description)),
        json_schema_format(SCHEMA_NAME, SCHEMA),
    )
    return parse_check(content)
