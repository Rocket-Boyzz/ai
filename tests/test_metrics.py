"""ROC-81: Prometheus 메트릭 노출. 이 동작에 해당하는 .feature 시나리오는 아직 없어 일반 단위 테스트로 둔다."""

import asyncio

from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY
from prometheus_client.parser import text_string_to_metric_families

from app.graphs.ping import ping_graph
from app.jobs import start_job
from app.main import app

client = TestClient(app)
# 처리되지 않은 예외도 500으로 세는지 보려고, 예외를 테스트로 다시 던지지 않는 클라이언트를 따로 둔다.
lenient_client = TestClient(app, raise_server_exceptions=False)


def scrape(test_client: TestClient = client) -> dict[tuple, float]:
    """`/metrics` 응답을 {(샘플 이름, 라벨 항목들): 값}으로 읽는다."""
    text = test_client.get("/metrics").text
    return {
        (sample.name, frozenset(sample.labels.items())): sample.value
        for family in text_string_to_metric_families(text)
        for sample in family.samples
    }


def value(name: str, **labels: str) -> float:
    return scrape().get((name, frozenset(labels.items())), 0.0)


def in_registry(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


def test_metrics_endpoint_returns_prometheus_text() -> None:
    response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "# TYPE http_requests_total counter" in response.text


def test_request_count_increases_after_request() -> None:
    labels = {"method": "GET", "path": "/health", "status": "200"}
    before = value("http_requests_total", **labels)
    before_duration = value(
        "http_request_duration_seconds_count", method="GET", path="/health"
    )

    client.get("/health")

    assert value("http_requests_total", **labels) == before + 1
    assert (
        value("http_request_duration_seconds_count", method="GET", path="/health")
        == before_duration + 1
    )


def test_path_label_is_route_template() -> None:
    labels = {"method": "GET", "path": "/ai/v1/jobs/{job_id}", "status": "404"}
    before = value("http_requests_total", **labels)

    client.get("/ai/v1/jobs/job-id-that-must-not-be-a-label")

    assert value("http_requests_total", **labels) == before + 1
    assert "job-id-that-must-not-be-a-label" not in client.get("/metrics").text


def test_unknown_path_is_grouped_as_unmatched() -> None:
    labels = {"method": "GET", "path": "unmatched", "status": "404"}
    before = value("http_requests_total", **labels)

    client.get("/scanner/random-path-1")
    client.get("/scanner/random-path-2")

    assert value("http_requests_total", **labels) == before + 2
    assert "random-path" not in client.get("/metrics").text


def test_unhandled_exception_is_counted_as_500(monkeypatch) -> None:
    class ExplodingJobs:
        def get(self, _):
            raise RuntimeError("boom")

    monkeypatch.setattr("app.main.jobs", ExplodingJobs())
    labels = {"method": "GET", "path": "/ai/v1/jobs/{job_id}", "status": "500"}
    before = value("http_requests_total", **labels)

    response = lenient_client.get("/ai/v1/jobs/any")

    assert response.status_code == 500
    assert value("http_requests_total", **labels) == before + 1


def test_http_duration_excludes_job_run_time(monkeypatch) -> None:
    async def slow(*_):
        await asyncio.sleep(0.3)
        return {}

    monkeypatch.setattr(ping_graph, "ainvoke", slow)
    http_before = value(
        "http_request_duration_seconds_sum", method="POST", path="/ai/v1/ping"
    )
    job_before = value("ai_job_duration_seconds_sum", type="ping")

    client.post("/ai/v1/ping", json={"message": "hi"})

    # 접수 응답(202)은 바로 나가고, 느린 그래프 실행 시간은 작업 처리 시간에만 잡힌다.
    http_seconds = (
        value("http_request_duration_seconds_sum", method="POST", path="/ai/v1/ping")
        - http_before
    )
    job_seconds = value("ai_job_duration_seconds_sum", type="ping") - job_before
    assert http_seconds < 0.1
    assert job_seconds >= 0.3


def test_labels_do_not_contain_job_id_or_trace_id() -> None:
    accepted = client.post("/ai/v1/ping", json={"message": "hi"}).json()
    trace_id = client.get(f"/ai/v1/jobs/{accepted['jobId']}").json()["traceId"]

    response = client.get("/metrics")
    body = response.text

    # 작업 지표가 실제로 있는데도 식별자는 어디에도 없어야 한다.
    assert response.status_code == 200
    assert "ai_jobs_total" in body
    assert accepted["jobId"] not in body
    assert trace_id not in body


def test_job_in_progress_gauge_rises_while_running_and_falls_after() -> None:
    seen = []

    class Graph:
        async def ainvoke(self, graph_input: dict, config: dict) -> dict:
            seen.append(in_registry("ai_jobs_in_progress", type="gauge-test"))
            return {}

    tasks = BackgroundTasks()
    start_job(tasks, "gauge-test", Graph(), {}, "req_from_backend")
    assert in_registry("ai_jobs_in_progress", type="gauge-test") == 0

    asyncio.run(tasks())

    assert seen == [1]
    assert in_registry("ai_jobs_in_progress", type="gauge-test") == 0


def test_completed_job_is_counted_with_duration() -> None:
    before = value("ai_jobs_total", type="ping", status="COMPLETED")
    before_duration = value("ai_job_duration_seconds_count", type="ping")

    client.post("/ai/v1/ping", json={"message": "hi"})

    assert value("ai_jobs_total", type="ping", status="COMPLETED") == before + 1
    assert value("ai_job_duration_seconds_count", type="ping") == before_duration + 1


def test_failed_job_is_counted_as_failed(monkeypatch) -> None:
    async def fail(*_):
        raise RuntimeError("graph failed")

    monkeypatch.setattr(ping_graph, "ainvoke", fail)
    failed = value("ai_jobs_total", type="ping", status="FAILED")
    completed = value("ai_jobs_total", type="ping", status="COMPLETED")
    before_duration = value("ai_job_duration_seconds_count", type="ping")

    client.post("/ai/v1/ping", json={"message": "hi"})

    assert value("ai_jobs_total", type="ping", status="FAILED") == failed + 1
    assert value("ai_jobs_total", type="ping", status="COMPLETED") == completed
    assert in_registry("ai_jobs_in_progress", type="ping") == 0
    # 실패한 작업의 처리 시간도 잰다.
    assert value("ai_job_duration_seconds_count", type="ping") == before_duration + 1
