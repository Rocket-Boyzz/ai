"""트렌드 해석 에이전트(ROC-88). 서버 계산값만 받아 ok 항목별 해석과 전체 요약을 JSON 객체 하나로 쓴다. 도구는 주지 않는다.

원래 주별·성별·연령 수치 목록은 넣지 않는다. 에이전트가 수치를 계산하지 않게 하기 위해서다(ai-agent-rules, AIR-013).
facts는 필드 이름 대신 한국어 이름으로 넣는다. 영어 필드 이름을 주면 문장에 그대로 섞여 나왔다(gpt-5-mini 실측).
"""

import json
import re
import unicodedata
from pathlib import Path
from string import Template

from app import settings
from app.llm import complete_json
from app.trends.facts import ItemFacts
from app.trends.schemas import TrendRequest

PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"
SYSTEM_PROMPT = (PROMPT_DIR / "trend_system.md").read_text(encoding="utf-8")
USER_PROMPT = Template((PROMPT_DIR / "trend_user.md").read_text(encoding="utf-8"))
# 프롬프트가 쓰는 태그. 입력 값에 이 태그가 있으면 태그 밖으로 지시를 넣을 수 있다(ADR-017).
PROMPT_TAG = re.compile(r"<\s*/?\s*(?:입력|자료)\s*>")

# facts 필드의 한국어 이름. 순서도 이대로 넣는다.
FACT_LABELS = {
    "weeksWithData": "값이 있는 주 수",
    "average": "기간 평균 지수",
    "direction": "최근 4주 추이",
    "changePct": "최근 4주 변화율(%)",
    "prevAvg": "이전 4주 평균 지수",
    "lastAvg": "최근 4주 평균 지수",
    "peakPeriod": "지수가 가장 높은 주",
    "peakRatio": "가장 높은 주의 지수",
    "genderShare": "성별 클릭 비중(%)",
    "ageShare": "연령별 클릭 비중(%)",
    "ageTop": "비중이 큰 연령",
    "rankInGroup": "그룹 안 평균 지수 순위",
    "monthlySearches": "월 검색 수(PC+모바일)",
}
DIRECTION_LABELS = {
    "up": "상승",
    "down": "하락",
    "flat": "비슷함",
    "undetermined": "값이 있는 주가 적어 판단하지 않음",
}
STATUS_LABELS = {"no_data": "분석 데이터 없음", "failed": "조회 실패"}


def strip_tags(text: str) -> str:
    """NFC로 맞춘 뒤 프롬프트 태그를 더 바뀌지 않을 때까지 지운다(<</입력>/입력> 같은 중첩도 지운다)."""
    text = unicodedata.normalize("NFC", text)
    while True:
        stripped = PROMPT_TAG.sub("", text)
        if stripped == text:
            return text
        text = stripped


def prompt_key(item: ItemFacts) -> tuple[str, str]:
    """프롬프트와 LLM 응답에서 항목을 가리키는 키. 같은 term이 두 그룹에 있을 수 있어 그룹 범위를 함께 쓴다."""
    return (item.group_scope, strip_tags(item.term))


def labeled_facts(facts: dict) -> dict:
    """facts를 한국어 이름으로 바꾼다. 값이 없는(null) 항목은 넣지 않는다."""
    labeled = {}
    for name, label in FACT_LABELS.items():
        value = facts.get(name)
        if value is None:
            continue
        labeled[label] = DIRECTION_LABELS[value] if name == "direction" else value
    return labeled


def build_agent_input(items: list[ItemFacts]) -> list[dict]:
    """그룹별로 ok 항목의 facts와, 따로 안내할 항목(값 없음·조회 실패)의 이름·상태만 묶는다."""
    groups: dict[tuple[str, str], dict] = {}
    for item in items:
        group = groups.setdefault(
            (item.group_scope, item.category_name),
            {
                "groupScope": item.group_scope,
                "분야": strip_tags(item.category_name),
                "항목": [],
                "값 없음·조회 실패": [],
            },
        )
        term = strip_tags(item.term)
        if item.facts is None:
            group["값 없음·조회 실패"].append(
                {"term": term, "상태": STATUS_LABELS[item.status]}
            )
        else:
            group["항목"].append({"term": term, "facts": labeled_facts(item.facts)})
    return list(groups.values())


def build_user_prompt(request: TrendRequest, items: list[ItemFacts]) -> str:
    return USER_PROMPT.substitute(
        one_liner=strip_tags(request.one_liner),
        category=" > ".join(strip_tags(name) for name in request.category.path),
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
