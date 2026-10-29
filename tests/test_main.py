from fastapi.testclient import TestClient

from app.graphs.ping import ping_graph
from app.main import app

client = TestClient(app)


def test_health() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ping_runs_graph() -> None:
    response = client.post("/ai/v1/ping", json={"message": "hi"})

    assert response.status_code == 200
    assert response.json() == {"reply": "pong: hi"}


def test_invalid_input_returns_common_error() -> None:
    response = client.post(
        "/ai/v1/ping", json={}, headers={"X-Request-Id": "req_from_backend"}
    )

    assert response.status_code == 400
    assert response.json() == {
        "error": {
            "code": "INVALID_INPUT",
            "message": "입력 값을 확인해 주세요.",
            "requestId": "req_from_backend",
            "details": {"fields": [{"field": "message", "reason": "Field required"}]},
        }
    }


def test_unknown_path_returns_common_error() -> None:
    response = client.get("/ai/v1/unknown")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"
    assert response.json()["error"]["requestId"].startswith("req_")


def test_graph_failure_returns_internal_error(monkeypatch) -> None:
    async def fail(_):
        raise RuntimeError("graph failed")

    monkeypatch.setattr(ping_graph, "ainvoke", fail)
    response = TestClient(app, raise_server_exceptions=False).post(
        "/ai/v1/ping",
        json={"message": "hi"},
        headers={"X-Request-Id": "req_from_backend"},
    )

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert response.json()["error"]["requestId"] == "req_from_backend"
