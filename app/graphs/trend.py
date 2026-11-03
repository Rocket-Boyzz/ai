"""트렌드 해석 그래프(AI 작업 2, ROC-88). 서버 계산 → 해석 문장(LLM, 검사·재시도) → 결과 조립 순서로 실행한다.

규칙은 1차 분석 흐름 ADR 초안(2026-11-03) 4절을 따른다.
- ok 항목이 하나도 없으면(모두 조회 실패 등) LLM을 부르지 않고 고정 문장으로 끝낸다.
- 해석이 검사(validate.py)에 실패하면 문장만 다시 만든다(최초 포함 3번).
  3번 모두 실패하면 작업을 실패시키지 않고 서버 문장 틀로 채운다(summarySource: template).
- LLM 호출 오류는 종류로 나눈다.
  - 키 오류(401·403)·잘못된 요청(400·404, 모델 이름 오류 등): 다시 해도 안 되는 설정 문제라 다시 시도하지 않고
    작업을 FAILED(AI_UNAVAILABLE)로 끝낸다. 틀 문장으로 숨기면 설정이 틀려도 아무도 알아차리지 못한다.
  - 시간 초과·한도 초과(429)·5xx·연결 오류: 시도 한 번으로 세고 다시 시도한다. 3번 모두 실패하면 서버 문장 틀로 채운다.
"""

import logging
import time
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import TypedDict

import litellm
import openai
from langgraph.graph import END, START, StateGraph

from app.agents.trend import prompt_key, request_interpretation, strip_tags
from app.jobs import JobFailed
from app.trends.facts import (
    ItemFacts,
    build_facts,
    monthly_searches,
    overview_evidence,
    searches_number,
    to_decimal,
)
from app.trends.schemas import TrendRequest
from app.trends.sentences import (
    LIMITS,
    SOURCE,
    category_notice,
    fixed_summary,
    no_result_overview,
    template_overview,
    template_summary,
)
from app.trends.validate import ItemRule, validate_reply

logger = logging.getLogger(__name__)

# 최초 포함 3번(api-convention "AI 재시도")
MAX_ATTEMPTS = 3

# 다시 시도해도 같은 결과인 LLM 호출 오류(키·권한·요청·모델 이름). 하위 클래스(문맥 길이 초과 등)도 포함된다.
CONFIG_ERRORS = (
    litellm.AuthenticationError,
    litellm.PermissionDeniedError,
    litellm.BadRequestError,
    litellm.NotFoundError,
)
# 공급자에 따라 위 클래스 대신 상태 코드만 붙은 APIError로 올 때가 있어 상태 코드로도 본다.
CONFIG_ERROR_STATUS = frozenset({400, 401, 403, 404})
# 다시 시도할 LLM 호출 오류. 마지막 openai.APIError는 그 밖의 LLM API 오류(422, 응답 형식 오류 등)를 받는다.
# LiteLLM 예외는 모두 openai 예외를 상속한다(Timeout은 openai.APITimeoutError라 litellm.APIError가 아니다).
LLM_ERRORS = (
    litellm.Timeout,
    litellm.RateLimitError,
    litellm.InternalServerError,
    litellm.ServiceUnavailableError,
    litellm.BadGatewayError,
    litellm.APIConnectionError,
    openai.APIError,
)


class TrendOutput(TypedDict):
    """작업 결과(result). 필드와 순서는 ADR 초안 4절 "결과"를 따른다.

    groups는 ADR 결과 예시에 없던 필드다. 그룹(분야)마다 실제 조회한 분야와, 상위 카테고리로 올라갔을 때의
    안내 문장(notice)을 담는다. interpretations[].groupScope로 연결한다.
    """

    interpretations: list[dict]
    groups: list[dict]
    combinations: list[dict]
    overview: str
    limits: list[str]
    source: list[str]
    period: dict
    attempts: int


