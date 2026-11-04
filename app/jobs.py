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

# 작업 기록에만 두고 작업 조회 응답에는 내보내지 않는 필드.
# AI 서버 API 명세 §7의 작업 조회 응답에 requestId가 없어서다(ROC-83).
INTERNAL_JOB_FIELDS = ("requestId",)
# 접수·시작·완료·실패 로그에 같은 순서로 붙여, requestId 하나로 백엔드 로그·작업 로그·LangSmith 실행을 잇는다.
# 입력·응답 원문은 로그에 넣지 않는다(ai-agent-rules).
JOB_IDS_FORMAT = "jobId=%s traceId=%s requestId=%s"


class JobFailed(Exception):
    """정해진 오류 코드로 작업을 끝낸다(예: INSIGHT_VALIDATION_FAILED). 그 밖의 예외는 INTERNAL_ERROR다.

    message와 details는 작업 조회 응답에 그대로 나가므로 응답 원문·개인정보를 넣지 않는다.
    """

    def __init__(self, code: str, message: str, details: dict) -> None:
        super().__init__(code)
        self.code = code
        self.message = message
        self.details = details


def start_job(
    background_tasks: BackgroundTasks,
    job_type: str,
    graph: CompiledStateGraph,
    graph_input: dict,
    request_id: str,
) -> dict:
    """작업을 만들고 그래프 실행을 응답 뒤로 미룬다. 접수 응답 본문을 돌려준다.

    request_id는 백엔드가 넘긴 X-Request-Id다(없으면 호출하는 쪽에서 만든다, ADR-019).
    """
    trace_id = uuid.uuid4()
    job = {
        "jobId": str(uuid.uuid4()),
        "type": job_type,
        "status": "CREATED",
        "traceId": str(trace_id),
        "requestId": request_id,
    }
    jobs[job["jobId"]] = job
    logger.info("작업 접수 " + JOB_IDS_FORMAT + " type=%s", *job_ids(job), job_type)
    background_tasks.add_task(run_job, job, graph, graph_input, trace_id)
    return {"jobId": job["jobId"], "type": job_type, "status": "CREATED"}


def job_ids(job: dict) -> tuple[str, str, str]:
    """로그에 남길 작업 식별 값(jobId, traceId, requestId)."""
    return job["jobId"], job["traceId"], job["requestId"]


def job_response(job: dict) -> dict:
    """작업 조회 응답 본문. 작업 기록에서 내부 필드를 뺀다."""
    return {key: value for key, value in job.items() if key not in INTERNAL_JOB_FIELDS}


@track_job
async def run_job(
    job: dict, graph: CompiledStateGraph, graph_input: dict, trace_id: uuid.UUID
) -> None:
    job["status"] = "RUNNING"
    logger.info("작업 시작 " + JOB_IDS_FORMAT, *job_ids(job))
    try:
        # 추적은 tracing_enabled()일 때만 켠다. 꺼져 있거나 키가 없으면 LangSmith로 보내지 않는다.
        with tracing_context(enabled=tracing_enabled()):
            job["result"] = await graph.ainvoke(graph_input, run_config(job, trace_id))
        job["status"] = "COMPLETED"
        logger.info("작업 완료 " + JOB_IDS_FORMAT, *job_ids(job))
    except JobFailed as exc:
        logger.warning(
            "작업 실패 " + JOB_IDS_FORMAT + " code=%s details=%s",
            *job_ids(job),
            exc.code,
            exc.details,
        )
        job["error"] = {
            "code": exc.code,
            "message": exc.message,
            "details": exc.details,
        }
        job["status"] = "FAILED"
    except Exception:
        logger.exception("작업 실패 " + JOB_IDS_FORMAT, *job_ids(job))
        job["error"] = {
            "code": "INTERNAL_ERROR",
            "message": "서버 내부 오류가 발생했습니다.",
            "details": {},
        }
        job["status"] = "FAILED"
