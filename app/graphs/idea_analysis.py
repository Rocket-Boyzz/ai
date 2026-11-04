"""1차 분석 AI 작업 1 그래프(ROC-86). 한 줄 소개를 서비스 세부 카테고리 하나로 분류한다.

맞는 카테고리가 없으면 CATEGORY_UNMAPPED, 결정 모델을 쓸 수 없으면 AI_UNAVAILABLE로 작업을 끝낸다.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from app.classification.category import (
    Category,
    ProductInput,
    classify_category,
    load_labeled_examples,
)
from app.classification.decisions import DecisionUnavailable, decision_model
from app.classification.prompts import PROMPT_VERSION
from app.jobs import JobFailed

logger = logging.getLogger(__name__)

# 기존 상품 정답 라벨. 이름이 비슷한 상품을 분류 예시로 넘긴다(ROC-162와 같은 방식).
LABELED_EXAMPLES = load_labeled_examples()


class IdeaAnalysisState(TypedDict):
    one_liner: str
    categories: list[dict]  # 요청의 서비스 세부 카테고리 {id, path, naverCategoryCode}
    category: dict


# 작업 결과(result)에는 출력 항목만 담는다. 요소 분해 결과는 ROC-87에서 붙인다.
class IdeaAnalysisOutput(TypedDict):
    category: dict


Node = Callable[[IdeaAnalysisState], Awaitable[dict]]


def logged(name: str, node: Node) -> Node:
    """노드 시작·종료·성공 여부와 처리 시간만 남긴다. 한 줄 소개와 출력 원문은 남기지 않는다."""

    async def run(state: IdeaAnalysisState) -> dict:
        started = time.perf_counter()
        logger.info("노드 시작 graph=idea_analysis node=%s", name)
        ok = False
        try:
            result = await node(state)
            ok = True
            return result
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "노드 종료 graph=idea_analysis node=%s ok=%s elapsedMs=%.0f",
                name,
                ok,
                elapsed_ms,
            )

    return run


async def classify(state: IdeaAnalysisState) -> dict:
    categories = state["categories"]
    choices = [
        Category(code=c["naverCategoryCode"], path=" > ".join(c["path"]))
        for c in categories
    ]
    # 모델·프롬프트 버전을 남긴다(ai-agent-rules). 한 줄 소개 원문은 남기지 않는다.
    logger.info("분류 호출 model=%s promptVersion=%s", decision_model(), PROMPT_VERSION)
    try:
        # Decisions API는 동기 httpx로 불러서 이벤트 루프를 막지 않게 스레드에서 부른다.
        result = await asyncio.to_thread(
            classify_category,
            ProductInput(name=state["one_liner"]),
            choices,
            LABELED_EXAMPLES,
        )
    except DecisionUnavailable:
        # 키·권한 오류, 3번 실패, 응답 형식 오류는 모두 DecisionUnavailable로만 올라온다(ROC-162).
        # 그 밖의 예외(코드 버그)는 가리지 않고 올려 INTERNAL_ERROR로 끝낸다.
        raise JobFailed(
            "AI_UNAVAILABLE", "AI 응답 오류로 카테고리를 분류하지 못했습니다.", {}
        ) from None

    matched = next(
        (c for c in categories if c["naverCategoryCode"] == result.category_code),
        None,
    )
    if matched is None:
        raise JobFailed(
            "CATEGORY_UNMAPPED", "서비스 카테고리 중 맞는 것을 찾지 못했습니다.", {}
        )
    category = {
        "id": matched["id"],
        "path": matched["path"],
        "naverCategoryCode": matched["naverCategoryCode"],
        "confidence": result.confidence,
        # 신뢰도가 AUTO_ACCEPT(0.8) 미만이면 기업이 확인한다.
        "needsConfirmation": result.needs_review,
    }
    return {"category": category}


builder = StateGraph(IdeaAnalysisState, output_schema=IdeaAnalysisOutput)
# 분류 노드의 LangSmith 실행 메타데이터에 모델·프롬프트 버전을 붙인다. 모델은 서버를 띄울 때의 환경변수 기준이다.
builder.add_node(
    "classify",
    logged("classify", classify),
    metadata={"model": decision_model(), "promptVersion": PROMPT_VERSION},
)
builder.add_edge(START, "classify")
builder.add_edge("classify", END)
idea_analysis_graph = builder.compile()
