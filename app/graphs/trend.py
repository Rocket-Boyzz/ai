"""트렌드 해석 그래프(AI 작업 2, ROC-88). 서버 계산 → 유의할 점 코드 → 해석 문장(LLM, 검사·재시도) → 결과 조립 순서로 실행한다.

규칙은 1차 분석 흐름 ADR 초안(2026-11-03) 4절을 따른다.
- 결과 틀은 고정이다. 서버가 trend·caution·limits와 유의할 점 코드·label을 쓰고, LLM은 headline·signals·
  유의할 점 문장(cautions[].text)·nextChecks·항목 note만 채운다(구조화 출력).
- ok 항목이 하나도 없으면(모두 조회 실패 등) LLM을 부르지 않고 고정 문장과 틀로 끝낸다.
- 해석이 검사(validate.py)에 실패하면 LLM 칸만 다시 만든다(최초 포함 3번).
  3번 모두 실패하면 작업을 실패시키지 않고 서버 문장 틀로 같은 칸을 채운다(textSource: template).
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

from app.agents.trend import request_interpretation, strip_tags
from app.jobs import JobFailed
from app.trends.cautions import (
    CAUTION_LABELS,
    EXTRA,
    ServerCaution,
    assign_ids,
    caution_targets,
    server_cautions,
)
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
    fixed_trend,
    item_caution,
    template_texts,
    trend_sentence,
)
from app.trends.validate import ItemRule, ReplyRules, validate_reply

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
    안내 문장(notice)을 담는다. interpretations[].groupScope·categoryName으로 연결한다.
    """

    interpretations: list[dict]
    groups: list[dict]
    combinations: list[dict]
    overview: dict
    textSource: str
    limits: list[str]
    source: list[str]
    period: dict
    attempts: int


class TrendState(TrendOutput, total=False):
    request: TrendRequest
    items: list[ItemFacts]
    evidence: dict  # 종합 근거(facts.overview_evidence)
    ids: dict[int, str]  # ok 항목 위치 → id(e1, p1 …)
    cautions: list[ServerCaution]  # 서버가 고른 유의할 점 코드
    # 칸마다 쓴 문장. headline, signals, cautions(코드 → 문장), nextChecks, notes(항목 위치 → 문장)
    texts: dict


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
    cautions = server_cautions(items, request)
    logger.info(
        "서버 계산 items=%d ok=%d cautions=%s",
        len(items),
        sum(1 for item in items if item.facts is not None),
        ",".join(c.code for c in cautions),
    )
    return {
        "items": items,
        "evidence": overview_evidence(items, request),
        "ids": assign_ids(items),
        "cautions": cautions,
    }


def has_ok_item(state: TrendState) -> str:
    return "interpret" if any(i.facts is not None for i in state["items"]) else "skip"


async def skip_llm(state: TrendState) -> dict:
    return {
        "texts": template_texts(state["items"], state["evidence"], state["cautions"]),
        "textSource": "template",
        "attempts": 0,
    }


async def interpret(state: TrendState) -> dict:
    request, items, evidence = state["request"], state["items"], state["evidence"]
    ids, cautions = state["ids"], state["cautions"]
    rules = reply_rules(request, items, ids, evidence, cautions)
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            reply = await request_interpretation(
                request, items, evidence, ids, cautions
            )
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
        validation = validate_reply(reply, rules)
        if validation.passed:
            logger.info("트렌드 해석 검사 통과 attempt=%d", attempt)
            output = validation.output
            return {
                "texts": {
                    "headline": output.headline,
                    "signals": output.signals,
                    "cautions": validation.cautions,
                    "nextChecks": output.next_checks,
                    "notes": {
                        index: validation.notes[item_id]
                        for index, item_id in ids.items()
                    },
                },
                "textSource": "llm",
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
        "texts": template_texts(items, evidence, cautions),
        "textSource": "template",
        "attempts": MAX_ATTEMPTS,
    }


