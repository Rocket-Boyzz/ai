"""인사이트 에이전트. 서버 집계와 서버 판정만 받아 8개 항목 인사이트를 JSON 객체 하나로 만든다. 도구는 주지 않는다."""

import json
from pathlib import Path
from string import Template

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app import settings
from app.llm import complete_json

PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"
SYSTEM_PROMPT = (PROMPT_DIR / "insight_system.md").read_text(encoding="utf-8")
USER_PROMPT = Template((PROMPT_DIR / "insight_user.md").read_text(encoding="utf-8"))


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

    conclusion: str  # 한 줄 결론. 서버 판정과 어긋나지 않게 쓴다.
    summary: str  # 반응 요약
    evidence: list[Evidence]  # 근거 지표
    target: str  # 핵심 타깃
    improve: str  # 가격 개선 방향
    limit: str  # 표본 한계
    risk: str  # 위험 요인
    next: list[str] = Field(min_length=1)  # 추가 검증 사항 목록


def build_user_prompt(agent_input: dict) -> str:
    return USER_PROMPT.substitute(
        metrics=json.dumps(agent_input, ensure_ascii=False, indent=2)
    )


class InsightOutputError(ValueError):
    """LLM 응답이 Insight 스키마에 맞지 않음. 메시지에는 실패한 필드 위치와 오류 종류만 담는다."""


async def generate_insight(agent_input: dict) -> Insight:
    """LLM을 한 번 불러 응답을 Insight로 파싱한다. 파싱에 실패하면 InsightOutputError를 올린다."""
    content = await complete_json(
        settings.INSIGHT_MODEL, SYSTEM_PROMPT, build_user_prompt(agent_input)
    )
    try:
        return Insight.model_validate_json(content or "")
    except ValidationError as exc:
        # ValidationError 메시지에는 응답 원문(input_value)이 들어가 로그에 남으므로 위치·종류만 옮긴다.
        errors = exc.errors(include_input=False, include_url=False)
        detail = ", ".join(
            f"{'.'.join(map(str, e['loc'])) or '(root)'}:{e['type']}" for e in errors
        )
        raise InsightOutputError(f"인사이트 출력 스키마 불일치: {detail}") from None
