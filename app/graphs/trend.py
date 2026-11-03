"""트렌드 해석 그래프(AI 작업 2, ROC-88). 서버 계산 → 해석 문장(LLM, 검사·재시도) → 결과 조립 순서로 실행한다.

규칙은 1차 분석 흐름 ADR 초안(2026-11-03) 4절을 따른다.
- ok 항목이 하나도 없으면(모두 조회 실패 등) LLM을 부르지 않고 고정 문장으로 끝낸다.
- 해석이 검사(schema·numbers·direction·style·bannedPhrases)에 실패하면 문장만 다시 만든다(최초 포함 3번).
  3번 모두 실패하면 작업을 실패시키지 않고 서버 문장 틀로 채운다(summarySource: template).
"""

import logging
import time
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from openai import APIError

from app.agents.trend import prompt_key, request_interpretation
from app.trends.facts import ItemFacts, build_facts, monthly_searches, to_decimal
from app.trends.schemas import SearchVolume, TrendRequest
from app.trends.sentences import (
    LIMITS,
    SOURCE,
    fixed_summary,
    no_result_overview,
    template_overview,
    template_summary,
)
from app.trends.validate import ItemRule, validate_reply

logger = logging.getLogger(__name__)

# 최초 포함 3번(api-convention "AI 재시도")
MAX_ATTEMPTS = 3


class TrendOutput(TypedDict):
    """작업 결과(result). 필드와 순서는 ADR 초안 4절 "결과"를 따른다."""

    interpretations: list[dict]
    combinations: list[dict]
    overview: str
    limits: list[str]
    source: list[str]
    period: dict
    attempts: int


class TrendState(TrendOutput, total=False):
    request: TrendRequest
    items: list[ItemFacts]
    summaries: dict[int, str]  # items의 위치 → ok 항목 해석
    summary_source: str


Node = Callable[[TrendState], Awaitable[dict]]


def logged(name: str, node: Node) -> Node:
    """노드 시작·종료·성공 여부와 처리 시간만 남긴다. 한 줄 소개·프롬프트·LLM 응답 원문은 남기지 않는다."""

    async def run(state: TrendState) -> dict:
        started = time.perf_counter()
        logger.info("노드 시작 graph=trend node=%s", name)
        ok = False
        try:
            result = await node(state)
            ok = True
            return result
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "노드 종료 graph=trend node=%s ok=%s elapsedMs=%.0f",
                name,
                ok,
                elapsed_ms,
            )

    return run


async def compute_facts(state: TrendState) -> dict:
    items = build_facts(state["request"])
    logger.info(
        "서버 계산 items=%d ok=%d",
        len(items),
        sum(1 for item in items if item.facts is not None),
    )
    return {"items": items}


def has_ok_item(state: TrendState) -> str:
    return "interpret" if any(i.facts is not None for i in state["items"]) else "skip"


async def skip_llm(state: TrendState) -> dict:
    return {
        "summaries": {},
        "summary_source": "template",
        "overview": no_result_overview(state["items"]),
        "attempts": 0,
    }


