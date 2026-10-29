from fastapi.testclient import TestClient
from pytest_bdd import given, parsers, scenarios, then, when

from app.main import app

scenarios("../features/example.feature")


@given("서버가 실행 중이고", target_fixture="client")
def server():
    return TestClient(app)


@when("상태 확인 주소를 부르면", target_fixture="response")
def call_health(client):
    return client.get("/health")


@then(parsers.parse("응답 상태 코드는 {code:d}이다"))
def check_status_code(response, code):
    assert response.status_code == code


@then(parsers.parse("응답의 status는 {status}다"))
def check_status(response, status):
    assert response.json()["status"] == status
