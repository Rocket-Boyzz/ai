"""등록 후 인사이트 그래프. 집계 조회(get_aggregated_metrics) → 인사이트 에이전트 → 검사(validate_insight) 순서로 실행한다.

검사는 schema·numbers(ROC-93)만 있고, bannedPhrases·smallSample은 ROC-95에서 더한다.
재시도(ROC-97)는 아직 없어 검사에 한 번 실패하면 작업이 INSIGHT_VALIDATION_FAILED로 끝나고 인사이트는 결과에 남지 않는다.
"""

import logging
import time
from collections.abc import Awaitable, Callable
from datetime import date
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from app.agents.insight import generate_insight
from app.jobs import JobFailed
from app.tools.metrics import get_aggregated_metrics
from app.tools.validate_insight import validate_insight

logger = logging.getLogger(__name__)


class InsightState(TypedDict):
    product_id: str
    date_from: date
    date_to: date
    unit: str
    metrics: dict
    attempts: int
    reply: str
    insight: dict
    checks: dict[str, str]


# 작업 결과(result)에는 출력 항목만 담는다. failedAttempts는 재시도 작업(ROC-97)에서 붙인다.
class InsightOutput(TypedDict):
    attempts: int
    insight: dict
    checks: dict[str, str]


Node = Callable[[InsightState], Awaitable[dict]]


def logged(name: str, node: Node) -> Node:
    """노드 시작·종료·성공 여부와 처리 시간만 남긴다. 입력·출력 원문은 남기지 않는다."""

    async def run(state: InsightState) -> dict:
        started = time.perf_counter()
        logger.info("노드 시작 graph=insight node=%s", name)
        ok = False
        try:
            result = await node(state)
            ok = True
            return result
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "노드 종료 graph=insight node=%s ok=%s elapsedMs=%.0f",
                name,
                ok,
                elapsed_ms,
            )

    return run


async def load_metrics(state: InsightState) -> dict:
    metrics = await get_aggregated_metrics(
        state["product_id"], state["date_from"], state["date_to"], state["unit"]
    )
    return {"metrics": metrics}


async def write_insight(state: InsightState) -> dict:
    reply = await generate_insight(state["metrics"])
    return {"attempts": 1, "reply": reply}


async def check_insight(state: InsightState) -> dict:
    """검사를 모두 통과한 인사이트만 결과로 남긴다. 실패하면 사유만 담아 작업을 끝낸다."""
    validation = validate_insight(state["reply"], state["metrics"])
    if not validation.passed:
        raise JobFailed(
            "INSIGHT_VALIDATION_FAILED",
            "인사이트가 검사를 통과하지 못했습니다.",
            {
                "attempts": state["attempts"],
                "failedAttempts": [
                    {"attempt": state["attempts"], "reasons": validation.reasons}
                ],
            },
        )
    return {"insight": validation.insight.model_dump(), "checks": validation.checks}


builder = StateGraph(InsightState, output_schema=InsightOutput)
builder.add_node("load_metrics", logged("load_metrics", load_metrics))
builder.add_node("write_insight", logged("write_insight", write_insight))
builder.add_node("check_insight", logged("check_insight", check_insight))
builder.add_edge(START, "load_metrics")
builder.add_edge("load_metrics", "write_insight")
builder.add_edge("write_insight", "check_insight")
builder.add_edge("check_insight", END)
insight_graph = builder.compile()
