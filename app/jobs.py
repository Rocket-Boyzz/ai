"""AI 비동기 작업(ADR-013). 요청에는 202와 jobId로 바로 응답하고, 그래프는 응답 뒤에 실행한다."""

import logging
import uuid

from fastapi import BackgroundTasks
from langgraph.graph.state import CompiledStateGraph
from langsmith import tracing_context

from app.metrics import track_job
from app.tracing import run_config, tracing_enabled

logger = logging.getLogger(__name__)

# 작업은 프로세스 메모리에만 보관한다(Redis는 쓰지 않기로 함).
# ponytail: 재시작하면 사라지고, 워커가 여럿이면 다른 워커의 작업을 못 찾으므로 워커는 하나로 띄운다.
# 끝난 작업도 지우지 않는다. 메모리가 문제가 되면 오래된 작업부터 지운다.
jobs: dict[str, dict] = {}


def start_job(
    background_tasks: BackgroundTasks,
    job_type: str,
    graph: CompiledStateGraph,
    graph_input: dict,
) -> dict:
    """작업을 만들고 그래프 실행을 응답 뒤로 미룬다. 접수 응답 본문을 돌려준다."""
    trace_id = uuid.uuid4()
    job = {
        "jobId": str(uuid.uuid4()),
        "type": job_type,
        "status": "CREATED",
        "traceId": str(trace_id),
    }
    jobs[job["jobId"]] = job
    background_tasks.add_task(run_job, job, graph, graph_input, trace_id)
    return {"jobId": job["jobId"], "type": job_type, "status": "CREATED"}


@track_job
async def run_job(
    job: dict, graph: CompiledStateGraph, graph_input: dict, trace_id: uuid.UUID
) -> None:
    job["status"] = "RUNNING"
    try:
        # 추적은 tracing_enabled()일 때만 켠다. 꺼져 있거나 키가 없으면 LangSmith로 보내지 않는다.
        with tracing_context(enabled=tracing_enabled()):
            job["result"] = await graph.ainvoke(graph_input, run_config(job, trace_id))
        job["status"] = "COMPLETED"
    except Exception:
        logger.exception("작업 실패 jobId=%s", job["jobId"])
        job["error"] = {
            "code": "INTERNAL_ERROR",
            "message": "서버 내부 오류가 발생했습니다.",
            "details": {},
        }
        job["status"] = "FAILED"
