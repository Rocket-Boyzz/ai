"""LLM 호출. 공급자가 바뀌어도 호출 코드가 같도록 LiteLLM으로 통일한다(ai-agent-rules).

API 키는 LiteLLM이 환경 변수(OPENAI_API_KEY)에서 읽는다. 키와 프롬프트·응답 원문은 로그에 남기지 않는다.
"""

import logging

import litellm

from app import settings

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
) -> str | None:
    """JSON 출력으로 한 번 호출하고 응답 본문(JSON 문자열)을 돌려준다.

    response_format이 없으면 JSON 객체 모드, json_schema_format()으로 만든 값을 주면 구조화 출력이다.
    reasoning_effort를 주면 추론 모델의 생각 정도로 넘기고, 없으면 보내지 않는다(모델 기본값).
    """
    extra = {"reasoning_effort": reasoning_effort} if reasoning_effort else {}
    response = await litellm.acompletion(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        response_format=response_format or JSON_OBJECT_FORMAT,
        timeout=settings.LLM_TIMEOUT_SECONDS,
        # 재시도 횟수는 그래프의 재시도 정책(최초 포함 3번, ROC-97)으로만 센다. SDK 자체 재시도는 끈다.
        num_retries=0,
        **extra,
    )
    message = response.choices[0].message
    # 도구는 주지 않는다(ai-agent-rules). 그래도 모델이 도구 호출을 돌려주면 실행하지 않고 막고 기록한다(ROC-96).
    # 본문 없음으로 돌려주므로 각 에이전트는 출력 형식 오류로 처리한다(재시도하는 에이전트는 다시 만들고,
    # 설명 초안·초안 검사는 AI_UNAVAILABLE로 끝낸다).
    # 도구 이름·인자는 모델이 만든 값이라 남기지 않는다.
    tool_calls = getattr(message, "tool_calls", None) or []
    if tool_calls or getattr(message, "function_call", None):
        logger.warning(
            "tool_call_blocked model=%s count=%d", model, max(len(tool_calls), 1)
        )
        return None
    return message.content


def is_config_error(exc: Exception) -> bool:
    """다시 해도 같은 설정 오류(400·401·403·404)인지. 시간 초과·429·5xx·연결 오류는 False다."""
    return isinstance(exc, CONFIG_ERRORS) or (
        getattr(exc, "status_code", None) in CONFIG_ERROR_STATUS
    )
