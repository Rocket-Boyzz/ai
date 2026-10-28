from fastapi.testclient import TestClient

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
