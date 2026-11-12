"""여러 .feature가 같이 쓰는 문장의 연결 코드(bdd-test python.md).

요청을 보내는 When은 target_fixture="outcome"으로 접수 응답(outcome.response)을 넘긴다.
"""

from types import SimpleNamespace

from pytest_bdd import given, parsers, then

from app import budget, settings


@then(parsers.parse("응답 상태 코드는 {status:d}이다"))
def status_code(outcome: SimpleNamespace, status: int) -> None:
    assert outcome.response.status_code == status, outcome.response.text


@then(parsers.re(r"오류 코드는 (?P<code>[A-Z][A-Z_]*)다"))
def response_error_code(outcome: SimpleNamespace, code: str) -> None:
    # 글자가 대문자·밑줄뿐인 코드만 받는다. "…이다"로 끝나는 문장은 각 연결 코드 파일의 문장이 받는다.
    assert outcome.response.json()["error"]["code"] == code


@given(parsers.parse("월 AI 예산 상한이 {limit:g}달러이고"))
def set_monthly_budget(monkeypatch, limit: float) -> None:
    monkeypatch.setattr(settings, "AI_MONTHLY_BUDGET_USD", limit)


@given(parsers.parse("이번 달 누적 AI 비용이 {spent:g}달러이고"))
def set_month_cost(spent: float) -> None:
    """예산 파일은 테스트마다 비어 있다(tests/conftest.py). LLM 호출 한 번으로 그만큼 쓴 것으로 둔다."""
    budget.record({"input_tokens": 0, "output_tokens": 0, "total_cost": spent})
    assert budget.month_usage()["costUsd"] == spent


@then(parsers.re(r"작업 오류 코드는 (?P<code>[A-Z][A-Z_]*)다"))
def job_error_code(outcome: SimpleNamespace, code: str) -> None:
    assert outcome.job is not None, outcome.response.text
    assert outcome.job["error"]["code"] == code
