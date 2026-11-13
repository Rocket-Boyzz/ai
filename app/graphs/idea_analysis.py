"""1차 분석 그래프. 작업 1(카테고리 분류 ROC-86 ∥ 요소 분해 ROC-87)과 작업 2(트렌드 해석 ROC-88)를 한 그래프로 잇는다.

START → classify ∥ split_elements → finish → wait_naver(멈춤) → trend_analysis(서브그래프) → END (2026-11-04 결정)
- wait_naver는 1차 결과(분류·요소·합성어 후보)를 내고 멈춘다. 작업은 WAITING이 되고 그 값이 result에 들어간다.
- 백엔드가 네이버를 조회해 POST /ai/v1/idea-analyses/{jobId}/naver-results로 보내면 멈춘 곳부터 이어 가
  트렌드 해석(app/graphs/trend.py)을 돌린다. 받은 값은 API가 형식만 검사한다. 1차 결과와 맞는지는 보지 않는다
  (백엔드 결과를 믿는다). 끝나면 result는 1차 결과에 `trend`를 더한 것이다.
- 요소가 하나도 없으면(elements: []) 조회할 것이 없으므로 멈추지 않고 끝낸다(`trend` 없음).

맞는 카테고리가 없으면 CATEGORY_UNMAPPED, 결정 모델을 쓸 수 없으면 AI_UNAVAILABLE로 작업을 끝낸다.
요소 분해는 일시 오류(시간 초과·429·5xx·연결)나 쓸 요소가 없으면 다시 만들고, 3번 모두 안 되면 소개의 낱말로 대신한다.
요소 분해 LLM 설정 오류(400·401·403·404)는 다시 시도하지 않고 AI_UNAVAILABLE로 작업을 끝낸다.
분류나 요소 분해 중 하나라도 실패하면 다른 쪽 결과와 상관없이 작업이 실패한다. 두 노드가 모두 끝난 뒤
finish 노드가 정해진 우선순위(AI_UNAVAILABLE > CATEGORY_UNMAPPED)로 오류 하나를 골라, 실행 순서와 상관없이 같은 코드가 나온다.
"""

import asyncio
import logging
import operator
import time
from collections.abc import Awaitable, Callable
from typing import Annotated, NotRequired, TypedDict

from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from openai import OpenAIError

from app import settings
from app.agents.elements import (
    MAX_ATTEMPTS,
    ElementsOutputError,
    candidate_hints,
    check_elements,
    combine,
    fallback_elements,
    fill_compound_candidates,
    generate_elements,
)
from app.agents.elements import (
    PROMPT_VERSION as ELEMENTS_PROMPT_VERSION,
)
from app.classification.category import (
    Category,
    ProductInput,
    classify_category,
    load_labeled_examples,
)
from app.classification.decisions import DecisionUnavailable, decision_model
from app.classification.prompts import PROMPT_VERSION
from app.graphs.trend import trend_graph
from app.jobs import JobFailed, checkpointer
from app.llm import is_config_error

logger = logging.getLogger(__name__)

# 두 노드가 모두 실패했을 때 고를 오류 순서. 시스템 오류(설정·호출)는 운영자가 알아야 하고,
# 그 상태의 분류 결과도 믿기 어려워 분류 결과(CATEGORY_UNMAPPED)보다 앞에 둔다(2026-11-03 사용자 결정).
FAILURE_PRIORITY = ("AI_UNAVAILABLE", "CATEGORY_UNMAPPED")
# 우선순위가 같으면 이 노드 순서로 고른다.
NODE_ORDER = ("classify", "split_elements")
# 기존 상품 정답 라벨. 이름이 비슷한 상품을 분류 예시로 넘긴다(ROC-162와 같은 방식).
LABELED_EXAMPLES = load_labeled_examples()


class IdeaAnalysisState(TypedDict):
    one_liner: str
    categories: list[dict]  # 요청의 서비스 세부 카테고리 {id, path, naverCategoryCode}
    category: dict
    # 아래는 작업 결과 필드 이름 그대로 둔다(camelCase).
    elements: list[dict]
    elementSource: str  # "llm" 또는 "fallback"
    keywords: list[str]
    combinations: list[str]
    attempts: int  # 요소 분해 LLM 호출 횟수
    # LLM이 낸 합성어 후보(검사 전). 상품 종류가 없으면 분류 결과(세부 카테고리 이름)가 필요해 finish에서 검사한다.
    candidateHints: dict[str, list[str]]
    # 노드가 올린 JobFailed. 병렬 노드가 함께 쓰므로 합친다. 작업 결과에는 넣지 않는다.
    failures: Annotated[list[dict], operator.add]
    # 백엔드가 보낸 네이버 조회 결과 + 한 줄 소개·카테고리(TrendRequest JSON). 트렌드 서브그래프의 입력이다.
    request: dict
    # 트렌드 서브그래프 출력(app/graphs/trend.py TrendResult)
    trend: dict


