"""대표 이미지 생성 에이전트(ROC-302). 상품 정보(상품명·카테고리·특징·키워드)로 카테고리 스타일 이미지 1장을 만든다.

규칙은 ai ADR 2026-11-12-product-image-generation을 따른다.
- 이미지 모델은 OpenAI Images API(`images.edit`, 모델 IMAGE_MODEL)를 직접 부른다. 배경 참고 이미지(회색 콘크리트)를 함께 보내
  배경을 맞추고, 그 밖은 프롬프트(app/prompts/image_{스타일}_v3.md)가 정한다. LLM과 달리 LiteLLM을 거치지 않는다.
- 스타일은 중분류 네이버 코드가 정한다(표에 없는 코드는 package). 가격·용량·설명·이미지는 받지 않는다.
- 호출 한 번의 시간 상한은 IMAGE_TIMEOUT_SECONDS다(LLM 상한과 따로). 시간 초과·호출 오류·형식 오류는 ImageGenerationError다.
- 응답 PNG는 WebP(품질 90, 1024×1024)로 바꿔 돌려준다(작업 응답이 PNG base64로 커지는 것을 막는다).
- 이미지 모델은 LiteLLM 가격표에 없을 수 있어 1장당 설정 단가(IMAGE_COST_USD)를 월 예산·작업 사용량에 더한다.
- 이미지 base64는 로그·LangSmith 입력·출력에 남기지 않는다(길이·형식만). 가리기는 app/redaction.py가 한 번 더 한다.
- LLM_MODE=mock이면 모델을 부르지 않고 스타일별 고정 샘플 WebP(app/assets/image_sample_{스타일}.webp)를 쓴다.
"""

import asyncio
import base64
import binascii
import io
import logging
import time
from collections.abc import Awaitable
from pathlib import Path
from string import Template

from langsmith import trace
from openai import AsyncOpenAI, OpenAIError
from PIL import Image, UnidentifiedImageError

from app import budget, settings
from app.llm import elapsed_ms
from app.prompt_tags import strip_prompt_tags as strip_input_tags

logger = logging.getLogger(__name__)

APP_DIR = Path(__file__).resolve().parent.parent
ASSET_DIR = APP_DIR / "assets"
PROMPT_DIR = APP_DIR / "prompts"
# 배경 참고 이미지(회색 콘크리트, 768×768). 시드 이미지 생성 스크립트(seed/idea_products)와 같은 파일이다.
BACKGROUND_NAME = "image_draft_background.png"
BACKGROUND_PNG = (PROMPT_DIR / BACKGROUND_NAME).read_bytes()

# 중분류(depth 2) 네이버 카테고리 코드 → 스타일. 표에 없는 코드는 DEFAULT_STYLE이다(ADR 결정 2).
STYLE_BY_MID_CATEGORY = {
    "50013960": "package",  # 라면/면류
    "50022619": "package",  # 스낵/과자
    "50023159": "package",  # 아이스크림/빙수
    "50014240": "combo",  # 밀키트
    "50000026": "combo",  # 냉동/간편조리식품
}
DEFAULT_STYLE = "package"
# 프롬프트 파일(image_{스타일}_v3.md)을 바꾸면 버전 이름도 고친다. 작업 결과의 promptVersion이 된다.
PROMPT_VERSIONS = {"package": "package-v3", "combo": "combo-v3"}
PROMPTS = {
    style: Template((PROMPT_DIR / f"image_{style}_v3.md").read_text(encoding="utf-8"))
    for style in PROMPT_VERSIONS
}
NO_KEYWORDS = "none"

IMAGE_SIZE = 1024
IMAGE_SIZE_ARG = f"{IMAGE_SIZE}x{IMAGE_SIZE}"
WEBP_QUALITY = 90
WEBP_MIME_TYPE = "image/webp"


class ImageGenerationError(Exception):
    """이미지 생성·변환 실패(시간 초과, 호출 오류, 응답 형식 오류). 메시지에는 종류만 담는다(프롬프트·응답 원문 없음)."""


def style_of(mid_category_code: str) -> str:
    return STYLE_BY_MID_CATEGORY.get(mid_category_code.strip(), DEFAULT_STYLE)


def build_prompt(
    style: str,
    name: str,
    category_name: str,
    key_features: str,
    keywords: list[str],
) -> str:
    """기업 입력은 <입력> 밖으로 빠져나가지 못하게 입력 태그를 지운 뒤 넣는다(ADR-017). 가격·용량·설명은 받지 않는다."""
    return PROMPTS[style].substitute(
        name=strip_input_tags(name),
        category_name=strip_input_tags(category_name),
        key_features=strip_input_tags(key_features),
        keywords=", ".join(strip_input_tags(k) for k in keywords) or NO_KEYWORDS,
    )


def image_client() -> AsyncOpenAI:
    """이미지 모델 클라이언트. 키(OPENAI_API_KEY)·주소(OPENAI_BASE_URL)는 SDK가 환경 변수에서 읽는다.

    재시도는 하지 않는다(시도 횟수는 백엔드가 센다, ADR 결정 3). 소켓 시간 상한도 같은 값이다.
    """
    return AsyncOpenAI(timeout=settings.IMAGE_TIMEOUT_SECONDS, max_retries=0)


