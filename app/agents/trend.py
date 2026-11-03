"""트렌드 해석 에이전트(ROC-88). 서버 계산값만 받아 ok 항목별 해석과 전체 요약을 JSON 객체 하나로 쓴다. 도구는 주지 않는다.

원래 주별·성별·연령 수치 목록은 넣지 않는다. 에이전트가 수치를 계산하지 않게 하기 위해서다(ai-agent-rules, AIR-013).
"""

import json
from pathlib import Path
from string import Template

from app import settings
from app.llm import complete_json
from app.trends.facts import ItemFacts
from app.trends.schemas import TrendRequest

PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"
SYSTEM_PROMPT = (PROMPT_DIR / "trend_system.md").read_text(encoding="utf-8")
USER_PROMPT = Template((PROMPT_DIR / "trend_user.md").read_text(encoding="utf-8"))
INPUT_CLOSE_TAG = "</입력>"


def build_agent_input(items: list[ItemFacts]) -> list[dict]:
    """그룹별로 ok 항목의 facts와, 따로 안내할 항목(값 없음·조회 실패)의 이름·상태만 묶는다."""
    groups: dict[tuple[str, str], dict] = {}
    for item in items:
        group = groups.setdefault(
            (item.group_scope, item.category_name),
            {
                "groupScope": item.group_scope,
                "분야": item.category_name,
                "항목": [],
                "값 없음·조회 실패": [],
            },
        )
        if item.facts is None:
            group["값 없음·조회 실패"].append(
                {"term": item.term, "status": item.status}
            )
        else:
            group["항목"].append({"term": item.term, "facts": item.facts})
    return list(groups.values())


def build_user_prompt(request: TrendRequest, items: list[ItemFacts]) -> str:
    # 한 줄 소개에 닫는 태그가 있으면 태그 밖으로 지시를 넣을 수 있으므로 지운다(ADR-017).
    one_liner = request.one_liner.replace(INPUT_CLOSE_TAG, "")
    return USER_PROMPT.substitute(
        one_liner=one_liner,
        category=" > ".join(request.category.path),
        start_date=request.period.start_date.isoformat(),
        end_date=request.period.end_date.isoformat(),
        facts=json.dumps(
            {"그룹": build_agent_input(items)}, ensure_ascii=False, indent=2
        ),
    )


async def request_interpretation(request: TrendRequest, items: list[ItemFacts]) -> str:
    """LLM을 한 번 불러 응답 본문(JSON 문자열)을 돌려준다. 검사는 그래프가 한다."""
    content = await complete_json(
        settings.TREND_MODEL, SYSTEM_PROMPT, build_user_prompt(request, items)
    )
    return content or ""
