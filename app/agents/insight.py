"""인사이트 에이전트. 서버 집계와 서버 판정만 받아 8개 항목과 차트 표시 여부(charts)를 담은 인사이트를 JSON 객체 하나로 만든다. 도구는 주지 않는다.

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
from app.prompt_tags import strip_prompt_tags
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
    # 강조 별표만 있는 항목("****")도 화면에서는 빈 칸이다(ADR-061 결정 3).
    if not text.replace("**", "").strip():
        raise ValueError("비어 있음")
    return text


# 빈 문자열이나 공백만 있는 항목은 채우지 않은 것으로 본다(TC-AI-003).
Text = Annotated[str, AfterValidator(not_blank)]


# 숫자 자리에 문자열("15")이나 true가 오면 바꾸지 않고 실패시키려고 strict로 둔다.
class Evidence(BaseModel):
    model_config = ConfigDict(strict=True)

    metric: str  # 집계 입력의 한국어 지표 이름
    value: int | float


class Charts(BaseModel):
    """항목별 차트 표시 여부(공통 ADR-061). 키 5개 모두 필수, 다른 키 금지, boolean만 받는다. 차트 데이터는 넣지 않는다."""

    model_config = ConfigDict(strict=True, extra="forbid")

    summary: bool
    target: bool
    improve: bool
    risk: bool
    limit: bool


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
    charts: Charts  # 항목별 차트 표시 여부


TEXT = {"type": "string"}
# strict 구조화 출력 규칙: 모든 object에 additionalProperties false, 모든 속성 required.
# Insight·Evidence 필드와 같아야 한다(tests/test_insights.py가 어긋나면 실패한다). value의 int|float는 number다.
EVIDENCE_SCHEMA = {
    "type": "object",
    "properties": {"metric": TEXT, "value": {"type": "number"}},
    "required": ["metric", "value"],
    "additionalProperties": False,
}
CHARTS_SCHEMA = {
    "type": "object",
    "properties": {name: {"type": "boolean"} for name in Charts.model_fields},
    "required": list(Charts.model_fields),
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
        "charts": CHARTS_SCHEMA,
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
            reasons="\n".join(
                f"- {strip_prompt_tags(reason)}" for reason in previous_reasons
            )
        )
    return prompt


# backend 집계 지표 이름이 바뀌면 같이 고친다(qa TC-FLOW-001이 이 지표를 찾는다).
# mock이 근거로 쓰는 지표. 입력에 있으면 이 순서로 넣고, 하나도 없으면 첫 지표를 쓴다.
MOCK_EVIDENCE_METRICS = ("가상 구매 전환율(%)", "고유 조회자 수")
MOCK_CONCLUSIONS = {
    "insufficient": "표본이 부족해 판정을 보류하며, 더 모은 뒤 다시 확인합니다.",
    "preliminary": "예비 결과이며, 추가 검증 뒤에 판단합니다.",
}
MOCK_CONCLUSION = "집계 기간의 반응을 정리했으며, 출시 판단은 추가 검증 뒤에 합니다."


# 차트 표시 기준(공통 ADR-061): 그 항목의 판정 카드가 없거나 아래 값이면 차트가 판단 근거가 되지 않아 false다.
CHART_OFF_CODES = {
    "target": ("insufficient", "none"),
    "improve": ("insufficient",),
    "risk": ("insufficient", "not_comparable"),
}


def mock_charts(cards: dict) -> dict:
    """summary·limit은 늘 true. target·improve·risk는 해당 카드(target·price·trend)가 없거나 판정 보류 계열이면 false."""
    return {
        "summary": True,
        "target": cards.get("target") not in (None, *CHART_OFF_CODES["target"]),
        "improve": cards.get("price") not in (None, *CHART_OFF_CODES["improve"]),
        "risk": cards.get("trend") not in (None, *CHART_OFF_CODES["risk"]),
        "limit": True,
    }


def mock_insight(agent_input: dict) -> str:
    """LLM_MODE=mock 응답. 근거 지표는 입력 집계의 이름·값을 그대로 쓰고, 문장은 숫자·고객군·가격 말 없는 중립 문장이다.

    결론만 표본 판정(sample 카드, 소표본이면 판정 보류)에 맞춘다. 나머지 문장은 validate_insight의 어느 판정과도 겹치지 않는다.
    """
    metrics = agent_input["metrics"]
    names = [name for name in MOCK_EVIDENCE_METRICS if name in metrics] or list(
        metrics
    )[:1]
    cards = {
        c.get("key"): (c.get("judgement") or {}).get("code")
        for c in agent_input.get("judgements", [])
    }
    sample = (
        "insufficient"
        if agent_input.get("smallSample") is True
        else cards.get("sample")
    )
    return json.dumps(
        {
            "conclusion": MOCK_CONCLUSIONS.get(sample, MOCK_CONCLUSION),
            "summary": "집계 기간의 가상 쇼핑몰 반응을 서버 집계 지표로 정리했습니다.",
            "evidence": [{"metric": n, "value": metrics[n]} for n in names],
            "target": "서버 판정에 핵심 타깃 후보가 있으면 그 범위 안에서 확인합니다.",
            "improve": "반응 지표를 먼저 확인한 뒤 개선 방향을 정합니다.",
            "limit": "이 결과는 가상 쇼핑몰의 집계 기간 반응에 한정됩니다.",
            "risk": "집계 기간이 짧으면 해석이 달라질 수 있습니다.",
            "next": ["기간을 늘려 같은 지표를 다시 확인합니다."],
            "charts": mock_charts(cards),
        },
        ensure_ascii=False,
    )


async def generate_insight(
    agent_input: dict, previous_reasons: list[str] | None = None
) -> str:
    """LLM을 한 번 불러 응답 원문(JSON 문자열)을 돌려준다. 형식 검사는 validate_insight가 한다."""
    if settings.LLM_MOCK:
        return mock_insight(agent_input)
    content = await complete_json(
        settings.INSIGHT_MODEL,
        SYSTEM_PROMPT,
        build_user_prompt(agent_input, previous_reasons),
        response_format=json_schema_format(SCHEMA_NAME, RESPONSE_SCHEMA),
    )
    return content or ""
