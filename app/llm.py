"""LLM 호출. 공급자가 바뀌어도 호출 코드가 같도록 LiteLLM으로 통일한다(ai-agent-rules).

API 키는 LiteLLM이 환경 변수(OPENAI_API_KEY)에서 읽는다. 키와 프롬프트·응답 원문은 로그에 남기지 않는다.
"""

import litellm

from app import settings

# 다시 시도해도 같은 결과인 LLM 호출 오류(키·권한·요청·모델 이름). 하위 클래스(문맥 길이 초과 등)도 포함된다.
# ROC-88 트렌드 해석(app/graphs/trend.py)과 같은 기준이다. 합칠 때 이 모듈의 것을 쓴다.
CONFIG_ERRORS = (
    litellm.AuthenticationError,
    litellm.PermissionDeniedError,
    litellm.BadRequestError,
    litellm.NotFoundError,
)
# 공급자에 따라 위 클래스 대신 상태 코드만 붙은 APIError로 올 때가 있어 상태 코드로도 본다.
CONFIG_ERROR_STATUS = frozenset({400, 401, 403, 404})


async def complete_json(model: str, system_prompt: str, user_prompt: str) -> str | None:
    """JSON 출력 모드로 한 번 호출하고 응답 본문(JSON 문자열)을 돌려준다."""
    response = await litellm.acompletion(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        response_format={"type": "json_object"},
        timeout=settings.LLM_TIMEOUT_SECONDS,
        # 재시도 횟수는 그래프의 재시도 정책(최초 포함 3번, ROC-97)으로만 센다. SDK 자체 재시도는 끈다.
        num_retries=0,
    )
    return response.choices[0].message.content


def is_config_error(exc: Exception) -> bool:
    """다시 해도 같은 설정 오류(400·401·403·404)인지. 시간 초과·429·5xx·연결 오류는 False다."""
    return isinstance(exc, CONFIG_ERRORS) or (
        getattr(exc, "status_code", None) in CONFIG_ERROR_STATUS
    )
