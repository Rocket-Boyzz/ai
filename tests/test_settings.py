"""ROC-92: 모델명·타임아웃 설정은 환경 변수로 바꾸고, 값이 비어 있으면 기본값을 쓴다."""

import importlib

from app import settings


def test_empty_env_values_fall_back_to_defaults(monkeypatch) -> None:
    monkeypatch.setenv("INSIGHT_MODEL", "")
    monkeypatch.setenv("IDEA_MODEL", "")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "")

    reloaded = importlib.reload(settings)

    assert reloaded.INSIGHT_MODEL == "openai/gpt-5-mini"
    assert reloaded.IDEA_MODEL == "openai/gpt-5-mini"
    assert reloaded.LLM_TIMEOUT_SECONDS == 60


def test_env_values_override_defaults(monkeypatch) -> None:
    monkeypatch.setenv("INSIGHT_MODEL", "openai/gpt-5")
    monkeypatch.setenv("IDEA_MODEL", "openai/gpt-5-nano")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "30")

    reloaded = importlib.reload(settings)

    assert reloaded.INSIGHT_MODEL == "openai/gpt-5"
    assert reloaded.IDEA_MODEL == "openai/gpt-5-nano"
    assert reloaded.LLM_TIMEOUT_SECONDS == 30


def teardown_module() -> None:
    # 다른 테스트가 실제 환경 기준 설정을 보도록 되돌린다.
    importlib.reload(settings)
