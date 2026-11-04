"""테스트용 LLM 호출 오류. 설정 오류(다시 해도 같음)와 일시 오류(다시 시도함)."""

import httpx
import litellm
import openai


def response(status: int) -> httpx.Response:
    return httpx.Response(status, request=httpx.Request("POST", "https://llm.test"))


CONFIG_ERRORS = {
    "auth": lambda: litellm.AuthenticationError(
        message="키 오류", llm_provider="openai", model="m", response=response(401)
    ),
    "permission": lambda: litellm.PermissionDeniedError(
        message="권한 없음", llm_provider="openai", model="m", response=response(403)
    ),
    "bad_request": lambda: litellm.BadRequestError(
        message="모델 이름 오류", model="m", llm_provider="openai"
    ),
    "not_found": lambda: litellm.NotFoundError(
        message="모델 없음", model="m", llm_provider="openai"
    ),
    # 공급자에 따라 상태 코드만 붙은 APIError로 올 때가 있다.
    "status_401": lambda: openai.APIStatusError(
        "키 오류", response=response(401), body=None
    ),
}
TRANSIENT_ERRORS = {
    "timeout": lambda: litellm.Timeout(
        message="시간 초과", model="m", llm_provider="openai"
    ),
    "rate_limit": lambda: litellm.RateLimitError(
        message="한도 초과", llm_provider="openai", model="m"
    ),
    "server": lambda: litellm.InternalServerError(
        message="서버 오류", llm_provider="openai", model="m"
    ),
    "unavailable": lambda: litellm.ServiceUnavailableError(
        message="서비스 불가", llm_provider="openai", model="m"
    ),
    "connection": lambda: litellm.APIConnectionError(
        message="연결 오류", llm_provider="openai", model="m"
    ),
}
