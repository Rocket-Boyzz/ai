"""LLM 호출. 공급자가 바뀌어도 호출 코드가 같도록 LiteLLM으로 통일한다(ai-agent-rules).

API 키는 LiteLLM이 환경 변수(OPENAI_API_KEY)에서 읽는다. 키와 프롬프트·응답 원문은 로그에 남기지 않는다.
호출마다 LangSmith LLM 실행(모델·토큰·비용·원문)과 로그 한 줄(모델·토큰·비용·시간)을 남긴다(ROC-188).
"""

import logging
import time

import litellm
from langsmith import trace

from app import budget, settings

logger = logging.getLogger(__name__)

logger = logging.getLogger(__name__)

# response_format을 넘기지 않는 호출(인사이트 등)의 기본값: JSON 객체 모드
JSON_OBJECT_FORMAT = {"type": "json_object"}

# 다시 시도해도 같은 결과인 LLM 호출 오류(키·권한·요청·모델 이름). 하위 클래스(문맥 길이 초과 등)도 포함된다.
# ROC-87 요소 분해와 ROC-88 트렌드 해석이 같이 쓴다.
CONFIG_ERRORS = (
    litellm.AuthenticationError,
    litellm.PermissionDeniedError,
    litellm.BadRequestError,
    litellm.NotFoundError,
)
# 공급자에 따라 위 클래스 대신 상태 코드만 붙은 APIError로 올 때가 있어 상태 코드로도 본다.
CONFIG_ERROR_STATUS = frozenset({400, 401, 403, 404})


def json_schema_format(name: str, schema: dict) -> dict:
    """구조화 출력(JSON 스키마, strict) response_format을 만든다.

    strict는 모든 object에 additionalProperties false를, 모든 속성에 required를 요구한다. 스키마는 부르는 쪽이 맞춘다.
    """
    return {
        "type": "json_schema",
        "json_schema": {"name": name, "schema": schema, "strict": True},
    }


async def complete_json(
    model: str,
    system_prompt: str,
    user_prompt: str,
    response_format: dict | None = None,
    reasoning_effort: str | None = None,
    image_data_url: str | None = None,
) -> str | None:
    """JSON 출력으로 한 번 호출하고 응답 본문(JSON 문자열)을 돌려준다.

    response_format이 없으면 JSON 객체 모드, json_schema_format()으로 만든 값을 주면 구조화 출력이다.
    reasoning_effort를 주면 추론 모델의 생각 정도로 넘기고, 없으면 보내지 않는다(모델 기본값).
    image_data_url(`data:image/webp;base64,…`)을 주면 사용자 메시지에 이미지를 함께 보낸다(대표 이미지 검사, ROC-302).
    이미지 본문은 LangSmith 입력과 로그에 남기지 않고 형식과 길이만 남긴다.
    """
    extra = {"reasoning_effort": reasoning_effort} if reasoning_effort else {}
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content(user_prompt, image_data_url)},
    ]
    response_format = response_format or JSON_OBJECT_FORMAT
    # 'openai/gpt-6-luna' → 공급자 openai, 모델 gpt-6-luna. 공급자가 없으면 LiteLLM 기본(openai)이다.
    provider, _, model_name = (
        model.partition("/") if "/" in model else ("openai", "", model)
    )
    started = time.perf_counter()
    # LangSmith에 LLM 실행으로 남긴다(ROC-188). 노드 실행 아래에 붙고, 추적이 꺼져 있으면 보내지 않는다.
    # 프롬프트·응답 원문도 남긴다(2026-11-09 사용자 결정. 소비자 개인정보는 ROC-96으로 프롬프트에 들어가지 않는다).
    # 로그에는 원문을 남기지 않는다.
    async with trace(
        name=f"LLM {model_name}",
        run_type="llm",
        inputs={
            "messages": trace_messages(messages),
            "response_format": format_name(response_format),
        },
        metadata={
            "ls_provider": provider,
            "ls_model_name": model_name,
            **({"reasoning_effort": reasoning_effort} if reasoning_effort else {}),
        },
    ) as run:
        try:
            response = await litellm.acompletion(
                model=model,
                messages=messages,
                response_format=response_format,
                timeout=settings.LLM_TIMEOUT_SECONDS,
                # 재시도 횟수는 그래프의 재시도 정책(최초 포함 3번, ROC-97)으로만 센다. SDK 자체 재시도는 끈다.
                num_retries=0,
                **extra,
            )
        except Exception as exc:
            logger.warning(
                "LLM 호출 실패 model=%s errorType=%s elapsedMs=%.0f",
                model,
                type(exc).__name__,
                elapsed_ms(started),
            )
            raise
        message = response.choices[0].message
        content = message.content
        usage = usage_of(response)
        run.set(usage_metadata=usage)
        # 도구 호출로 막는 응답도 토큰은 이미 썼으므로 예산에 더한다.
        budget.record(usage)  # 작업 합계와 이번 달 누적에 더한다(ROC-77)
        # 도구는 주지 않는다(ai-agent-rules). 그래도 모델이 도구 호출을 돌려주면 실행하지 않고 막고 기록한다(ROC-96).
        # 본문 없음으로 돌려주므로 각 에이전트는 출력 형식 오류로 처리한다(재시도하는 에이전트는 다시 만들고,
        # 설명 초안·초안 검사는 AI_UNAVAILABLE로 끝낸다). 도구 이름·인자는 모델이 만든 값이라 남기지 않는다.
        tool_calls = getattr(message, "tool_calls", None) or []
        if tool_calls or getattr(message, "function_call", None):
            count = max(len(tool_calls), 1)
            logger.warning("tool_call_blocked model=%s count=%d", model, count)
            run.add_outputs({"tool_call_blocked": count})
            return None
        # 채팅 응답 모양으로 남겨 LangSmith 화면에서 응답 메시지로 보이게 한다.
        run.add_outputs(
            {"choices": [{"message": {"role": "assistant", "content": content}}]}
        )
        logger.info(
            "LLM 호출 model=%s inputTokens=%s outputTokens=%s costUsd=%s elapsedMs=%.0f",
            model,
            usage.get("input_tokens", "-"),
            usage.get("output_tokens", "-"),
            usage.get("total_cost", "-"),
            elapsed_ms(started),
        )
    return content


