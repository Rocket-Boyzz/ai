"""ROC-82: LangSmith 실행 추적 연결. 실제 LangSmith로는 아무것도 보내지 않는다."""

import asyncio
import socket
import uuid

import pytest
from fastapi import BackgroundTasks
from langchain_core.tracers.base import BaseTracer
from langchain_core.tracers.langchain import wait_for_all_tracers
from langsmith import utils as ls_utils

from app.graphs.ping import ping_graph
from app.jobs import start_job
from app.tracing import run_config, tracing_enabled

JOB = {"jobId": "job-1", "type": "ping", "requestId": "req_from_backend"}


class RunRecorder(BaseTracer):
    """LangSmith 대신 실행(run)을 메모리에 모으는 추적기."""

    def __init__(self) -> None:
        super().__init__()
        self.runs = []

    def _persist_run(self, run) -> None:
        pass

    def _on_run_create(self, run) -> None:
        self.runs.append(run)


def test_roc82_run_config_carries_trace_id_and_job_metadata() -> None:
    trace_id = uuid.uuid4()

    config = run_config(JOB, trace_id)

    assert config == {
        "run_id": trace_id,
        "metadata": {
            "jobId": "job-1",
            "jobType": "ping",
            "requestId": "req_from_backend",
        },
    }


def test_roc82_graph_run_uses_trace_id_as_root_run_id() -> None:
    trace_id = uuid.uuid4()
    recorder = RunRecorder()

    asyncio.run(
        ping_graph.ainvoke(
            {"message": "hi"},
            {**run_config(JOB, trace_id), "callbacks": [recorder]},
        )
    )

    root = recorder.runs[0]
    assert root.id == trace_id
    assert root.trace_id == trace_id
    assert root.metadata["jobId"] == "job-1"
    # 노드 단계도 같은 추적의 하위 실행으로 남는다.
    steps = [run for run in recorder.runs if run.name == "respond"]
    assert [step.parent_run_id for step in steps] == [trace_id]


@pytest.mark.parametrize(
    ("tracing", "api_key", "expected"),
    [
        (None, None, False),
        ("true", None, False),
        (None, "key", False),
        ("false", "key", False),
        ("true", "key", True),
    ],
)
def test_roc82_tracing_needs_both_flag_and_api_key(
    monkeypatch, tracing, api_key, expected
) -> None:
    if tracing is not None:
        monkeypatch.setenv("LANGSMITH_TRACING", tracing)
    if api_key is not None:
        monkeypatch.setenv("LANGSMITH_API_KEY", api_key)

    assert tracing_enabled() is expected


@pytest.mark.parametrize(
    ("tracing", "api_key", "expected"),
    [(None, None, False), ("true", None, False), ("true", "key", True)],
)
def test_roc82_run_job_turns_tracing_on_only_with_flag_and_key(
    monkeypatch, tracing, api_key, expected
) -> None:
    seen = []

    class Graph:
        # LangChain을 거치지 않는 가짜 그래프라 추적기도 네트워크도 쓰지 않는다.
        async def ainvoke(self, graph_input: dict, config: dict) -> dict:
            seen.append(ls_utils.tracing_is_enabled())
            return {}

    if tracing is not None:
        monkeypatch.setenv("LANGSMITH_TRACING", tracing)
    if api_key is not None:
        monkeypatch.setenv("LANGSMITH_API_KEY", api_key)

    tasks = BackgroundTasks()
    start_job(tasks, "ping", Graph(), {}, "req_from_backend")
    asyncio.run(tasks())

    assert seen == [expected]


@pytest.mark.parametrize("tracing", [None, "true"])
def test_roc82_no_external_call_without_api_key(monkeypatch, tracing) -> None:
    if tracing is not None:
        # 추적은 켰지만 키가 없는 설정에서도 LangSmith로 접속하지 않아야 한다.
        monkeypatch.setenv("LANGSMITH_TRACING", tracing)
    lookups: list[str] = []

    def record_lookup(host, *args, **kwargs):
        lookups.append(host)
        raise socket.gaierror("테스트에서는 외부 접속을 막는다")

    monkeypatch.setattr(socket, "getaddrinfo", record_lookup)

    tasks = BackgroundTasks()
    start_job(tasks, "ping", ping_graph, {"message": "hi"}, "req_from_backend")
    asyncio.run(tasks())
    wait_for_all_tracers()

    assert lookups == []
