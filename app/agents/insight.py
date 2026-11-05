"""인사이트 에이전트. 서버 집계와 서버 판정만 받아 8개 항목 인사이트를 JSON 객체 하나로 만든다. 도구는 주지 않는다.

출력은 구조화 출력(JSON 스키마, strict)이다. 스키마는 모양만 맞추고, 빈 문자열·빈 목록·숫자 엄격성은
Insight 모델(ADR-017)과 validate_insight가 다시 본다.
"""

import json
from pathlib import Path
from string import Template
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app import settings
from app.llm import complete_json, json_schema_format
from app.rules.banned_phrases import banned_phrases_for_prompt

PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"
# 금지 표현 목록은 검사(validate_insight)와 같은 파일에서 읽어 $banned_phrases 자리에 넣는다.
SYSTEM_PROMPT = Template(
    (PROMPT_DIR / "insight_system.md").read_text(encoding="utf-8")
).substitute(banned_phrases=banned_phrases_for_prompt())
USER_PROMPT = Template((PROMPT_DIR / "insight_user.md").read_text(encoding="utf-8"))
# 다시 만들 때만 붙이는 가장 최근 검사 실패의 사유 구역. 직전 응답 원문은 넣지 않는다.
RETRY_PROMPT = Template((PROMPT_DIR / "insight_retry.md").read_text(encoding="utf-8"))
SCHEMA_NAME = "insight"


def not_blank(text: str) -> str:
    if not text.strip():
        raise ValueError("비어 있음")
    return text


# 빈 문자열이나 공백만 있는 항목은 채우지 않은 것으로 본다(TC-AI-003).
Text = Annotated[str, AfterValidator(not_blank)]


# 숫자 자리에 문자열("15")이나 true가 오면 바꾸지 않고 실패시키려고 strict로 둔다.
class Evidence(BaseModel):
    model_config = ConfigDict(strict=True)

    metric: str  # 집계 입력의 한국어 지표 이름
    value: int | float


class Insight(BaseModel):
    """인사이트 출력. 필드 이름은 AI 서버 API 명세 예시를 따른다(정식 정의는 미정).

    필드 순서는 대시보드 시안의 표시 순서(한 줄 결론이 맨 앞)를 따른다.
    """

    model_config = ConfigDict(strict=True)

    conclusion: Text  # 한 줄 결론. 서버 판정과 어긋나지 않게 쓴다.
    summary: Text  # 반응 요약
    evidence: list[Evidence] = Field(min_length=1)  # 근거 지표
    target: Text  # 핵심 타깃
    improve: Text  # 가격 개선 방향
    limit: Text  # 표본 한계
    risk: Text  # 위험 요인
    next: list[Text] = Field(min_length=1)  # 추가 검증 사항 목록


TEXT = {"type": "string"}
# strict 구조화 출력 규칙: 모든 object에 additionalProperties false, 모든 속성 required.
# Insight·Evidence 필드와 같아야 한다(tests/test_insights.py가 어긋나면 실패한다). value의 int|float는 number다.
EVIDENCE_SCHEMA = {
    "type": "object",
    "properties": {"metric": TEXT, "value": {"type": "number"}},
    "required": ["metric", "value"],
    "additionalProperties": False,
}
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "conclusion": TEXT,
        "summary": TEXT,
        "evidence": {"type": "array", "items": EVIDENCE_SCHEMA},
        "target": TEXT,
        "improve": TEXT,
        "limit": TEXT,
        "risk": TEXT,
        "next": {"type": "array", "items": TEXT},
    },
    "required": list(Insight.model_fields),
    "additionalProperties": False,
}


def build_user_prompt(
    agent_input: dict, previous_reasons: list[str] | None = None
) -> str:
    """집계를 담은 사용자 프롬프트. previous_reasons가 있으면 <집계> 밖에 가장 최근 검사 실패의 사유 구역을 붙인다."""
    prompt = USER_PROMPT.substitute(
        metrics=json.dumps(agent_input, ensure_ascii=False, indent=2)
    )
    if previous_reasons:
        prompt += "\n" + RETRY_PROMPT.substitute(
            reasons="\n".join(f"- {reason}" for reason in previous_reasons)
        )
    return prompt


async def generate_insight(
    agent_input: dict, previous_reasons: list[str] | None = None
) -> str:
    """LLM을 한 번 불러 응답 원문(JSON 문자열)을 돌려준다. 형식 검사는 validate_insight가 한다."""
    content = await complete_json(
        settings.INSIGHT_MODEL,
        SYSTEM_PROMPT,
        build_user_prompt(agent_input, previous_reasons),
        response_format=json_schema_format(SCHEMA_NAME, RESPONSE_SCHEMA),
    )
    return content or ""
