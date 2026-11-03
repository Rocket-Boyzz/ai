"""OpenAI Decisions API 호출 (POST /v1/decisions).

카테고리 분류는 문장을 생성하지 않고 선택지별 확률과 confidence를 받아야 해서 Decisions API를 쓴다.
ai-agent-rules의 "LLM 호출은 LiteLLM으로 통일"의 예외다(2026-10-30 결정, ROC-162·ROC-86).

openai SDK는 쓰지 않고 httpx로 직접 부른다. LiteLLM 정식판은 openai<3만 허용하는데
Decisions API는 openai 3.41 이상에만 있어서, SDK를 넣으면 LiteLLM과 함께 설치할 수 없다.
"""

import os
from dataclasses import dataclass

import httpx

from app import settings

DEFAULT_MODEL = "gpt-6-luna"
# LLM 오류는 최대 2회 재시도한다(최초 포함 3번, ai-agent-rules)
MAX_ATTEMPTS = 3
DEFAULT_BASE_URL = "https://api.openai.com/v1"
# 인증·권한 오류는 다시 해도 같으므로 재시도하지 않는다
NO_RETRY_STATUS = (401, 403)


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
    """POST {base_url}/decisions 를 부르고 응답 JSON(dict)을 돌려준다. 오류는 httpx 예외로 올린다."""

    def __init__(
        self,
        api_key: str,
        base_url: str = DEFAULT_BASE_URL,
        transport: httpx.BaseTransport | None = None,
    ):
        self._api_key = api_key
        self._url = f"{base_url.rstrip('/')}/decisions"
        self._transport = transport

    def create(self, **request) -> dict:
        with httpx.Client(
            timeout=settings.LLM_TIMEOUT_SECONDS, transport=self._transport
        ) as http:
            response = http.post(
                self._url,
                headers={"Authorization": f"Bearer {self._api_key}"},
                json=request,
            )
            response.raise_for_status()
            return response.json()


def default_client() -> DecisionsClient:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise DecisionUnavailable("OPENAI_API_KEY가 설정되지 않았습니다")
    return DecisionsClient(api_key, os.getenv("OPENAI_BASE_URL") or DEFAULT_BASE_URL)


def ask_choice(
    client,
    developer_prompt: str,
    data: dict,
    question: Choice,
    image_urls: list[str] | None = None,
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
    last_error: Exception | None = None
    for _ in range(MAX_ATTEMPTS):
        try:
            response = client.create(**request)
            break
        except httpx.HTTPStatusError as e:
            if e.response.status_code in NO_RETRY_STATUS:
                raise DecisionUnavailable(
                    f"결정 모델을 쓸 수 없습니다: HTTP {e.response.status_code}"
                ) from None
            last_error = e
        # 그 밖의 오류(타임아웃·연결·잘못된 응답 등)는 재시도한다
        except Exception as e:  # noqa: BLE001
            last_error = e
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
