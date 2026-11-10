import pytest
from langsmith import utils as ls_utils


def pytest_bdd_apply_tag(tag, function):
    # todo만 마커로 쓴다. TC ID 같은 태그는 하이픈 때문에 마커 경고가 나서 건너뛴다.
    if tag == "todo":
        pytest.mark.todo(function)
    return True


@pytest.fixture(autouse=True)
def clean_langsmith_env(monkeypatch):
    """개발자 셸에 추적 키가 있어도 테스트가 LangSmith로 전송하지 않게 비운다(ROC-82)."""
    for name in (
        "LANGSMITH_TRACING",
        "LANGSMITH_API_KEY",
        "LANGCHAIN_TRACING_V2",
        "LANGCHAIN_TRACING",
        "LANGCHAIN_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    # langsmith가 환경변수 값을 캐시하므로 테스트마다 비운다.
    ls_utils.get_env_var.cache_clear()
    yield
    ls_utils.get_env_var.cache_clear()


@pytest.fixture(autouse=True)
def budget_file(monkeypatch, tmp_path):
    """테스트의 LLM 사용량은 임시 파일에 센다(ROC-77). 저장소의 var/에 쓰지 않는다."""
    from app import settings

    monkeypatch.setattr(settings, "AI_BUDGET_FILE", str(tmp_path / "ai_budget.json"))


@pytest.fixture(autouse=True)
def empty_service_token(monkeypatch):
    """개발자 셸에 AI_SERVICE_TOKEN이 있어도 기존 테스트는 검증 없이 돈다(ROC-193).

    토큰 검증을 확인하는 테스트는 이 값을 직접 바꾼다.
    """
    from app import settings

    monkeypatch.setattr(settings, "AI_SERVICE_TOKEN", "")