async def interpret(state: TrendState) -> dict:
    request, items = state["request"], state["items"]
    ok_items = {index: i for index, i in enumerate(items) if i.facts is not None}
    rules = [item_rule(request, item) for item in ok_items.values()]
    overview_allowed = allowed_numbers(request, items)
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            reply = await request_interpretation(request, items)
        except APIError as exc:
            # LLM 호출 오류(시간 초과, 한도 초과 등)도 시도 한 번으로 센다. 메시지는 남기지 않고 종류만 남긴다.
            # LiteLLM의 호출 오류는 모두 openai.APIError를 상속한다(openai는 LiteLLM 의존성).
            # 그 밖의 예외는 코드 오류이므로 잡지 않는다(작업이 FAILED가 된다).
            logger.warning(
                "트렌드 해석 LLM 오류 attempt=%d error=%s", attempt, type(exc).__name__
            )
            continue
        validation = validate_reply(reply, rules, overview_allowed)
        if validation.passed:
            logger.info("트렌드 해석 검사 통과 attempt=%d", attempt)
            by_key = validation.summaries
            return {
                "summaries": {
                    index: by_key[prompt_key(item)] for index, item in ok_items.items()
                },
                "summary_source": "llm",
                "overview": validation.output.overview,
                "attempts": attempt,
            }
        logger.warning(
            "트렌드 해석 검사 실패 attempt=%d failedChecks=%s reasons=%d",
            attempt,
            ",".join(validation.failed_checks),
            len(validation.reasons),
        )
    logger.warning("트렌드 해석 %d번 모두 실패, 서버 문장 틀로 대신함", MAX_ATTEMPTS)
    return {
        "summaries": {
            index: template_summary(item) for index, item in ok_items.items()
        },
        "summary_source": "template",
        "overview": template_overview(items),
        "attempts": MAX_ATTEMPTS,
    }


def item_rule(request: TrendRequest, item: ItemFacts) -> ItemRule:
    """항목 해석의 검사 기준. 수치는 그 항목의 서버 계산값과 그 항목의 검색 수만 허용한다."""
    volumes = [
        v for v in request.search_volume if v.kind == "element" and v.term == item.term
    ]
    allowed = numbers_in(item.facts) | numbers_in(volumes)
    scope, term = prompt_key(item)
    return ItemRule(scope, term, item.facts["direction"], frozenset(allowed))


def allowed_numbers(request: TrendRequest, items: list[ItemFacts]) -> set[Decimal]:
    """전체 요약에 쓸 수 있는 수치: 모든 항목의 서버 계산값과 그 요청의 검색 수(조합 합계 포함)."""
    return numbers_in([item.facts for item in items]) | numbers_in(
        request.search_volume
    )


def numbers_in(value: object) -> set[Decimal]:
    """facts·검색 수에 들어 있는 수치를 모은다. 문자열("< 10", 날짜)과 bool은 수치로 보지 않는다."""
    if isinstance(value, bool):
        return set()
    if isinstance(value, int | float):
        return {to_decimal(value)}
    if isinstance(value, dict):
        return set().union(*map(numbers_in, value.values()))
    if isinstance(value, list):
        return set().union(*map(numbers_in, value))
    if isinstance(value, SearchVolume):
        return numbers_in(
            [value.monthly_pc, value.monthly_mobile, monthly_searches(value)]
        )
    return set()


async def assemble(state: TrendState) -> dict:
    request = state["request"]
    interpretations = [
        {
            "term": item.term,
            "groupScope": item.group_scope,
            "status": item.status,
            "facts": item.facts,
            "summary": state["summaries"][index]
            if item.facts is not None
            else fixed_summary(item.status),
            "summarySource": state["summary_source"]
            if item.facts is not None
            else "fixed",
        }
        for index, item in enumerate(state["items"])
    ]
    combinations = [
        {"term": v.term, "monthlySearches": monthly_searches(v)}
        for v in request.search_volume
        if v.kind == "combination"
    ]
    return {
        "interpretations": interpretations,
        "combinations": combinations,
        "limits": list(LIMITS),
        "source": list(SOURCE),
        "period": request.period.model_dump(mode="json", by_alias=True),
    }


builder = StateGraph(TrendState, output_schema=TrendOutput)
builder.add_node("compute_facts", logged("compute_facts", compute_facts))
builder.add_node("interpret", logged("interpret", interpret))
builder.add_node("skip_llm", logged("skip_llm", skip_llm))
builder.add_node("assemble", logged("assemble", assemble))
builder.add_edge(START, "compute_facts")
builder.add_conditional_edges(
    "compute_facts", has_ok_item, {"interpret": "interpret", "skip": "skip_llm"}
)
builder.add_edge("interpret", "assemble")
builder.add_edge("skip_llm", "assemble")
builder.add_edge("assemble", END)
trend_graph = builder.compile()
