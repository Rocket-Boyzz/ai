"""여러 .feature가 같이 쓰는 문장의 연결 코드(bdd-test python.md).

요청을 보내는 When은 target_fixture="outcome"으로 접수 응답(outcome.response)을 넘긴다.
"""

from types import SimpleNamespace

from pytest_bdd import parsers, then


@then(parsers.parse("응답 상태 코드는 {status:d}이다"))
def status_code(outcome: SimpleNamespace, status: int) -> None:
    assert outcome.response.status_code == status, outcome.response.text
