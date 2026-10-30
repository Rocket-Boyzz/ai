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