def user_content(text: str, image_data_url: str | None) -> str | list[dict]:
    """이미지가 없으면 글 그대로, 있으면 글 + 이미지 조각 목록(OpenAI 비전 메시지 모양)."""
    if image_data_url is None:
        return text
    return [
        {"type": "text", "text": text},
        {"type": "image_url", "image_url": {"url": image_data_url}},
    ]


def image_placeholder(url: str) -> str:
    """data URL 대신 LangSmith에 남기는 설명. 본문(base64)은 넣지 않는다(ROC-302)."""
    media_type = url.partition(";")[0].removeprefix("data:") or "unknown"
    return f"[이미지 {media_type} {len(url)}자]"


def trace_messages(messages: list[dict]) -> list[dict]:
    """LangSmith 입력에 남길 메시지. 이미지 조각의 URL(data URL)을 길이·형식 설명으로 바꾼다. 실제 호출에는 원본을 쓴다."""
    traced = []
    for message in messages:
        content = message["content"]
        if isinstance(content, list):
            content = [
                {
                    **part,
                    "image_url": {"url": image_placeholder(part["image_url"]["url"])},
                }
                if part.get("type") == "image_url"
                else part
                for part in content
            ]
        traced.append({**message, "content": content})
    return traced


def format_name(response_format: dict) -> str:
    """출력 형식 이름(json_object 또는 구조화 출력 스키마 이름). 스키마 본문은 길어서 남기지 않는다."""
    return response_format.get("json_schema", {}).get("name") or response_format["type"]


def elapsed_ms(started: float) -> float:
    return (time.perf_counter() - started) * 1000


def usage_of(response) -> dict:
    """LangSmith usage_metadata 모양의 토큰 수와 비용(USD). 모르는 값은 넣지 않는다.

    비용은 LiteLLM 가격표로 계산한다(gpt-6-luna 포함). 가격표에 없는 모델이면 비용을 넣지 않고 토큰만 남긴다.
    """
    usage = getattr(response, "usage", None)
    result = {}
    for key, attr in (
        ("input_tokens", "prompt_tokens"),
        ("output_tokens", "completion_tokens"),
        ("total_tokens", "total_tokens"),
    ):
        value = getattr(usage, attr, None)
        if isinstance(value, int):
            result[key] = value
    try:
        cost = litellm.completion_cost(completion_response=response)
    except Exception:  # noqa: BLE001  가격표에 없는 모델·모양이 다른 응답이면 비용 없이 남긴다
        cost = None
    if isinstance(cost, int | float):
        result["total_cost"] = round(float(cost), 8)
    return result


def is_config_error(exc: Exception) -> bool:
    """다시 해도 같은 설정 오류(400·401·403·404)인지. 시간 초과·429·5xx·연결 오류는 False다."""
    return isinstance(exc, CONFIG_ERRORS) or (
        getattr(exc, "status_code", None) in CONFIG_ERROR_STATUS
    )
