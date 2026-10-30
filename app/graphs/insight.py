"""등록 후 인사이트 그래프. 집계 조회(get_aggregated_metrics) → 인사이트 에이전트 순서로 실행한다.

검사 4가지(ROC-93·95)와 재시도(ROC-97)는 아직 없다. 에이전트 응답이 스키마에 맞지 않으면 작업이 FAILED가 된다.
"""

import logging
import time
from collections.abc import Awaitable, Callable
from datetime import date
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from app.agents.insight import generate_insight
from app.tools.metrics import get_aggregated_metrics

logger = logging.getLogger(__name__)


class InsightState(TypedDict):
    product_id: str
    date_from: date
    date_to: date
    unit: str
    metrics: dict
    attempts: int
    insight: dict


# 작업 결과(result)에는 출력 항목만 담는다. checks·failedAttempts는 검사·재시도 작업에서 붙인다.
class InsightOutput(TypedDict):
    attempts: int
    insight: dict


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
    insight = await generate_insight(state["metrics"])
    return {"attempts": 1, "insight": insight.model_dump()}


builder = StateGraph(InsightState, output_schema=InsightOutput)
builder.add_node("load_metrics", logged("load_metrics", load_metrics))
builder.add_node("write_insight", logged("write_insight", write_insight))
builder.add_edge(START, "load_metrics")
builder.add_edge("load_metrics", "write_insight")
builder.add_edge("write_insight", END)
insight_graph = builder.compile()
