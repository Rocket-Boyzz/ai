from fastapi.testclient import TestClient

from app.graphs.ping import ping_graph
from app.main import app

client = TestClient(app)


def test_health() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ping_job_completes() -> None:
    accepted = client.post("/ai/v1/ping", json={"message": "hi"})
    job_id = accepted.json()["jobId"]
    job = client.get(f"/ai/v1/jobs/{job_id}")

    assert accepted.status_code == 202
    assert accepted.json() == {"jobId": job_id, "type": "ping", "status": "CREATED"}
    assert job.status_code == 200
    assert job.json() == {
        "jobId": job_id,
        "type": "ping",
        "status": "COMPLETED",
        "traceId": job.json()["traceId"],
        "result": {"reply": "pong: hi"},
    }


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


def test_graph_failure_marks_job_failed(monkeypatch) -> None:
    async def fail(*_):
        raise RuntimeError("graph failed")

    monkeypatch.setattr(ping_graph, "ainvoke", fail)
    job_id = client.post("/ai/v1/ping", json={"message": "hi"}).json()["jobId"]
    job = client.get(f"/ai/v1/jobs/{job_id}").json()

    assert job["status"] == "FAILED"
    assert job["error"]["code"] == "INTERNAL_ERROR"
    assert "result" not in job


def test_unknown_job_returns_not_found() -> None:
    response = client.get(
        "/ai/v1/jobs/unknown", headers={"X-Request-Id": "req_from_backend"}
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "JOB_NOT_FOUND"
    assert response.json()["error"]["requestId"] == "req_from_backend"
