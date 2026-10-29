import pytest


def pytest_bdd_apply_tag(tag, function):
    # todo만 마커로 쓴다. TC ID 같은 태그는 하이픈 때문에 마커 경고가 나서 건너뛴다.
    if tag == "todo":
        pytest.mark.todo(function)
    return True
