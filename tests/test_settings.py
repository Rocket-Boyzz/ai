"""ROC-92: 모델명·타임아웃 설정은 환경 변수로 바꾸고, 값이 비어 있으면 기본값을 쓴다."""

import importlib

from app import settings


def test_empty_env_values_fall_back_to_defaults(monkeypatch) -> None:
    monkeypatch.setenv("INSIGHT_MODEL", "")
    monkeypatch.setenv("IDEA_MODEL", "")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "")

    reloaded = importlib.reload(settings)

    assert reloaded.INSIGHT_MODEL == "openai/gpt-6-luna"
    assert reloaded.IDEA_MODEL == "openai/gpt-6-luna"
    assert reloaded.LLM_TIMEOUT_SECONDS == 60


def test_every_llm_model_defaults_to_gpt_6_luna(monkeypatch) -> None:
    # 2026-11-05 사용자 결정: 비워 두면 모든 LLM이 gpt-6-luna, 트렌드 해석은 생각 정도를 보내지 않는다.
    for name in (
        "INSIGHT_MODEL",
        "IDEA_MODEL",
        "TREND_MODEL",
        "INTRO_DRAFT_MODEL",
        "INTRO_CHECK_MODEL",
        "TREND_REASONING_EFFORT",
    ):
        monkeypatch.setenv(name, "")

    reloaded = importlib.reload(settings)

    for model in (
        reloaded.INSIGHT_MODEL,
        reloaded.IDEA_MODEL,
        reloaded.TREND_MODEL,
        reloaded.INTRO_DRAFT_MODEL,
        reloaded.INTRO_CHECK_MODEL,
    ):
        assert model == "openai/gpt-6-luna"
    assert reloaded.TREND_REASONING_EFFORT == "none"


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