# 작업 결과(result)에는 출력 항목만 담는다.
class IdeaAnalysisOutput(TypedDict):
    category: dict
    elements: list[dict]
    elementSource: str
    keywords: list[str]
    combinations: list[str]
    attempts: int
    # 트렌드 해석 결과. 요소가 없어 멈추지 않고 끝난 작업에는 없다.
    trend: NotRequired[dict]


# 멈출 때(WAITING) result에 넣는 1차 결과 항목
PHASE_ONE_KEYS = (
    "category",
    "elements",
    "elementSource",
    "keywords",
    "combinations",
    "attempts",
)


Node = Callable[[IdeaAnalysisState], Awaitable[dict]]


def collect_failure(name: str, node: Node) -> Node:
    """JobFailed를 바로 올리지 않고 state의 failures에 모은다. 다른 노드가 끝날 때까지 기다리려는 것이다.

    그 밖의 예외(코드 오류)는 그대로 올라가 작업이 INTERNAL_ERROR로 끝난다.
    """

    async def run(state: IdeaAnalysisState) -> dict:
        try:
            return await node(state)
        except JobFailed as exc:
            failure = {"node": name, "code": exc.code, "message": exc.message}
            return {"failures": [{**failure, "details": exc.details}]}

    return run


def failure_rank(failure: dict) -> tuple[int, int]:
    code = failure["code"]
    priority = (
        FAILURE_PRIORITY.index(code)
        if code in FAILURE_PRIORITY
        else len(FAILURE_PRIORITY)
    )
    return priority, NODE_ORDER.index(failure["node"])


async def finish(state: IdeaAnalysisState) -> dict:
    """두 노드가 끝난 뒤 실패가 있으면 우선순위가 가장 높은 것 하나로 작업을 끝낸다."""
    failures = state.get("failures") or []
    if not failures:
        # 분류와 요소 분해가 끝났으므로 합성어 후보를 채운다. 상품 종류 요소가 없으면 세부 카테고리 이름을 쓴다.
        return {
            "elements": fill_compound_candidates(
                state["elements"],
                state.get("candidateHints") or {},
                state["elementSource"],
                state["category"]["path"][-1],
            )
        }
    chosen = min(failures, key=failure_rank)
    if len(failures) > 1:
        logger.warning(
            "1차 분석 노드 여러 개 실패 codes=%s chosen=%s",
            [f["code"] for f in failures],
            chosen["code"],
        )
    raise JobFailed(chosen["code"], chosen["message"], chosen["details"])


def logged(name: str, node: Node) -> Node:
    """노드 시작·종료·성공 여부와 처리 시간만 남긴다. 한 줄 소개와 출력 원문은 남기지 않는다.

    interrupt로 멈춘 것(GraphInterrupt)은 실패가 아니라 ok=paused로 남긴다.
    """

    async def run(state: IdeaAnalysisState) -> dict:
        started = time.perf_counter()
        logger.info("노드 시작 graph=idea_analysis node=%s", name)
        ok: bool | str = False
        try:
            result = await node(state)
            ok = True
            return result
        except GraphInterrupt:
            ok = "paused"
            raise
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


def element_result(
    elements: list[dict],
    source: str,
    attempts: int,
    hints: dict[str, list[str]] | None = None,
) -> dict:
    return {
        "candidateHints": hints or {},
        "elements": elements,
        "elementSource": source,
        "keywords": [e["term"] for e in elements],
        # 대체 낱말은 요소 종류를 모르니 조합을 만들지 않는다.
        "combinations": combine(elements) if source == "llm" else [],
        "attempts": attempts,
    }


