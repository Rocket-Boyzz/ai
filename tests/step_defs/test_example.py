from fastapi.testclient import TestClient
from pytest_bdd import parsers, scenarios, then, when

from app.main import app

scenarios("../features/example.feature")


@when("상태 확인 주소를 부르면", target_fixture="response")
def call_health():
    return TestClient(app).get("/health")


@then(parsers.parse("응답 상태 코드는 {code:d}이다"))
def check_status_code(response, code):
    assert response.status_code == code


@then(parsers.parse("응답의 status는 {status}다"))
def check_status(response, status):
    assert response.json()["status"] == status
