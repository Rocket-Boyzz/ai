"""ROC-193: /ai/v1/ 요청은 AI_SERVICE_TOKEN과 같은 Bearer 토큰이 있어야 한다. 값이 비면 검증하지 않는다.

TC 시나리오 없음: ROC-193 — /ai/v1/ 요청의 Bearer 토큰 검증(없거나 틀리면 401, /health·/metrics 제외)
"""

import importlib
import logging

import pytest
from fastapi.testclient import TestClient

from app import settings
from app.main import app
from app.metrics import UNMATCHED_PATH

TOKEN = "secret-token-for-test"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
client = TestClient(app)


@pytest.fixture
def token_on(monkeypatch) -> None:
    monkeypatch.setattr(settings, "AI_SERVICE_TOKEN", TOKEN)


def assert_unauthorized(response, request_id: str) -> None:
    assert response.status_code == 401
    assert response.json() == {
        "error": {
            "code": "UNAUTHORIZED",
            "message": "서비스 인증에 실패했습니다.",
            "requestId": request_id,
            "details": {},
        }
    }
    assert TOKEN not in response.text


def test_valid_token_keeps_existing_behavior(token_on) -> None:
    accepted = client.post("/ai/v1/ping", json={"message": "hi"}, headers=AUTH)
    missing = client.get("/ai/v1/jobs/unknown", headers=AUTH)

    assert accepted.status_code == 202
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "JOB_NOT_FOUND"


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong-token"},
        {"Authorization": f"Basic {TOKEN}"},
        {"Authorization": "Bearer"},
        {"Authorization": "Bearer "},
        {"Authorization": TOKEN},
    ],
)
def test_missing_or_wrong_token_returns_401(token_on, headers) -> None:
    response = client.post(
        "/ai/v1/ping",
        json={"message": "hi"},
        headers={**headers, "X-Request-Id": "req_from_backend"},
    )

    assert_unauthorized(response, "req_from_backend")


def test_unauthorized_without_request_id_creates_one(token_on) -> None:
    response = client.get("/ai/v1/jobs/unknown")

    assert response.status_code == 401
    assert response.json()["error"]["requestId"].startswith("req_")


def test_unknown_path_and_invalid_body_return_401_before_routing(token_on) -> None:
    unknown = client.get("/ai/v1/없는경로", headers={"X-Request-Id": "req_a"})
    invalid = client.post("/ai/v1/ping", json={}, headers={"X-Request-Id": "req_b"})

    assert_unauthorized(unknown, "req_a")
    assert_unauthorized(invalid, "req_b")


def test_health_and_metrics_need_no_token(token_on) -> None:
    assert client.get("/health").status_code == 200
    assert client.get("/metrics").status_code == 200


def test_unauthorized_is_counted_in_http_metrics(token_on) -> None:
    key = f'http_requests_total{{method="GET",path="{UNMATCHED_PATH}",status="401"}}'

    def count() -> float:
        for line in client.get("/metrics").text.splitlines():
            if line.startswith(key):
                return float(line.split()[-1])
        return 0.0

    before = count()
    client.get("/ai/v1/jobs/unknown")

    assert count() == before + 1


def test_unauthorized_log_has_no_token_value(token_on, caplog) -> None:
    with caplog.at_level(logging.DEBUG):
        client.get(
            "/ai/v1/jobs/unknown",
            headers={"Authorization": "Bearer leaked-value-123", "X-Request-Id": "r1"},
        )

    assert "leaked-value-123" not in caplog.text
    assert TOKEN not in caplog.text
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_empty_token_skips_verification() -> None:
    assert client.get("/ai/v1/jobs/unknown").status_code == 404
    assert client.post("/ai/v1/ping", json={"message": "hi"}).status_code == 202


def test_empty_token_logs_warning_once_at_startup(caplog) -> None:
    with caplog.at_level(logging.WARNING), TestClient(app) as started:
        started.get("/ai/v1/jobs/unknown")
        started.get("/ai/v1/jobs/unknown")

    warnings = [r for r in caplog.records if "AI_SERVICE_TOKEN" in r.getMessage()]
    assert len(warnings) == 1


def test_set_token_logs_no_startup_warning(token_on, caplog) -> None:
    with caplog.at_level(logging.WARNING), TestClient(app):
        pass

    assert "AI_SERVICE_TOKEN" not in caplog.text


@pytest.mark.parametrize("path", ["/ai/v1/ping", "/x/ai/v1/ping"])
def test_root_path_does_not_bypass_verification(token_on, path) -> None:
    rooted = TestClient(app, root_path="/x")

    denied = rooted.post(
        path, json={"message": "hi"}, headers={"X-Request-Id": "req_root"}
    )
    allowed = rooted.post(path, json={"message": "hi"}, headers=AUTH)

    assert_unauthorized(denied, "req_root")
    assert allowed.status_code == 202


def test_blank_token_is_treated_as_empty(monkeypatch) -> None:
    monkeypatch.setenv("AI_SERVICE_TOKEN", "   ")

    assert importlib.reload(settings).AI_SERVICE_TOKEN == ""


def test_settings_reads_token_from_env(monkeypatch) -> None:
    monkeypatch.setenv("AI_SERVICE_TOKEN", "from-env")
    assert importlib.reload(settings).AI_SERVICE_TOKEN == "from-env"

    monkeypatch.setenv("AI_SERVICE_TOKEN", "")
    assert importlib.reload(settings).AI_SERVICE_TOKEN == ""


def teardown_module() -> None:
    importlib.reload(settings)
