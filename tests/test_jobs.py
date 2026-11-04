import asyncio
import logging
import re
import uuid

import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient

from app.graphs.insight import insight_graph
from app.graphs.ping import ping_graph
from app.jobs import JobFailed, jobs, start_job
from app.main import app

client = TestClient(app)

REQUEST_ID = "req_from_backend"
# 입력 원문이 로그에 새지 않는지 확인하려고 넣는 표식
INPUT_MARK = "입력원문표식"


class RecordingGraph:
    """그래프 대신 실행 설정(config)을 모으고, 지정한 예외를 낸다."""

    def __init__(self, error: Exception | None = None) -> None:
        self.configs: list[dict] = []
        self.error = error

    async def ainvoke(self, graph_input: dict, config: dict) -> dict:
        self.configs.append(config)
        if self.error is not None:
            raise self.error
        return {}


def run(graph, request_id: str = REQUEST_ID) -> dict:
    tasks = BackgroundTasks()
    job_id = start_job(tasks, "ping", graph, {"message": INPUT_MARK}, request_id)[
        "jobId"
    ]
    asyncio.run(tasks())
    return jobs[job_id]


def test_job_is_running_while_graph_runs() -> None:
    seen = []

    class Graph:
        async def ainvoke(self, graph_input: dict, config: dict) -> dict:
            seen.append((jobs[job_id]["status"], str(config["run_id"])))
            return {}

    tasks = BackgroundTasks()
    job_id = start_job(tasks, "ping", Graph(), {}, REQUEST_ID)["jobId"]
    asyncio.run(tasks())

    # 실행 중에는 RUNNING이고, 그래프 실행 ID(run_id)가 traceId와 같다.
    assert seen == [("RUNNING", jobs[job_id]["traceId"])]
    assert jobs[job_id]["status"] == "COMPLETED"


def test_roc83_run_config_links_trace_id_job_and_request_id() -> None:
    graph = RecordingGraph()

    job = run(graph)

    # LangSmith 실행 ID(run_id)가 traceId이고, 메타데이터로 jobId·requestId를 찾을 수 있다.
    assert graph.configs == [
        {
            "run_id": uuid.UUID(job["traceId"]),
            "metadata": {
                "jobId": job["jobId"],
                "jobType": "ping",
                "requestId": REQUEST_ID,
            },
        }
    ]


def test_roc83_ping_stores_request_id_header_on_job() -> None:
    accepted = client.post(
        "/ai/v1/ping", json={"message": "hi"}, headers={"X-Request-Id": REQUEST_ID}
    )

    assert accepted.status_code == 202
    assert jobs[accepted.json()["jobId"]]["requestId"] == REQUEST_ID


def test_roc83_insights_passes_request_id_to_run_metadata(monkeypatch) -> None:
    graph = RecordingGraph()
    monkeypatch.setattr(insight_graph, "ainvoke", graph.ainvoke)
    body = {
        "productId": "3f2b8c1e-7d4a-4c9e-9b1a-2e6f5d8c0a17",
        "from": "2026-10-20",
        "to": "2026-11-02",
        "unit": "week",
    }

    accepted = client.post(
        "/ai/v1/insights", json=body, headers={"X-Request-Id": REQUEST_ID}
    )

    job = jobs[accepted.json()["jobId"]]
    assert job["requestId"] == REQUEST_ID
    assert graph.configs[0]["metadata"]["requestId"] == REQUEST_ID
    assert str(graph.configs[0]["run_id"]) == job["traceId"]


def test_roc83_missing_header_gets_generated_request_id(monkeypatch) -> None:
    graph = RecordingGraph()
    monkeypatch.setattr(ping_graph, "ainvoke", graph.ainvoke)

    accepted = client.post("/ai/v1/ping", json={"message": "hi"})

    # 오류 응답과 같은 규칙(ADR-019)으로 req_ + 12자리를 만들어 작업과 실행 메타데이터에 같은 값을 쓴다.
    request_id = jobs[accepted.json()["jobId"]]["requestId"]
    assert re.fullmatch(r"req_[0-9a-f]{12}", request_id)
    assert graph.configs[0]["metadata"]["requestId"] == request_id


def test_roc83_job_response_does_not_expose_request_id() -> None:
    accepted = client.post(
        "/ai/v1/ping", json={"message": "hi"}, headers={"X-Request-Id": REQUEST_ID}
    )

    # AI 서버 API 명세 §7의 작업 조회 응답에는 requestId 필드가 없다.
    job = client.get(f"/ai/v1/jobs/{accepted.json()['jobId']}").json()
    assert "requestId" not in job
    assert job["traceId"] == jobs[accepted.json()["jobId"]]["traceId"]


def ids_of(job: dict) -> str:
    return f"jobId={job['jobId']} traceId={job['traceId']} requestId={REQUEST_ID}"


def test_roc83_accept_start_complete_logs_carry_all_ids(caplog) -> None:
    caplog.set_level(logging.INFO, logger="app.jobs")

    job = run(RecordingGraph())

    messages = [record.getMessage() for record in caplog.records]
    for event in ("작업 접수", "작업 시작", "작업 완료"):
        assert [m for m in messages if m.startswith(event) and ids_of(job) in m], event
    assert INPUT_MARK not in caplog.text


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (
            JobFailed("INSIGHT_VALIDATION_FAILED", "검증 실패", {}),
            "INSIGHT_VALIDATION_FAILED",
        ),
        (RuntimeError(INPUT_MARK), "INTERNAL_ERROR"),
    ],
)
def test_roc83_failure_log_carries_all_ids(caplog, error, code) -> None:
    caplog.set_level(logging.INFO, logger="app.jobs")

    job = run(RecordingGraph(error))

    failures = [r for r in caplog.records if r.getMessage().startswith("작업 실패")]
    assert job["error"]["code"] == code
    assert len(failures) == 1
    assert ids_of(job) in failures[0].getMessage()
