"""LLM 호출 오류 구분: 다시 해도 같은 설정 오류(400·401·403·404)와 다시 시도할 일시 오류.

ROC-87 요소 분해와 ROC-88 트렌드 해석이 같은 기준을 쓴다(2026-11-03 사용자 결정).
"""

import pytest

from app.llm import is_config_error
from tests.llm_errors import CONFIG_ERRORS, TRANSIENT_ERRORS


@pytest.mark.parametrize("kind", CONFIG_ERRORS)
def test_config_errors_are_detected(kind: str) -> None:
    assert is_config_error(CONFIG_ERRORS[kind]()) is True


@pytest.mark.parametrize("kind", TRANSIENT_ERRORS)
def test_transient_errors_are_not_config_errors(kind: str) -> None:
    assert is_config_error(TRANSIENT_ERRORS[kind]()) is False
