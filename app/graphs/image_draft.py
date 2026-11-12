"""대표 이미지 생성 그래프(2차 상품 등록, ROC-302). 입력 확인(스타일 결정) → 이미지 생성 → WebP 변환 → 검사 순서로 실행한다.

규칙은 ai ADR 2026-11-12-product-image-generation을 따른다.
- 스타일은 중분류 코드로 정한다(package·combo). 프롬프트·버전은 시드와 같은 값이다(app/image_prompts.py). 이미지는 한 장만 만들고, 검사에 걸려도 다시 만들지 않는다(재시도 없음).
- 이미지 생성 호출 실패·시간 초과·형식 오류는 작업을 FAILED(IMAGE_GENERATION_FAILED)로 끝낸다.
- 검사는 경고만 한다. 검사 호출 실패·형식 오류는 unchecked이고 작업은 COMPLETED다.
- 결과 이미지는 끝난 뒤 IMAGE_RESULT_TTL_SECONDS가 지나면 jobs.py가 지운다(RESULT_EXPIRED).
- LLM_MODE=mock이면 이미지 모델·검사 LLM을 부르지 않고 스타일별 고정 샘플과 pass를 돌려준다.
- 이미지 base64는 로그에 남기지 않는다. LangSmith로 가는 노드 입출력에서는 app/redaction.py가 base64를 가린다.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from app import settings
from app.agents.image_check import PROMPT_VERSION as CHECK_PROMPT_VERSION
from app.agents.image_check import check_image
from app.agents.image_draft import (
    ImageGenerationError,
    build_prompt,
    generate_image,
    image_result,
    sample_webp,
    to_webp,
)
from app.image_prompts import PROMPT_VERSIONS, style_of
from app.jobs import JobFailed

logger = logging.getLogger(__name__)

REQUIRED = ("name", "category_name", "key_features")


class ImageDraftInput(TypedDict):
    name: str
    category_name: str
    mid_category_code: str
    key_features: str
    keywords: list[str]


# 작업 결과(result)에는 출력 항목만 담는다. 이름은 ADR 2026-11-12-product-image-generation 결정 2를 따른다.
class ImageDraftOutput(TypedDict):
    style: str
    promptVersion: str
    image: dict
    check: dict


class ImageDraftState(ImageDraftInput, ImageDraftOutput, total=False):
    # 모델이 돌려준 원본 이미지(base64). 변환 노드가 읽고 결과에는 싣지 않는다.
    raw_image: str


Node = Callable[[ImageDraftState], Awaitable[dict]]


def logged(name: str, node: Node) -> Node:
    """노드 시작·종료·성공 여부와 처리 시간만 남긴다. 입력·출력 원문(이미지 포함)은 남기지 않는다."""

    async def run(state: ImageDraftState) -> dict:
        started = time.perf_counter()
        logger.info("노드 시작 graph=image_draft node=%s", name)
        ok = False
        try:
            result = await node(state)
            ok = True
            return result
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "노드 종료 graph=image_draft node=%s ok=%s elapsedMs=%.0f",
                name,
                ok,
                elapsed_ms,
            )

    return run


def generation_failed() -> JobFailed:
    return JobFailed(
        "IMAGE_GENERATION_FAILED",
        "이미지 생성에 실패했습니다.",
        {"attempts": 1},
    )


async def check_input(state: ImageDraftState) -> dict:
    """앞뒤 공백을 떼고 키워드의 빈 값을 뺀 뒤 스타일을 정한다. 필수값이 비었는지는 접수(main.py)에서 이미 400으로 막는다."""
    cleaned = {key: state[key].strip() for key in REQUIRED}
    keywords = [k.strip() for k in state["keywords"] if k.strip()]
    style = style_of(state["mid_category_code"])
    logger.info(
        "대표 이미지 스타일 style=%s promptVersion=%s midCategoryCode=%s",
        style,
        PROMPT_VERSIONS[style],
        state["mid_category_code"],
    )
    return {
        **cleaned,
        "keywords": keywords,
        "style": style,
        "promptVersion": PROMPT_VERSIONS[style],
    }


async def make_image(state: ImageDraftState) -> dict:
    if settings.LLM_MOCK:
        return {
            "raw_image": ""
        }  # LLM_MODE=mock: 이미지 모델을 부르지 않는다. 변환 노드가 샘플을 쓴다.
    prompt = build_prompt(
        state["style"],
        state["name"],
        state["category_name"],
        state["key_features"],
        state["keywords"],
    )
    logger.info(
        "이미지 생성 호출 model=%s promptVersion=%s",
        settings.IMAGE_MODEL,
        state["promptVersion"],
    )
    try:
        return {"raw_image": await generate_image(prompt)}
    except ImageGenerationError:
        raise generation_failed() from None


async def convert_webp(state: ImageDraftState) -> dict:
    if settings.LLM_MOCK:
        return {"image": image_result(sample_webp(state["style"]))}
    try:
        webp = await asyncio.to_thread(to_webp, state["raw_image"])
    except ImageGenerationError:
        raise generation_failed() from None
    image = image_result(webp)
    logger.info(
        "이미지 WebP 변환 bytes=%d base64Length=%d", len(webp), len(image["base64"])
    )
    return {"image": image}


async def check_draft(state: ImageDraftState) -> dict:
    logger.info(
        "이미지 검사 호출 model=%s promptVersion=%s",
        settings.IMAGE_CHECK_MODEL,
        CHECK_PROMPT_VERSION,
    )
    return {
        "check": await check_image(
            state["name"],
            state["category_name"],
            state["style"],
            state["image"]["base64"],
        )
    }


builder = StateGraph(
    ImageDraftState, input_schema=ImageDraftInput, output_schema=ImageDraftOutput
)
builder.add_node("check_input", logged("check_input", check_input))
builder.add_node("make_image", logged("make_image", make_image))
builder.add_node("convert_webp", logged("convert_webp", convert_webp))
builder.add_node("check_draft", logged("check_draft", check_draft))
builder.add_edge(START, "check_input")
builder.add_edge("check_input", "make_image")
builder.add_edge("make_image", "convert_webp")
builder.add_edge("convert_webp", "check_draft")
builder.add_edge("check_draft", END)
image_draft_graph = builder.compile()
