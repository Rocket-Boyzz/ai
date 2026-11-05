"""상품 설명 초안 그래프(2차 상품 등록, ROC-89). 입력 확인 → 초안 작성(에이전트) → 검사(validate_product_content) 순서로 실행한다.

규칙은 ADR 2026-11-05-intro-draft를 따른다.
- 검사는 AI 초안만 본다. 브랜드·부적절 내용이 걸려도(fail) 다시 만들지 않고 초안을 그대로 돌려준다(작업은 COMPLETED, 공통 ADR-014).
- LLM 호출 오류·출력 형식 오류는 어느 쪽이든 작업을 FAILED(AI_UNAVAILABLE)로 끝낸다. 재시도(최초 포함 3번)는 ROC-97에서 붙인다.
  부적절 내용 검사가 실패한 초안을 "검사 통과"로 내보내지 않으려고, 브랜드 검사 결과만으로 대신하지 않는다.
- 가격·용량·기업이 쓴 설명은 그래프에 들어오지 않는다(요청 접수에서 버린다).
"""

import logging
import time
from collections.abc import Awaitable, Callable
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from openai import OpenAIError

from app import settings
from app.agents.intro_check import PROMPT_VERSION as CHECK_PROMPT_VERSION
from app.agents.intro_check import IntroCheckOutputError
from app.agents.intro_draft import PROMPT_VERSION, IntroDraftOutputError, generate_draft
from app.jobs import JobFailed
from app.llm import is_config_error
from app.tools.validate_product_content import validate_product_content

logger = logging.getLogger(__name__)

REQUIRED = ("name", "category_name", "unit_label", "key_features")
REQUIRED_NAMES = {
    "name": "name",
    "category_name": "categoryName",
    "unit_label": "unitLabel",
    "key_features": "keyFeatures",
}


class IntroDraftInput(TypedDict):
    name: str
    category_name: str
    unit_label: str
    key_features: str
    keywords: list[str]


# 작업 결과(result)에는 출력 항목만 담는다. 이름은 AI 서버 API 명세 §5를 따른다.
class IntroDraftOutput(TypedDict):
    attempts: int
    description: str
    productCheck: dict
    unknownNumbers: list[str]


class IntroDraftState(IntroDraftInput, IntroDraftOutput, total=False):
    pass


Node = Callable[[IntroDraftState], Awaitable[dict]]


def logged(name: str, node: Node) -> Node:
    """노드 시작·종료·성공 여부와 처리 시간만 남긴다. 입력·출력 원문은 남기지 않는다."""

    async def run(state: IntroDraftState) -> dict:
        started = time.perf_counter()
        logger.info("노드 시작 graph=intro_draft node=%s", name)
        ok = False
        try:
            result = await node(state)
            ok = True
            return result
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "노드 종료 graph=intro_draft node=%s ok=%s elapsedMs=%.0f",
                name,
                ok,
                elapsed_ms,
            )

    return run


def ai_unavailable(message: str) -> JobFailed:
    return JobFailed("AI_UNAVAILABLE", message, {"attempts": 1})


async def check_input(state: IntroDraftState) -> dict:
    """앞뒤 공백을 떼고 키워드의 빈 값을 뺀다. 접수에서 이미 검사했으므로 비어 있으면 코드 오류에 가깝다."""
    cleaned = {key: state[key].strip() for key in REQUIRED}
    missing = [REQUIRED_NAMES[key] for key, value in cleaned.items() if not value]
    if missing:
        raise JobFailed(
            "REQUIRED_FIELD_MISSING",
            "필수 항목을 모두 입력해 주세요.",
            {"fields": missing},
        )
    keywords = [k.strip() for k in state["keywords"] if k.strip()]
    return {**cleaned, "keywords": keywords}


async def write_draft(state: IntroDraftState) -> dict:
    logger.info(
        "설명 초안 호출 model=%s promptVersion=%s",
        settings.INTRO_DRAFT_MODEL,
        PROMPT_VERSION,
    )
    try:
        description = await generate_draft(
            state["name"],
            state["category_name"],
            state["unit_label"],
            state["key_features"],
            state["keywords"],
        )
    except IntroDraftOutputError as exc:
        logger.warning("설명 초안 출력 형식 오류 %s", exc)
        raise ai_unavailable(
            "AI 응답 형식 오류로 설명 초안을 만들지 못했습니다."
        ) from None
    except OpenAIError as exc:
        # LiteLLM 오류는 모두 openai 예외를 이어받는다. 메시지에 키 일부·요청 원문이 섞일 수 있어 종류만 남긴다.
        logger.warning(
            "설명 초안 LLM 오류 config=%s error=%s",
            is_config_error(exc),
            type(exc).__name__,
        )
        raise ai_unavailable("AI 호출 오류로 설명 초안을 만들지 못했습니다.") from None
    return {"attempts": 1, "description": description}


async def check_draft(state: IntroDraftState) -> dict:
    logger.info(
        "설명 초안 검사 호출 model=%s promptVersion=%s",
        settings.INTRO_CHECK_MODEL,
        CHECK_PROMPT_VERSION,
    )
    try:
        result = await validate_product_content(state["description"])
    except IntroCheckOutputError as exc:
        logger.warning("설명 초안 검사 출력 형식 오류 %s", exc)
        raise ai_unavailable(
            "AI 응답 형식 오류로 설명 초안을 검사하지 못했습니다."
        ) from None
    except OpenAIError as exc:
        logger.warning(
            "설명 초안 검사 LLM 오류 config=%s error=%s",
            is_config_error(exc),
            type(exc).__name__,
        )
        raise ai_unavailable(
            "AI 호출 오류로 설명 초안을 검사하지 못했습니다."
        ) from None
    logger.info(
        "설명 초안 검사 result=%s hits=%d unknownNumbers=%d",
        result["productCheck"]["result"],
        len(result["productCheck"]["hits"]),
        len(result["unknownNumbers"]),
    )
    return result


builder = StateGraph(
    IntroDraftState, input_schema=IntroDraftInput, output_schema=IntroDraftOutput
)
builder.add_node("check_input", logged("check_input", check_input))
builder.add_node("write_draft", logged("write_draft", write_draft))
builder.add_node("check_draft", logged("check_draft", check_draft))
builder.add_edge(START, "check_input")
builder.add_edge("check_input", "write_draft")
builder.add_edge("write_draft", "check_draft")
builder.add_edge("check_draft", END)
intro_draft_graph = builder.compile()