async def split_elements(state: IdeaAnalysisState) -> dict:
    """요소를 만들고 서버 검사를 통과한 것만 남긴다. 남은 게 없으면 다시 만들고, 3번 모두 없으면 낱말로 대신한다.
    쓸 낱말도 없으면 요소 없이(elements: []) 끝낸다. LLM 설정 오류일 때만 작업을 실패시킨다(JobFailed).

    로그에는 횟수·개수·오류 종류만 남긴다. 한 줄 소개와 LLM 응답 원문은 남기지 않는다.
    """
    one_liner = state["one_liner"]
    # 모델·프롬프트 버전을 남긴다(ai-agent-rules). 한 줄 소개 원문은 남기지 않는다.
    logger.info(
        "요소 분해 호출 model=%s promptVersion=%s",
        settings.IDEA_MODEL,
        ELEMENTS_PROMPT_VERSION,
    )
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            raw = await generate_elements(one_liner)
        except ElementsOutputError as exc:
            logger.warning("요소 출력 형식 오류 attempt=%d %s", attempt, exc)
            continue
        except OpenAIError as exc:
            # LiteLLM 오류는 모두 openai 예외를 이어받는다. 메시지에 키 일부·요청 원문이 섞일 수 있어 종류만 남긴다.
            # 설정 오류(400·401·403·404)는 다시 해도 같으므로 바로 작업을 끝낸다. 대체 낱말로 숨기면
            # 설정이 틀려도 아무도 알아차리지 못한다(2026-11-03 사용자 결정). 분류가 성공했어도 작업 전체가 실패한다.
            if is_config_error(exc):
                logger.warning(
                    "요소 LLM 설정 오류, 다시 시도하지 않음 attempt=%d error=%s",
                    attempt,
                    type(exc).__name__,
                )
                raise JobFailed(
                    "AI_UNAVAILABLE",
                    "AI 호출 오류로 한 줄 소개를 요소로 나누지 못했습니다.",
                    {"attempts": attempt},
                ) from None
            # 시간 초과·429·5xx·연결 오류는 다시 만든다.
            logger.warning(
                "요소 LLM 호출 실패 attempt=%d error=%s", attempt, type(exc).__name__
            )
            continue
        elements = check_elements(raw, one_liner)
        logger.info(
            "요소 검사 attempt=%d received=%d kept=%d", attempt, len(raw), len(elements)
        )
        if elements:
            return element_result(elements, "llm", attempt, candidate_hints(raw))
    elements = fallback_elements(one_liner)
    logger.warning("요소 대체 사용 attempts=%d kept=%d", MAX_ATTEMPTS, len(elements))
    return element_result(elements, "fallback", MAX_ATTEMPTS)


def after_finish(state: IdeaAnalysisState) -> str:
    return "wait_naver" if state["elements"] else END


async def wait_naver(state: IdeaAnalysisState) -> dict:
    """1차 결과를 내고 멈춘다. 이어 갈 때 interrupt가 백엔드가 보낸 값(TrendRequest JSON)을 돌려준다.

    이어 갈 때 이 노드는 처음부터 다시 실행되므로 interrupt 앞에 부수 효과를 두지 않는다.
    """
    naver = interrupt({key: state[key] for key in PHASE_ONE_KEYS})
    return {"request": naver}


# 분류와 요소 분해는 서로의 결과를 쓰지 않아 START에서 함께 시작하고, 둘 다 끝나면 finish로 모인다.
builder = StateGraph(IdeaAnalysisState, output_schema=IdeaAnalysisOutput)
# 로그에는 실패를 ok=False로 남기고(logged 안쪽), 실패는 finish까지 미룬다(collect_failure 바깥쪽).
# 분류 노드의 LangSmith 실행 메타데이터에 모델·프롬프트 버전을 붙인다. 모델은 서버를 띄울 때의 환경변수 기준이다.
builder.add_node(
    "classify",
    collect_failure("classify", logged("classify", classify)),
    metadata={"model": decision_model(), "promptVersion": PROMPT_VERSION},
)
builder.add_node(
    "split_elements",
    collect_failure("split_elements", logged("split_elements", split_elements)),
    metadata={"model": settings.IDEA_MODEL, "promptVersion": ELEMENTS_PROMPT_VERSION},
)
builder.add_node("finish", finish)
builder.add_node("wait_naver", logged("wait_naver", wait_naver))
# 트렌드 해석은 서브그래프로 붙여 get_graph(xray=True)에 안쪽 노드까지 보이게 한다. 노드 이름은 상태 키(trend)와 달라야 한다.
builder.add_node(
    "trend_analysis",
    trend_graph,
    metadata={"model": settings.TREND_MODEL},
)
builder.add_edge(START, "classify")
builder.add_edge(START, "split_elements")
builder.add_edge(["classify", "split_elements"], "finish")
builder.add_conditional_edges("finish", after_finish, ["wait_naver", END])
builder.add_edge("wait_naver", "trend_analysis")
builder.add_edge("trend_analysis", END)
# 멈춘 상태는 jobs.py의 메모리 체크포인터에 jobId(thread_id)로 둔다.
idea_analysis_graph = builder.compile(checkpointer=checkpointer)
