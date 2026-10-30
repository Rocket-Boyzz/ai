"""OpenAI Decisions API 호출 (POST /v1/decisions).

카테고리 분류는 문장을 생성하지 않고 선택지별 확률과 confidence를 받아야 해서 Decisions API를 쓴다.
ai-agent-rules의 "LLM 호출은 LiteLLM으로 통일"의 예외다(2026-10-30 결정, ROC-162·ROC-86).
"""

import os
from dataclasses import dataclass

DEFAULT_MODEL = "gpt-6-luna"
# LLM 오류는 최대 2회 재시도한다(최초 포함 3번, ai-agent-rules)
MAX_ATTEMPTS = 3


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


def default_client():
    import openai

    if not os.getenv("OPENAI_API_KEY"):
        raise DecisionUnavailable("OPENAI_API_KEY가 설정되지 않았습니다")
    return openai.OpenAI()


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
            response = client.decisions.create(**request)
            break
        except Exception as e:  # 인증·권한 오류는 다시 해도 같으므로 바로 멈춘다
            if type(e).__name__ in ("AuthenticationError", "PermissionDeniedError"):
                raise DecisionUnavailable(
                    f"결정 모델을 쓸 수 없습니다: {type(e).__name__}"
                ) from e
            last_error = e
    else:
        raise DecisionUnavailable(
            f"결정 모델 호출이 {MAX_ATTEMPTS}번 모두 실패했습니다"
        ) from last_error

    answer = {a.name: a for a in response.answers}["category"]
    if answer.type == "refusal":
        return ChoiceAnswer(
            choice=None, confidence=None, probabilities={}, refused=True
        )
    return ChoiceAnswer(
        choice=str(answer.choice),
        confidence=answer.confidence,
        probabilities={str(p.value): p.probability for p in answer.probabilities},
    )
