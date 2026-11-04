"""OpenAI Decisions API 호출 (POST /v1/decisions).

카테고리 분류는 문장을 생성하지 않고 선택지별 확률과 confidence를 받아야 해서 Decisions API를 쓴다.
ai-agent-rules의 "LLM 호출은 LiteLLM으로 통일"의 예외다(2026-10-30 결정, ROC-162·ROC-86).

openai SDK는 쓰지 않고 httpx로 직접 부른다. LiteLLM 정식판은 openai<3만 허용하는데
Decisions API는 openai 3.41 이상에만 있어서, SDK를 넣으면 LiteLLM과 함께 설치할 수 없다.
"""

import hashlib
import json
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Self

import httpx

from app import settings

DEFAULT_MODEL = "gpt-6-luna"
# LLM 오류는 최대 2회 재시도한다(최초 포함 3번, ai-agent-rules)
MAX_ATTEMPTS = 3
DEFAULT_BASE_URL = "https://api.openai.com/v1"
# 인증·권한 오류는 다시 해도 같으므로 재시도하지 않는다
NO_RETRY_STATUS = (401, 403)
# 재시도 전 대기(초): 1번째 실패 뒤 1초, 2번째 실패 뒤 2초. 429·503의 Retry-After가 있으면 그 값(상한 적용)
RETRY_BACKOFF_SECONDS = (1.0, 2.0)
RETRY_AFTER_MAX_SECONDS = 10.0
RETRY_AFTER_STATUS = (429, 503)
# 4xx 중 재시도하는 상태 코드(OpenAI SDK와 같다: 408, 409, 429). 5xx는 모두 재시도
RETRY_STATUS = (408, 409, 429)


class DecisionUnavailable(Exception):
    """결정 모델을 쓸 수 없다(키·권한 없음, 또는 3번 모두 실패). 호출하는 쪽이 실패로 처리한다."""


@dataclass
class Choice:
    instructions: str
    choices: dict[str, str]  # 선택지 값 → 설명


@dataclass
class ChoiceAnswer:
    choice: str | None
    confidence: float | None
    probabilities: dict[str, float]
    refused: bool = False


def decision_model() -> str:
    return os.getenv("DECISION_MODEL") or DEFAULT_MODEL


class DecisionsClient:
    """POST {base_url}/decisions 를 부르고 응답 JSON(dict)을 돌려준다. 오류는 httpx 예외로 올린다.

    httpx.Client 하나를 처음 쓸 때 만들어 계속 쓴다(여러 스레드에서 써도 된다). 다 쓰면 close().
    """

    def __init__(
        self,
        api_key: str,
        base_url: str = DEFAULT_BASE_URL,
        transport: httpx.BaseTransport | None = None,
    ):
        self._api_key = api_key
        self._url = f"{base_url.rstrip('/')}/decisions"
        self._transport = transport
        self._http: httpx.Client | None = None
        self._lock = threading.Lock()

    def _client(self) -> httpx.Client:
        with self._lock:
            if self._http is None:
                self._http = httpx.Client(transport=self._transport)
            return self._http

    def create(self, **request) -> dict:
        response = self._client().post(
            self._url,
            headers={"Authorization": f"Bearer {self._api_key}"},
            json=request,
            timeout=settings.LLM_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        return response.json()

    def close(self) -> None:
        with self._lock:
            if self._http is not None:
                self._http.close()
                self._http = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()


# 지금 설정으로 만든 클라이언트 하나: (API 키 해시, 주소, 클라이언트). 평문 키는 따로 들고 있지 않는다
_shared: tuple[str, str, DecisionsClient] | None = None
_shared_lock = threading.Lock()


def default_client() -> DecisionsClient:
    """환경 변수 설정의 클라이언트. 설정이 그대로면 같은 것을 써서 연결을 재사용하고,
    바뀌었으면 이전 것을 닫고 새로 만든다."""
    global _shared
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise DecisionUnavailable("OPENAI_API_KEY가 설정되지 않았습니다")
    base_url = os.getenv("OPENAI_BASE_URL") or DEFAULT_BASE_URL
    digest = hashlib.sha256(api_key.encode()).hexdigest()
    with _shared_lock:
        if _shared is not None and _shared[:2] == (digest, base_url):
            return _shared[2]
        if _shared is not None:
            _shared[2].close()
        client = DecisionsClient(api_key, base_url)
        _shared = (digest, base_url, client)
        return client


def _retry_delay(attempt: int, error: Exception) -> float:
    """attempt번째(1부터) 실패 뒤 기다릴 초."""
    if (
        isinstance(error, httpx.HTTPStatusError)
        and error.response.status_code in RETRY_AFTER_STATUS
    ):
        value = error.response.headers.get("Retry-After", "").strip()
        if value.isdigit():
            return min(float(value), RETRY_AFTER_MAX_SECONDS)
    return RETRY_BACKOFF_SECONDS[min(attempt, len(RETRY_BACKOFF_SECONDS)) - 1]


def ask_choice(
    client,
    developer_prompt: str,
    data: dict,
    question: Choice,
    image_urls: list[str] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> ChoiceAnswer:
    """data(JSON)와 이미지를 한 번 보내고 Choice 질문 하나의 답을 받는다."""
    content = [{"type": "input_json", "data": data}]
    content += [{"type": "input_image", "image_url": url} for url in image_urls or []]
    request = {
        "model": decision_model(),
        "input": [
            {"role": "developer", "content": developer_prompt},
            {"role": "user", "content": content},
        ],
        "questions": [
            {
                "type": "choice",
                "name": "category",
                "instructions": question.instructions,
                "choices": [
                    {"value": v, "description": d} for v, d in question.choices.items()
                ],
            }
        ],
    }
    sleep = sleep or time.sleep
    last_error: Exception | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = client.create(**request)
            break
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            # 인증·권한 오류와 그 밖의 4xx는 같은 요청을 다시 보내도 같다. 408·409·429와 5xx만 재시도한다
            if status in NO_RETRY_STATUS or (
                status < 500 and status not in RETRY_STATUS
            ):
                raise DecisionUnavailable(
                    f"결정 모델을 쓸 수 없습니다: HTTP {status}"
                ) from None
            last_error = e
        except (httpx.TransportError, json.JSONDecodeError) as e:
            last_error = e
        if attempt < MAX_ATTEMPTS:
            sleep(_retry_delay(attempt, last_error))
    else:
        raise DecisionUnavailable(
            f"결정 모델 호출이 {MAX_ATTEMPTS}번 모두 실패했습니다"
        ) from last_error

    try:
        answers = {a.get("name"): a for a in response["answers"]}
        answer = answers["category"]
        if answer["type"] == "refusal":
            return ChoiceAnswer(
                choice=None, confidence=None, probabilities={}, refused=True
            )
        return ChoiceAnswer(
            choice=str(answer["choice"]),
            confidence=float(answer["confidence"]),
            probabilities={
                str(p["value"]): float(p["probability"])
                for p in answer["probabilities"]
            },
        )
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        # 응답 원문은 메시지에 넣지 않는다
        raise DecisionUnavailable(
            f"결정 모델 응답 형식이 올바르지 않습니다: {type(e).__name__}"
        ) from None
