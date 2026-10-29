# Python (ai 레포, pytest-bdd)

[SKILL.md](SKILL.md)의 규칙을 ai 레포에서 실행하는 방법이다.

## 설치와 폴더

- 개발 의존성: `uv add --dev pytest-bdd "pytest<9.2"` (pytest-bdd 9.x)
  - pytest 9.2.0에서 pytest-bdd 9.0.0이 `'FixtureManager' object has no attribute '_arg2fixturedefs'`로 모든 시나리오가 실패한다. pytest-bdd에 수정이 올라가 있지만 아직 출시 전이다(2026-10-29 확인). 수정판이 나오면 `pytest<9.2` 제한을 푼다.
- `.feature`: `tests/features/<영역>.feature` (예: `tests/features/ai-insight.feature`)
- 연결 코드: `tests/step_defs/test_<영역>.py`. 파일 이름이 `test_`로 시작해야 pytest가 모은다.
- 여러 파일이 쓰는 공통 문장: `tests/step_defs/conftest.py`

## `@todo` 제외

pytest-bdd는 `.feature` 태그를 pytest 마커로 바꾼다. `todo`만 마커로 쓰고, 나머지 태그(TC ID 등)는 하이픈이 들어가 마커 경고를 내므로 마커로 만들지 않는다.

`pyproject.toml`:
```toml
[tool.pytest.ini_options]
addopts = "-m 'not todo'"
markers = ["todo: 아직 구현하지 않은 시나리오 (ADR-024)"]
```

`tests/conftest.py`:
```python
import pytest


def pytest_bdd_apply_tag(tag, function):
    # todo만 마커로 쓴다. TC ID 같은 태그는 하이픈 때문에 마커 경고가 나서 건너뛴다.
    if tag == "todo":
        pytest.mark.todo(function)
    return True
```

## 실행

| 목적 | 명령 |
|---|---|
| 전체 (CI와 같음, `@todo` 제외) | `uv run pytest` |
| `@todo`만 | `uv run pytest -m todo` |
| 한 영역 | `uv run pytest tests/step_defs/test_ai_insight.py` |
| 한 시나리오 | `uv run pytest -k "<시나리오 이름 일부>"` |
| 빠진 연결 코드 뼈대 출력 | `uv run pytest --generate-missing --feature tests/features` |

red 단계에서 정의되지 않은 문장은 `StepDefinitionNotFoundError`로 실패한다.

## 연결 코드 모양

```python
from pytest_bdd import given, parsers, scenarios, then, when

scenarios("../features/ai-insight.feature")


@given(parsers.parse("집계 결과의 전환율이 {rate:d}%이고"), target_fixture="aggregate")
def aggregate(rate):
    return {"conversionRate": rate}


@when(
    parsers.parse("생성된 인사이트가 전환율을 {cited:d}%로 인용하면"),
    target_fixture="result",
)
def validate(aggregate, cited):
    return validate_insight(
        aggregate, {"evidence": [{"metric": "conversionRate", "value": cited}]}
    )


@then(parsers.parse("검증 결과는 실패이고 오류 코드는 {code}다"))
def check(result, code):
    assert result.ok is False
    assert result.code == code
```

- 단계 사이의 값은 `target_fixture`로 넘긴다. 전역 변수나 모듈 상태를 쓰지 않는다.
- `scenarios()`는 연결 코드 파일마다 자기 `.feature` 하나를 가리킨다.
