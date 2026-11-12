"""상품 설명 초안 그래프(2차 상품 등록, ROC-89). 입력 확인 → 초안 작성(에이전트) → 글자 수 → 검사(validate_product_content) 순서로 실행한다.

규칙은 ADR 2026-11-05-intro-draft를 따른다.
- 글자 수(공통 ADR-066, ROC-279): 서버가 공백 포함·앞뒤 공백 빼고 센다. 100~500자 밖이면 이전 초안과 센 값을 넘겨
  다시 쓴다(최초 포함 MAX_ATTEMPTS번). 모두 밖이면 마지막 초안을 자르지 않고 그대로 돌려주고 lengthCheck fail과
  경고 로그를 남긴다(작업은 COMPLETED). 검사는 글자 수 단계가 끝난 마지막 초안에 한 번만 한다.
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
from app.agents.intro_draft import (
    MAX_LENGTH,
    MIN_LENGTH,
    PROMPT_VERSION,
    IntroDraftOutputError,
    description_length,
    generate_draft,
)
from app.jobs import JobFailed
from app.llm import is_config_error
from app.tools.validate_product_content import validate_product_content

logger = logging.getLogger(__name__)

REQUIRED = ("name", "category_name", "unit_label", "key_features")
# 글자 수 범위를 벗어난 초안을 다시 쓰는 횟수(최초 포함). LLM 오류 재시도(ROC-97)와는 따로 센다.
MAX_ATTEMPTS = 3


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
    lengthCheck: dict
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
    # details.attempts는 실패한 LLM 호출의 시도 횟수다(재시도는 ROC-97). 글자 수로 다시 쓴 횟수는 노드 로그(attempt)에 남긴다.
    return JobFailed("AI_UNAVAILABLE", message, {"attempts": 1})


async def check_input(state: IntroDraftState) -> dict:
    """앞뒤 공백을 떼고 키워드의 빈 값을 뺀다. 필수값이 비었는지는 접수(main.py)에서 이미 400으로 막는다."""
    cleaned = {key: state[key].strip() for key in REQUIRED}
    keywords = [k.strip() for k in state["keywords"] if k.strip()]
    return {**cleaned, "keywords": keywords}


async def write_draft(state: IntroDraftState) -> dict:
    """첫 호출은 입력만으로 쓰고, 글자 수 범위 밖이라 다시 올 때는 직전 초안을 넘겨 고쳐 쓰게 한다."""
    attempt = state.get("attempts", 0) + 1
    previous = state.get("description") if attempt > 1 else None
    logger.info(
        "설명 초안 호출 model=%s promptVersion=%s attempt=%d",
        settings.INTRO_DRAFT_MODEL,
        PROMPT_VERSION,
        attempt,
    )
    try:
        description = await generate_draft(
            state["name"],
            state["category_name"],
            state["unit_label"],
            state["key_features"],
            state["keywords"],
            previous,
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
    return {"attempts": attempt, "description": description}


async def count_length(state: IntroDraftState) -> dict:
    """글자 수는 LLM이 아니라 여기서 센다. 초안을 자르거나 채우지 않는다(500자 초과는 화면이 제출을 막는다)."""
    length = description_length(state["description"])
    result = "pass" if MIN_LENGTH <= length <= MAX_LENGTH else "fail"
    logger.info(
        "설명 초안 글자 수 result=%s length=%d attempt=%d",
        result,
        length,
        state["attempts"],
    )
    if result == "fail" and state["attempts"] >= MAX_ATTEMPTS:
        logger.warning(
            "설명 초안 글자 수 범위 밖 attempts=%d length=%d min=%d max=%d",
            state["attempts"],
            length,
            MIN_LENGTH,
            MAX_LENGTH,
        )
    return {
        "lengthCheck": {
            "result": result,
            "length": length,
            "min": MIN_LENGTH,
            "max": MAX_LENGTH,
        }
    }


def after_count(state: IntroDraftState) -> str:
    if state["lengthCheck"]["result"] == "fail" and state["attempts"] < MAX_ATTEMPTS:
        return "write_draft"
    return "check_draft"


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
builder.add_node("count_length", logged("count_length", count_length))
builder.add_node("check_draft", logged("check_draft", check_draft))
builder.add_edge(START, "check_input")
builder.add_edge("check_input", "write_draft")
builder.add_edge("write_draft", "count_length")
builder.add_conditional_edges(
    "count_length", after_count, ["write_draft", "check_draft"]
)
builder.add_edge("check_draft", END)
intro_draft_graph = builder.compile()
