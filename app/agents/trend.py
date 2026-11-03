"""트렌드 해석 에이전트(ROC-88). 서버 계산값만 받아 고정 틀(headline·signals·cautions·nextChecks·notes)의 문장을 JSON 객체 하나로 쓴다.
도구는 주지 않는다.

원래 주별·성별·연령 수치 목록은 넣지 않는다. 에이전트가 수치를 계산하지 않게 하기 위해서다(ai-agent-rules, AIR-013).
facts는 필드 이름 대신 한국어 이름으로 넣는다. 영어 필드 이름을 주면 문장에 그대로 섞여 나왔다(gpt-5-mini 실측).
출력은 구조화 출력(JSON 스키마, strict)이다. 스키마는 요청마다 만든다: cautions[].code는 이번에 서버가 고른 코드와 EXTRA만,
notes[].id는 ok 항목에 서버가 붙인 번호만 허용한다. 개수와 짝은 서버 검증(validate.py)이 다시 본다.
"""

import json
import re
import unicodedata
from pathlib import Path
from string import Template

from app import settings
from app.llm import complete_json, json_schema_format
from app.trends.cautions import EXTRA, ServerCaution, needs_extra
from app.trends.facts import MIN_ITEMS_FOR_RANK, ItemFacts
from app.trends.schemas import TrendRequest
from app.trends.validate import BANNED_PHRASES, OVERVIEW_BANNED_PHRASES

PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"
SCHEMA_NAME = "trend_interpretation"


def quoted(phrases: tuple[str, ...]) -> str:
    return ", ".join(f'"{phrase}"' for phrase in phrases)


# 금지 표현은 검사 코드와 같은 목록을 넣는다(목록이 두 곳에 따로 있으면 어긋난다).
SYSTEM_PROMPT = Template(
    (PROMPT_DIR / "trend_system.md").read_text(encoding="utf-8")
).substitute(
    banned_phrases=quoted(BANNED_PHRASES),
    overview_banned_phrases=quoted(OVERVIEW_BANNED_PHRASES),
)
USER_PROMPT = Template((PROMPT_DIR / "trend_user.md").read_text(encoding="utf-8"))
# 프롬프트가 쓰는 태그. 입력 값에 이 태그가 있으면 태그 밖으로 지시를 넣을 수 있다(ADR-017).
PROMPT_TAG = re.compile(r"<\s*/?\s*(?:입력|자료)\s*>")

# 에이전트에 넘기는 facts 필드의 한국어 이름. 순서도 이대로 넣는다.
# note가 쓰는 값(성별 쏠림, 비중이 큰 연령)과 추이 방향·관심 적음 표시만 넘기고, 같은 그룹 안 순위는 자연어 위치(build_agent_input)로 넘긴다.
# 평균·최고 주·이전/최근 평균·값이 있는 주 수·변화율·연령별 전체 비중·항목별 월 검색 수는 넘기지 않는다.
# 있으면 note가 값을 이것저것 나열했다(실측). 변화율은 서버가 trend 문장에 쓰고, 월 검색 수는 화면이 따로 보여 준다.
# 검증의 허용 수치(validate)는 이 목록과 상관없이 facts 전체로 만든다.
FACT_LABELS = {
    "direction": "최근 4주 추이",
    "lowInterest": "관심이 적음",
    "genderShare": "성별 클릭 비중(%)",
    "ageTop": "비중이 큰 연령",
}
# 같은 그룹 안 순위는 숫자 대신 서버가 만든 자연어 위치로 넘긴다("순위가 1입니다" 같은 이름표 문장을 막는다).
POSITION_LABEL = "같은 분야 안 관심"
COMPARE_LABEL = "비교"
POSITION_HIGHEST = "가장 큼"
POSITION_LOWEST = "가장 작음"
POSITION_MIDDLE = "중간"
POSITION_SIMILAR = "같은 분야 요소들과 비슷함"  # 모두 동점일 때
# 조합 월 검색 수(종합 근거·유의할 점 코드)의 한국어 이름. 항목 facts에는 넣지 않는다.
SEARCHES_LABEL = "월 검색 수(PC+모바일)"
DIRECTION_LABELS = {
    "up": "상승",
    "down": "하락",
    "flat": "비슷함",
    "undetermined": "값이 있는 주가 적어 판단하지 않음",
}
STATUS_LABELS = {"no_data": "분석 데이터 없음", "failed": "조회 실패"}
SINGLE_ITEM_NOTE = "이 그룹에는 항목이 하나뿐이라 다른 요소와 비교하지 않는다."
# 종합 근거(facts.overview_evidence)의 한국어 이름
EVIDENCE_LABELS = {
    "up": "관심이 오르는 요소",
    "down": "관심이 내리는 요소",
    "flat": "관심이 비슷한 요소",
    "sharedAgeTop": "비중이 큰 연령이 겹치는 요소",
    "lowInterest": "관심이 적은 요소",
    "combinations": "조합 월 검색 수",
}
# EXTRA 개수 안내(서버 코드가 없으면 1개 필수)
EXTRA_REQUIRED = "정확히 1개"
EXTRA_OPTIONAL = "0개 또는 1개"


