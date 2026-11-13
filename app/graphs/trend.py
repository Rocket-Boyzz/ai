"""트렌드 해석 그래프(AI 작업 2, ROC-88). 서버 계산 → 사실 목록·유의할 점 코드 → 해석 문장(LLM, 검사·재시도) → 결과 조립 순서로 실행한다.

1차 분석 그래프(app/graphs/idea_analysis.py)의 서브그래프(trend_analysis 노드)로 붙는다. 입력은 `request`
(TrendRequest 또는 그 JSON)이고 출력은 `trend` 하나다. 안쪽 칸(attempts 등)은 부모 상태와 섞이지 않는다.

규칙은 1차 분석 흐름 ADR 초안(2026-11-03) 4절을 따른다.
- 결과 틀은 고정이다. 서버가 cards(weekly·facts·trend)·facts·limits와 유의할 점 코드·label을 쓰고, LLM은 verdict·insights·
  strengths·weaknesses·actions 문장만 채운다(구조화 출력).
- ok 요소가 하나도 없으면(모두 조회 실패 등) LLM을 부르지 않고 고정 문장과 틀로 끝낸다.
- 해석이 검사(validate.py)에 실패하면 문제 목록을 붙여 LLM 칸만 다시 만든다(최초 포함 3번).
  3번 모두 실패하면 작업을 실패시키지 않고 서버 문장 틀로 같은 칸을 채운다(textSource: template).
- 금지 표현 LLM 판정(ROC-253, ai ADR 2026-11-10-banned-phrase-rule-and-llm-warn): 검사를 통과한 LLM 문장(textSource: llm)을
  한 번만 판정한다(judge_banned 노드). 서버 틀 문장(template)은 판정하지 않는다. 경고(기록)만 하고 결과는 바꾸지 않으며,
  오류·시간 초과는 건너뛴다. 판정은 결과 조립 전에 끝까지 기다리므로(동기) 작업 시간에 더해진다.
- LLM 호출 오류는 종류로 나눈다.
  - 키 오류(401·403)·잘못된 요청(400·404, 모델 이름 오류 등): 다시 해도 안 되는 설정 문제라 다시 시도하지 않고
    작업을 FAILED(AI_UNAVAILABLE)로 끝낸다. 틀 문장으로 숨기면 설정이 틀려도 아무도 알아차리지 못한다.
  - 시간 초과·한도 초과(429)·5xx·연결 오류: 시도 한 번으로 세고 다시 시도한다. 3번 모두 실패하면 서버 문장 틀로 채운다.
"""

import logging
import time
from collections.abc import Awaitable, Callable
from typing import TypedDict

import litellm
import openai
from langgraph.graph import END, START, StateGraph

from app.agents.trend import request_interpretation
from app.jobs import JobFailed
from app.llm import is_config_error
from app.tools import banned_judge
from app.trends.factlist import CAUTION_LABELS, LLM_LABEL, Analysis, analyse
from app.trends.facts import Card, build_cards, monthly_searches, searches_text
from app.trends.schemas import TrendRequest
from app.trends.sentences import (
    LIMITS,
    SOURCE,
    template_interpretation,
    trend_sentence,
)
from app.trends.text import strip_tags
from app.trends.validate import validate_reply

logger = logging.getLogger(__name__)

# 최초 포함 3번(api-convention "AI 재시도")
MAX_ATTEMPTS = 3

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


class TrendInput(TypedDict):
    # 부모 그래프는 체크포인트에 넣기 쉽게 JSON(dict)으로 넘긴다. compute_facts가 TrendRequest로 읽는다.
    request: TrendRequest | dict


class TrendResult(TypedDict):
    """작업 결과의 `trend`. 안의 필드와 순서는 ADR 초안 4절 "결과"를 따른다.

    cards, facts, interpretation, combinations, textSource, limits, source, period, attempts
    """

    trend: dict


class TrendState(TrendInput, TrendResult, total=False):
    computed: list[Card]  # 서버 계산 결과(항목별)
    analysis: Analysis  # 사실 목록·유의할 점 코드
    # LLM이 쓰는 칸. verdict, insights, strengths, weaknesses, actions
    texts: dict
    textSource: str
    attempts: int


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
    if isinstance(request, dict):
        request = TrendRequest.model_validate(request)
    cards = build_cards(request)
    analysis = analyse(request, cards)
    logger.info(
        "서버 계산 cards=%d ok=%d facts=%d cautions=%s",
        len(cards),
        sum(1 for card in cards if card.facts is not None),
        len(analysis.facts),
        ",".join(c.code for c in analysis.cautions),
    )
    return {"request": request, "computed": cards, "analysis": analysis}


def has_ok_element(state: TrendState) -> str:
    ok = any(c.facts is not None for c in state["computed"] if c.scope == "elements")
    return "interpret" if ok else "skip"


async def skip_llm(state: TrendState) -> dict:
    return {
        "texts": template_interpretation(state["analysis"], state["computed"]),
        "textSource": "template",
        "attempts": 0,
    }


