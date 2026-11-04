"""LLM 호출 공통(app/llm.py).

- ROC-88: complete_json의 response_format. 기본은 JSON 객체 모드이고, JSON 스키마를 넘기면 그대로 전달한다.
- 호출 오류 구분: 다시 해도 같은 설정 오류(400·401·403·404)와 다시 시도할 일시 오류.
  ROC-87 요소 분해와 ROC-88 트렌드 해석이 같은 기준을 쓴다(2026-11-03 사용자 결정).
"""

import asyncio
from types import SimpleNamespace

import pytest

from app import llm
from app.llm import is_config_error
from tests.llm_errors import CONFIG_ERRORS, TRANSIENT_ERRORS


@pytest.fixture
def calls(monkeypatch) -> list[dict]:
    seen: list[dict] = []

    async def fake_acompletion(**kwargs):
        seen.append(kwargs)
        message = SimpleNamespace(content='{"ok": true}')
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    monkeypatch.setattr(llm.litellm, "acompletion", fake_acompletion)
    return seen


def test_default_is_json_object_mode(calls) -> None:
    # 기존 호출자(인사이트 그래프 등)는 response_format을 넘기지 않아도 지금처럼 동작한다.
    content = asyncio.run(llm.complete_json("openai/m", "시스템", "사용자"))

    assert content == '{"ok": true}'
    assert calls[0]["response_format"] == {"type": "json_object"}
    assert calls[0]["num_retries"] == 0
    assert calls[0]["messages"][0] == {"role": "system", "content": "시스템"}


def test_json_schema_format_is_passed_through(calls) -> None:
    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {},
        "required": [],
    }
    response_format = llm.json_schema_format("trend_interpretation", schema)

    asyncio.run(
        llm.complete_json(
            "openai/m", "시스템", "사용자", response_format=response_format
        )
    )

    assert calls[0]["response_format"] == {
        "type": "json_schema",
        "json_schema": {
            "name": "trend_interpretation",
            "schema": schema,
            "strict": True,
        },
    }


@pytest.mark.parametrize("kind", CONFIG_ERRORS)
def test_config_errors_are_detected(kind: str) -> None:
    assert is_config_error(CONFIG_ERRORS[kind]()) is True


@pytest.mark.parametrize("kind", TRANSIENT_ERRORS)
def test_transient_errors_are_not_config_errors(kind: str) -> None:
    assert is_config_error(TRANSIENT_ERRORS[kind]()) is False