def strip_tags(text: str) -> str:
    """NFC로 맞춘 뒤 프롬프트 태그를 더 바뀌지 않을 때까지 지운다(<</입력>/입력> 같은 중첩도 지운다)."""
    text = unicodedata.normalize("NFC", text)
    while True:
        stripped = PROMPT_TAG.sub("", text)
        if stripped == text:
            return text
        text = stripped


def labeled_facts(facts: dict) -> dict:
    """facts를 한국어 이름으로 바꾼다. 값이 없는(null) 항목과 관심 적음이 아닌 표시(false)는 넣지 않는다."""
    labeled = {}
    for name, label in FACT_LABELS.items():
        value = facts.get(name)
        if value is None or value is False:
            continue
        labeled[label] = DIRECTION_LABELS[value] if name == "direction" else value
    return labeled


def build_agent_input(items: list[ItemFacts], ids: dict[int, str]) -> list[dict]:
    """그룹별로 ok 항목의 id·facts와, 따로 안내할 항목(값 없음·조회 실패)의 이름·상태만 묶는다."""
    groups: dict[tuple[str, str], dict] = {}
    for index, item in enumerate(items):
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
            group["항목"].append(
                {
                    "id": ids[index],
                    "term": term,
                    "facts": labeled_facts(item.facts),
                    "_rank": item.facts["rankInGroup"],
                }
            )
    for group in groups.values():
        if len(group["항목"]) < MIN_ITEMS_FOR_RANK:
            for row in group["항목"]:
                row.pop("_rank")
            group["비교"] = SINGLE_ITEM_NOTE
        else:
            add_positions(group["항목"])
    return list(groups.values())


def add_positions(rows: list[dict]) -> None:
    """같은 그룹 ok 항목이 둘 이상일 때 순위를 자연어 위치("가장 큼"·"가장 작음"·"중간")와 비교 상대로 바꿔 넣는다.

    같은 순위(동점) 항목은 같은 위치다. 위치는 서로 다른 순위의 차례로 정한다(1·1·3이면 가장 큼·가장 큼·가장 작음).
    비교는 순위가 다른 상대에게만 한다: 가장 큰 쪽은 바로 아래 순위 요소보다 큼, 그 밖은 바로 위 순위 요소보다 작음.
    동점끼리는 비교하지 않는다. 모두 동점이면 위치와 비교 없이 비슷하다고만 넘긴다.
    """
    tiers: dict[int, list[dict]] = {}
    for row in sorted(rows, key=lambda row: row["_rank"]):
        tiers.setdefault(row["_rank"], []).append(row)
    for row in rows:
        row.pop("_rank")
    ordered = list(tiers.values())
    if len(ordered) == 1:
        for row in ordered[0]:
            row["facts"][POSITION_LABEL] = POSITION_SIMILAR
        return
    last = len(ordered) - 1
    for index, tier in enumerate(ordered):
        if index == 0:
            position, other, word = POSITION_HIGHEST, ordered[1][0], "큼"
        else:
            position = POSITION_LOWEST if index == last else POSITION_MIDDLE
            other, word = ordered[index - 1][0], "작음"
        for row in tier:
            row["facts"][POSITION_LABEL] = position
            row["facts"][COMPARE_LABEL] = f"{other['term']}보다 {word}"