class TrendState(TrendOutput, total=False):
    request: TrendRequest
    items: list[ItemFacts]
    evidence: dict  # 종합 근거(facts.overview_evidence)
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
    request = state["request"]
    items = build_facts(request)
    logger.info(
        "서버 계산 items=%d ok=%d",
        len(items),
        sum(1 for item in items if item.facts is not None),
    )
    return {"items": items, "evidence": overview_evidence(items, request)}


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
    request, items, evidence = state["request"], state["items"], state["evidence"]
    ok_items = {index: i for index, i in enumerate(items) if i.facts is not None}
    rules = [item_rule(item) for item in ok_items.values()]
    # 종합 문단은 종합 근거만 인용한다(항목별 변화율·지수는 종합 근거에 없다).
    overview_allowed = numbers_in(evidence)
    directions = overview_directions(evidence)
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            reply = await request_interpretation(request, items, evidence)
        except LLM_ERRORS as exc:
            # 메시지에 키 일부나 요청 원문이 섞일 수 있어 종류만 남긴다.
            # 그 밖의 예외는 코드 오류이므로 잡지 않는다(작업이 INTERNAL_ERROR로 FAILED가 된다).
            if is_config_error(exc):
                logger.warning(
                    "트렌드 해석 LLM 설정 오류, 다시 시도하지 않음 attempt=%d error=%s",
                    attempt,
                    type(exc).__name__,
                )
                raise JobFailed(
                    "AI_UNAVAILABLE",
                    "AI 호출 오류로 트렌드를 해석하지 못했습니다.",
                    {"attempts": attempt},
                ) from None
            logger.warning(
                "트렌드 해석 LLM 오류 attempt=%d error=%s", attempt, type(exc).__name__
            )
            continue
        validation = validate_reply(reply, rules, overview_allowed, directions)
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
        "overview": template_overview(evidence),
        "attempts": MAX_ATTEMPTS,
    }


def overview_directions(evidence: dict) -> dict[str, str]:
    """종합 근거의 term(프롬프트에 넣은 태그 지운 이름) → 추이 방향.

    같은 이름이 두 그룹에서 다른 방향이면 종합 문단에서 어느 쪽인지 알 수 없으므로 검사하지 않는다.
    """
    directions: dict[str, str] = {}
    conflicts = set()
    for direction in ("up", "down", "flat"):
        for term in map(strip_tags, evidence[direction]):
            if directions.setdefault(term, direction) != direction:
                conflicts.add(term)
    return {t: d for t, d in directions.items() if t not in conflicts}


def is_config_error(exc: Exception) -> bool:
    return isinstance(exc, CONFIG_ERRORS) or (
        getattr(exc, "status_code", None) in CONFIG_ERROR_STATUS
    )


def item_rule(item: ItemFacts) -> ItemRule:
    """항목 해석의 검사 기준. 수치는 그 항목의 서버 계산값(월 검색 수 합계 포함)만 허용한다."""
    scope, category, term = prompt_key(item)
    facts = item.facts
    return ItemRule(
        scope,
        term,
        facts["direction"],
        frozenset(numbers_in(facts)),
        low_interest=facts["lowInterest"],
        comparable=facts["rankInGroup"] is not None,
        requested_category=item.requested_category_name,
        category_name=category,
    )


def numbers_in(value: object) -> set[Decimal]:
    """facts·종합 근거에 들어 있는 수치를 모은다.

    월 검색 수 표기("175회 이상")는 그 숫자를 넣는다. 그 밖의 문자열(날짜, 연령, term)과 bool은 수치로 보지 않는다.
    """
    if isinstance(value, bool):
        return set()
    if isinstance(value, int | float):
        return {to_decimal(value)}
    if isinstance(value, str):
        number = searches_number(value)
        return {number} if number is not None else set()
    if isinstance(value, dict):
        return set().union(*map(numbers_in, value.values()))
    if isinstance(value, list):
        return set().union(*map(numbers_in, value))
    return set()


async def assemble(state: TrendState) -> dict:
    request = state["request"]
    interpretations = [
        {
            "term": item.term,
            "groupScope": item.group_scope,
            # groups[]와 이어지는 키. 같은 scope의 product 그룹이 분야별로 여러 개일 수 있다.
            "categoryName": item.category_name,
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
    groups = [
        {
            "groupScope": group.scope,
            "categoryName": group.category_name,
            "requestedCategoryName": group.requested_category_name,
            "notice": category_notice(
                group.requested_category_name, group.category_name
            ),
        }
        for group in request.groups
    ]
    combinations = [
        {"term": v.term, "monthlySearches": monthly_searches(v)}
        for v in request.search_volume
        if v.kind == "combination"
    ]
    return {
        "interpretations": interpretations,
        "groups": groups,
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