async def interpret(state: TrendState) -> dict:
    request, cards, analysis = state["request"], state["computed"], state["analysis"]
    known = known_names(request)
    problems: list[str] | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            reply = await request_interpretation(request, cards, analysis, problems)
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
        validation = validate_reply(reply, analysis, known)
        if validation.passed:
            logger.info("트렌드 해석 검사 통과 attempt=%d", attempt)
            return {
                "texts": validation.output.model_dump(),
                "textSource": "llm",
                "attempts": attempt,
            }
        problems = validation.reasons
        logger.warning(
            "트렌드 해석 검사 실패 attempt=%d failedChecks=%s reasons=%d",
            attempt,
            ",".join(validation.failed_checks),
            len(validation.reasons),
        )
    logger.warning("트렌드 해석 %d번 모두 실패, 서버 문장 틀로 대신함", MAX_ATTEMPTS)
    return {
        "texts": template_interpretation(analysis, cards),
        "textSource": "template",
        "attempts": MAX_ATTEMPTS,
    }


async def judge_banned(state: TrendState) -> dict:
    """검사를 통과한 LLM 문장을 한 번 판정해 기록한다. 서버 틀 문장(template)은 LLM이 쓰지 않았으므로 건너뛴다. 상태를 바꾸지 않는다."""
    if state["textSource"] == "llm":
        await banned_judge.judge("trend", state["texts"])
    return {}


def known_names(request: TrendRequest) -> frozenset[str]:
    """이번 요청의 요소·합성어·조합·분야 이름. 영문 이름을 문장에 써도 style 검사가 막지 않게 한다."""
    names = set(request.category.path)
    for group in request.groups:
        names.add(group.category_name)
        if group.product_term:
            names.add(group.product_term)
        for item in group.items:
            names.update((item.term, item.queried_term))
            names.update(getattr(item, "tried", []))
    names.update(volume.term for volume in request.search_volume)
    return frozenset(strip_tags(name) for name in names)


async def assemble(state: TrendState) -> dict:
    request, analysis, texts = state["request"], state["analysis"], state["texts"]
    trend = {
        "cards": [card_result(card) for card in state["computed"]],
        "facts": [fact.public() for fact in analysis.facts],
        "interpretation": {
            "verdict": texts["verdict"],
            "insights": texts["insights"],
            "strengths": texts["strengths"],
            # label은 서버가 코드로 붙인다. LLM이 더 찾은 약점(code LLM)은 LLM_LABEL이다.
            "weaknesses": [
                {
                    "code": w["code"],
                    "label": CAUTION_LABELS.get(w["code"], LLM_LABEL),
                    "text": w["text"],
                    "basis": w["basis"],
                }
                for w in texts["weaknesses"]
            ],
            "actions": texts["actions"],
        },
        "combinations": [
            {"term": v.term, "monthlySearches": searches_text(searches)}
            for v in request.search_volume
            if v.kind == "combination" and (searches := monthly_searches(v)) is not None
        ],
        "textSource": state["textSource"],
        "limits": list(LIMITS),
        "source": list(SOURCE),
        "period": request.period.model_dump(mode="json", by_alias=True),
        "attempts": state["attempts"],
    }
    return {"trend": trend}


def card_result(card: Card) -> dict:
    """항목별 카드. trend는 서버가 쓴다. ok가 아니면 facts는 null, weekly는 빈 목록이고 trend는 고정 문장이다.

    weekly는 받은 주별 지수(ratio)를 기간의 주 순서대로 옮긴 값이다(값 없는 주는 null). 화면이 주별 그래프를 그린다.
    """
    base = {"groupScope": card.scope, "categoryName": card.category_name}
    if card.scope == "elements":
        return {
            **base,
            "term": card.term,
            "queriedTerm": card.queried_term,
            "type": card.type,
            "status": card.status,
            "weekly": card.weekly,
            "facts": card.facts,
            "trend": trend_sentence(card),
        }
    return {
        **base,
        "productTerm": card.product_term,
        "term": card.term,
        "queriedTerm": card.queried_term,
        "tried": card.tried,
        "status": card.status,
        "weekly": card.weekly,
        "facts": card.facts,
        "trend": trend_sentence(card),
    }


builder = StateGraph(TrendState, input_schema=TrendInput, output_schema=TrendResult)
builder.add_node("compute_facts", logged("compute_facts", compute_facts))
builder.add_node("interpret", logged("interpret", interpret))
builder.add_node("judge_banned", logged("judge_banned", judge_banned))
builder.add_node("skip_llm", logged("skip_llm", skip_llm))
builder.add_node("assemble", logged("assemble", assemble))
builder.add_edge(START, "compute_facts")
builder.add_conditional_edges(
    "compute_facts", has_ok_element, {"interpret": "interpret", "skip": "skip_llm"}
)
builder.add_edge("interpret", "judge_banned")
builder.add_edge("judge_banned", "assemble")
builder.add_edge("skip_llm", "assemble")
builder.add_edge("assemble", END)
trend_graph = builder.compile()
