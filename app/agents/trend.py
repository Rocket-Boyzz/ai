"""트렌드 해석 에이전트(ROC-88). 서버가 만든 사실 목록에서 근거를 골라 고정 틀(verdict·insights·strengths·weaknesses·actions)을
JSON 객체 하나로 쓴다. 도구는 주지 않는다.

원래 주별·성별·연령 수치 목록은 넣지 않는다. 에이전트가 수치를 계산하지 않게 하기 위해서다(ai-agent-rules, AIR-013).
출력은 구조화 출력(JSON 스키마, strict)이다. 스키마는 요청마다 만든다: basis는 이번 사실 번호만, weaknesses[].code는
이번에 서버가 고른 코드와 LLM만 허용한다. 개수와 짝은 서버 검사(validate.py)가 다시 본다.
"""

from pathlib import Path
from string import Template

from app import settings
from app.llm import complete_json, json_schema_format
from app.trends.factlist import LLM, Analysis
from app.trends.facts import Card
from app.trends.schemas import TrendRequest
from app.trends.text import strip_tags
from app.trends.validate import ACTION_KINDS, BANNED_PHRASES, HEALTH_PHRASES

PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"
SCHEMA_NAME = "trend_interpretation"


def quoted(phrases: tuple[str, ...]) -> str:
    return ", ".join(f'"{phrase}"' for phrase in phrases)


# 금지 낱말은 검사 코드와 같은 목록을 넣는다(목록이 두 곳에 따로 있으면 어긋난다).
SYSTEM_PROMPT = Template(
    (PROMPT_DIR / "trend_system.md").read_text(encoding="utf-8")
).substitute(
    banned_phrases=quoted(BANNED_PHRASES),
    health_phrases=quoted(HEALTH_PHRASES),
)
USER_PROMPT = Template((PROMPT_DIR / "trend_user.md").read_text(encoding="utf-8"))

POLARITY_LABELS = {"positive": "긍정", "negative": "부정", "neutral": "중립"}
TYPE_LABELS = {
    "product": "상품 종류",
    "ingredient": "재료",
    "form": "형태",
    "unknown": "낱말",
}
SINGLE_ELEMENT_NOTE = "요소가 1개라 요소끼리 비교하는 사실은 없다."
NO_COMPOUND_NOTE = "합성어 확인은 없다(재료·형태 요소가 없다)."
NO_CAUTIONS = "- 없음"


def build_user_prompt(
    request: TrendRequest,
    cards: list[Card],
    analysis: Analysis,
    problems: list[str] | None = None,
) -> str:
    """사실 목록과 서버 유의점을 담은 사용자 프롬프트. problems가 있으면 이전 출력의 문제 목록을 붙인다."""
    elements = [c for c in cards if c.scope == "elements"]
    notes = []
    if len(elements) == 1:
        notes.append(SINGLE_ELEMENT_NOTE)
    if not any(c.scope == "compound" for c in cards):
        notes.append(NO_COMPOUND_NOTE)
    prompt = USER_PROMPT.substitute(
        one_liner=strip_tags(request.one_liner),
        category=" > ".join(strip_tags(name) for name in request.category.path),
        start_date=request.period.start_date.isoformat(),
        end_date=request.period.end_date.isoformat(),
        elements=", ".join(
            f"{strip_tags(c.term)}({TYPE_LABELS[c.type]})" for c in elements
        ),
        insight_count=analysis.insight_count,
        notes="\n".join(notes),
        facts="\n".join(
            f"{f.id} [{POLARITY_LABELS[f.polarity]}] {f.text}" for f in analysis.facts
        ),
        cautions="\n".join(
            f"- {c.code}: 대상 {c.target} / 이 약점의 근거에 {c.fact_id}를 넣는다"
            for c in analysis.cautions
        )
        or NO_CAUTIONS,
    )
    if problems:
        prompt += (
            "\n\n<이전 출력의 문제>\n"
            + "\n".join(f"- {strip_tags(p)}" for p in problems)
            + "\n</이전 출력의 문제>\n위 문제를 모두 고쳐 다시 쓴다."
        )
    return prompt


def object_schema(properties: dict) -> dict:
    """strict 구조화 출력 규칙: 모든 속성이 required이고 additionalProperties는 false다."""
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def build_response_schema(fact_ids: list[str], codes: list[str]) -> dict:
    """요청마다 만드는 출력 스키마. basis는 이번 사실 번호만, code는 이번 코드와 LLM만 허용한다.

    개수(insights 3개 등)는 공급사 strict 모드가 지원하는 범위가 모델마다 달라 스키마에 넣지 않고 서버 검사가 본다.
    사실이 하나도 없으면 enum이 비므로 LLM을 부르지 않는다(그래프가 막는다).
    """
    text = {"type": "string"}
    basis = {"type": "array", "items": {"type": "string", "enum": fact_ids}}
    return object_schema(
        {
            "verdict": text,
            "insights": {
                "type": "array",
                "items": object_schema({"title": text, "body": text, "basis": basis}),
            },
            "strengths": {
                "type": "array",
                "items": object_schema({"text": text, "basis": basis}),
            },
            "weaknesses": {
                "type": "array",
                "items": object_schema(
                    {
                        "text": text,
                        "code": {"type": "string", "enum": [*codes, LLM]},
                        "basis": basis,
                    }
                ),
            },
            "actions": {
                "type": "array",
                "items": object_schema(
                    {
                        "kind": {"type": "string", "enum": list(ACTION_KINDS)},
                        "text": text,
                        "basis": basis,
                    }
                ),
            },
        }
    )


async def request_interpretation(
    request: TrendRequest,
    cards: list[Card],
    analysis: Analysis,
    problems: list[str] | None = None,
) -> str:
    """LLM을 한 번 불러 응답 본문(JSON 문자열)을 돌려준다. 검사는 그래프가 한다."""
    schema = build_response_schema([f.id for f in analysis.facts], analysis.codes)
    # "none"이면 생각 정도를 보내지 않아 모델 기본값을 쓴다.
    level = settings.TREND_REASONING_EFFORT
    effort = {"reasoning_effort": level} if level and level != "none" else {}
    content = await complete_json(
        settings.TREND_MODEL,
        SYSTEM_PROMPT,
        build_user_prompt(request, cards, analysis, problems),
        response_format=json_schema_format(SCHEMA_NAME, schema),
        **effort,
    )
    return content or ""