def labeled_evidence(evidence: dict) -> dict:
    """종합 근거를 한국어 이름으로 바꾼다. term은 태그를 지운다."""

    def terms(values: list[str]) -> list[str]:
        return [strip_tags(term) for term in values]

    return {
        EVIDENCE_LABELS["up"]: terms(evidence["up"]),
        EVIDENCE_LABELS["down"]: terms(evidence["down"]),
        EVIDENCE_LABELS["flat"]: terms(evidence["flat"]),
        EVIDENCE_LABELS["sharedAgeTop"]: [
            {"연령": shared["age"], "요소": terms(shared["terms"])}
            for shared in evidence["sharedAgeTop"]
        ],
        EVIDENCE_LABELS["lowInterest"]: terms(evidence["lowInterest"]),
        EVIDENCE_LABELS["combinations"]: [
            {
                "조합": strip_tags(combination["term"]),
                SEARCHES_LABEL: combination["monthlySearches"],
            }
            for combination in evidence["combinations"]
        ],
    }


def labeled_cautions(cautions: list[ServerCaution]) -> list[dict]:
    """서버가 고른 유의할 점 코드와 해당 요소. LLM은 코드마다 문장 하나를 쓴다."""

    def targets(caution: ServerCaution) -> list:
        if caution.pairs:
            # 문장 틀("□□ 분야 데이터가 부족해 △△ 분야 기준으로 보았으며, …")을 쓰기 쉬운 형태로 넘긴다.
            return [
                f"{strip_tags(requested)} 분야 데이터가 부족해 {strip_tags(queried)} 분야 기준으로 봄"
                for requested, queried in caution.pairs
            ]
        if caution.searches:
            return [
                {
                    "조합": strip_tags(term),
                    SEARCHES_LABEL: searches,
                }
                for term, searches in caution.searches
            ]
        return [strip_tags(term) for term in caution.terms]

    return [{"code": c.code, "이름": c.label, "대상": targets(c)} for c in cautions]


def build_user_prompt(
    request: TrendRequest,
    items: list[ItemFacts],
    evidence: dict,
    ids: dict[int, str],
    cautions: list[ServerCaution],
) -> str:
    data = {
        "그룹": build_agent_input(items, ids),
        "종합 근거": labeled_evidence(evidence),
        "유의할 점 코드": labeled_cautions(cautions),
        "EXTRA 개수": EXTRA_REQUIRED if needs_extra(cautions) else EXTRA_OPTIONAL,
    }
    return USER_PROMPT.substitute(
        one_liner=strip_tags(request.one_liner),
        category=" > ".join(strip_tags(name) for name in request.category.path),
        start_date=request.period.start_date.isoformat(),
        end_date=request.period.end_date.isoformat(),
        facts=json.dumps(data, ensure_ascii=False, indent=2),
    )


def object_schema(properties: dict) -> dict:
    """strict 구조화 출력 규칙: 모든 속성이 required이고 additionalProperties는 false다."""
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def build_response_schema(ids: list[str], codes: list[str]) -> dict:
    """요청마다 만드는 출력 스키마. code는 이번에 고른 코드와 EXTRA만, id는 ok 항목 번호만 허용한다.

    개수(signals 1~3 등)는 공급사 strict 모드가 지원하는 범위가 모델마다 달라 스키마에 넣지 않고 서버 검증이 본다.
    """
    sentences = {"type": "array", "items": {"type": "string"}}
    return object_schema(
        {
            "headline": {"type": "string"},
            "signals": sentences,
            "cautions": {
                "type": "array",
                "items": object_schema(
                    {
                        "code": {"type": "string", "enum": [*codes, EXTRA]},
                        "text": {"type": "string"},
                    }
                ),
            },
            "nextChecks": sentences,
            "notes": {
                "type": "array",
                "items": object_schema(
                    {
                        "id": {"type": "string", "enum": ids},
                        "text": {"type": "string"},
                    }
                ),
            },
        }
    )


async def request_interpretation(
    request: TrendRequest,
    items: list[ItemFacts],
    evidence: dict,
    ids: dict[int, str],
    cautions: list[ServerCaution],
) -> str:
    """LLM을 한 번 불러 응답 본문(JSON 문자열)을 돌려준다. 검사는 그래프가 한다."""
    schema = build_response_schema(
        list(ids.values()), [caution.code for caution in cautions]
    )
    content = await complete_json(
        settings.TREND_MODEL,
        SYSTEM_PROMPT,
        build_user_prompt(request, items, evidence, ids, cautions),
        response_format=json_schema_format(SCHEMA_NAME, schema),
    )
    return content or ""