async def with_timeout[T](call: Awaitable[T], seconds: float) -> T:
    """호출이 seconds를 넘으면 TimeoutError를 올린다."""
    return await asyncio.wait_for(call, timeout=seconds)


async def generate_image(prompt: str) -> str:
    """이미지 모델을 한 번 불러 PNG base64를 돌려준다. 실패하면 ImageGenerationError(이유 종류만)."""
    model = settings.IMAGE_MODEL
    started = time.perf_counter()
    # LangSmith에는 프롬프트와 길이·형식만 남긴다. 이미지 본문(base64)은 남기지 않는다.
    async with trace(
        name=f"Image {model}",
        run_type="llm",
        inputs={
            "model": model,
            "prompt": prompt,
            "size": IMAGE_SIZE_ARG,
            "reference": BACKGROUND_NAME,
        },
        metadata={"ls_provider": "openai", "ls_model_name": model},
    ) as run:
        try:
            async with image_client() as client:
                response = await with_timeout(
                    client.images.edit(
                        model=model,
                        image=[(BACKGROUND_NAME, BACKGROUND_PNG, "image/png")],
                        prompt=prompt,
                        size=IMAGE_SIZE_ARG,
                    ),
                    settings.IMAGE_TIMEOUT_SECONDS,
                )
        except TimeoutError:
            logger.warning(
                "이미지 생성 시간 초과 model=%s limitSeconds=%s elapsedMs=%.0f",
                model,
                settings.IMAGE_TIMEOUT_SECONDS,
                elapsed_ms(started),
            )
            raise ImageGenerationError("timeout") from None
        except OpenAIError as exc:
            # 메시지에 키 일부·프롬프트 원문이 섞일 수 있어 종류와 상태 코드만 남긴다.
            logger.warning(
                "이미지 생성 호출 오류 model=%s error=%s status=%s elapsedMs=%.0f",
                model,
                type(exc).__name__,
                getattr(exc, "status_code", "-"),
                elapsed_ms(started),
            )
            raise ImageGenerationError("api_error") from None
        # 응답을 받았으면 비용이 나갔으므로 형식을 보기 전에 센다(작업 합계·월 누적).
        usage = {"total_cost": settings.IMAGE_COST_USD}
        run.set(usage_metadata=usage)
        record_cost(usage)
        raw = extract_b64(response)
        run.add_outputs({"image": {"format": "png", "base64Length": len(raw)}})
        logger.info(
            "이미지 생성 model=%s costUsd=%s base64Length=%d elapsedMs=%.0f",
            model,
            settings.IMAGE_COST_USD,
            len(raw),
            elapsed_ms(started),
        )
    return raw


def record_cost(usage: dict) -> None:
    """비용 기록(작업 합계·월 누적 파일)이 실패해도 이미 받은 이미지는 살린다. 오류 원문 없이 종류만 경고로 남긴다."""
    try:
        budget.record(usage)
    except Exception as exc:  # noqa: BLE001  기록 실패가 이미 비용이 나간 이미지를 버리게 하지 않는다
        logger.warning("이미지 비용 기록 실패 error=%s", type(exc).__name__)


def extract_b64(response: object) -> str:
    data = getattr(response, "data", None) or []
    b64 = getattr(data[0], "b64_json", None) if data else None
    if not isinstance(b64, str) or not b64:
        logger.warning("이미지 생성 응답에 이미지가 없습니다")
        raise ImageGenerationError("bad_response")
    return b64


def to_webp(raw_b64: str) -> bytes:
    """모델이 돌려준 이미지(base64)를 1024×1024 WebP(품질 90)로 바꾼다. 풀 수 없으면 ImageGenerationError.

    CPU를 쓰는 동기 작업이라 이벤트 루프를 막지 않도록 부르는 쪽이 스레드에서 실행한다.
    """
    try:
        data = base64.b64decode(raw_b64, validate=True)
        with Image.open(io.BytesIO(data)) as source:
            image = source.convert("RGB")
    except (binascii.Error, ValueError, OSError, UnidentifiedImageError):
        logger.warning("생성 이미지를 읽지 못했습니다 base64Length=%d", len(raw_b64))
        raise ImageGenerationError("bad_image") from None
    if image.size != (IMAGE_SIZE, IMAGE_SIZE):
        image = image.resize((IMAGE_SIZE, IMAGE_SIZE), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    image.save(out, format="WEBP", quality=WEBP_QUALITY)
    return out.getvalue()


def image_result(webp: bytes) -> dict:
    """작업 결과의 image 칸. base64가 들어 있으므로 로그에 남기지 않는다."""
    return {
        "mimeType": WEBP_MIME_TYPE,
        "base64": base64.b64encode(webp).decode("ascii"),
        "width": IMAGE_SIZE,
        "height": IMAGE_SIZE,
    }


def sample_webp(style: str) -> bytes:
    """LLM_MODE=mock이 돌려주는 스타일별 고정 샘플(1024×1024 WebP)."""
    return (ASSET_DIR / f"image_sample_{style}.webp").read_bytes()