def reply_rules(
    request: TrendRequest,
    items: list[ItemFacts],
    ids: dict[int, str],
    evidence: dict,
    cautions: list[ServerCaution],
) -> ReplyRules:
    """응답 검사 기준. note는 그 항목의 서버 계산값만, 종합 칸은 종합 근거의 값만 인용할 수 있다."""
    return ReplyRules(
        items=tuple(item_rule(items[index], item_id) for index, item_id in ids.items()),
        cautions=tuple(c.code for c in cautions),
        # 종합 칸은 종합 근거만 인용한다(항목별 변화율·지수는 종합 근거에 없다).
        overview_allowed=frozenset(numbers_in(evidence)),
        overview_directions=overview_directions(evidence),
        other_terms=frozenset(strip_tags(item.term) for item in items),
        # 유의할 점 문장이 말해야 하는 이름(태그를 지운 값. 프롬프트에 넣은 이름과 같다)
        caution_targets={
            code: tuple(strip_tags(name) for name in names)
            for code, names in caution_targets(cautions).items()
        },
        known_names=request_names(request, items),
    )


def request_names(request: TrendRequest, items: list[ItemFacts]) -> frozenset[str]:
    """이번 요청의 요소·조합·분야·카테고리 이름. 영문 이름을 문장에 써도 style이 막지 않게 한다."""
    names = {item.term for item in items}
    names.update(volume.term for volume in request.search_volume)
    names.update(request.category.path)
    for group in request.groups:
        names.add(group.category_name)
        if group.requested_category_name:
            names.add(group.requested_category_name)
    return frozenset(strip_tags(name) for name in names)


def overview_directions(evidence: dict) -> dict[str, str]:
    """종합 근거의 term(프롬프트에 넣은 태그 지운 이름) → 추이 방향.

    같은 이름이 두 그룹에서 다른 방향이면 종합 칸에서 어느 쪽인지 알 수 없으므로 검사하지 않는다.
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


def item_rule(item: ItemFacts, item_id: str) -> ItemRule:
    """항목 note의 검사 기준. 수치는 그 항목의 서버 계산값(월 검색 수 합계 포함)만 허용한다."""
    facts = item.facts
    requested = item.requested_category_name
    return ItemRule(
        item_id,
        strip_tags(item.term),
        facts["direction"],
        frozenset(numbers_in(facts)),
        comparable=facts["rankInGroup"] is not None,
        requested_category=strip_tags(requested) if requested else None,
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
    request, texts = state["request"], state["texts"]
    interpretations = [
        {
            "term": item.term,
            "groupScope": item.group_scope,
            # groups[]와 이어지는 키. 같은 scope의 product 그룹이 분야별로 여러 개일 수 있다.
            "categoryName": item.category_name,
            "status": item.status,
            "facts": item.facts,
            # trend·caution은 서버가 쓴다. no_data·failed는 고정 문장을 trend에 쓰고 note·caution은 null이다.
            "trend": trend_sentence(item)
            if item.facts is not None
            else fixed_trend(item.status),
            "note": texts["notes"][index] if item.facts is not None else None,
            "caution": item_caution(item),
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
        "overview": overview_result(state["cautions"], texts),
        "limits": list(LIMITS),
        "source": list(SOURCE),
        "period": request.period.model_dump(mode="json", by_alias=True),
    }


def overview_result(cautions: list[ServerCaution], texts: dict) -> dict:
    """종합 칸. 유의할 점은 서버 코드 순서(표) 뒤에 EXTRA를 붙이고, label은 서버가 코드로 붙인다."""
    codes = [c.code for c in cautions]
    if EXTRA in texts["cautions"]:
        codes.append(EXTRA)
    return {
        "headline": texts["headline"],
        "signals": list(texts["signals"]),
        "cautions": [
            {
                "code": code,
                "label": CAUTION_LABELS[code],
                "text": texts["cautions"][code],
            }
            for code in codes
        ],
        "nextChecks": list(texts["nextChecks"]),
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
