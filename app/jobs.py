"""AI 비동기 작업(ADR-013). 요청에는 202와 jobId로 바로 응답하고, 그래프는 응답 뒤에 실행한다.

멈췄다 이어 가는 작업(1차 분석, 2026-11-04 결정):
- 그래프가 interrupt로 멈추면 작업은 WAITING이 되고, 멈출 때 낸 값(1차 결과)을 result에 둔다.
- 백엔드가 이어 갈 값을 보내면 resume_job이 상태를 바로 RUNNING으로 바꾸고(같은 작업을 두 번 이어 가지 못한다)
  멈춘 곳부터 다시 실행한다.
- WAITING은 IDEA_WAIT_TTL_SECONDS가 지나면 FAILED(WAIT_EXPIRED)가 된다. 작업 조회·이어 가기·새 작업 접수 때 확인한다.
- 끝난(COMPLETED·FAILED) 작업의 그래프 상태(체크포인트)는 지운다. 작업 결과는 jobs에 남는다.
- 이미지 작업(image_draft, ROC-302)은 결과에 이미지 base64가 실려 jobs에 쌓이면 메모리가 커지므로, 끝난 뒤
  IMAGE_RESULT_TTL_SECONDS가 지나면 result를 지우고 FAILED(RESULT_EXPIRED)로 바꾼다. WAITING 만료와 같은 자리
  (작업 조회·새 작업 접수 때, expire_if_due)에서 확인한다. 지금 몇 초 뒤인지는 resultExpiresAt에 적고 응답에는 넣지 않는다.
- FAILED 작업에는 다른 작업처럼 error만 둔다. 이어 간 뒤 실패해도 1차 결과(result)는 지운다(백엔드는 WAITING 때 받았다).
"""

import logging
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import BackgroundTasks
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from langsmith import tracing_context

from app import budget, settings
from app.log_context import job_logging
from app.metrics import track_job
from app.tracing import install_redacting_client, run_config, tracing_enabled

logger = logging.getLogger(__name__)

# 작업은 프로세스 메모리에만 보관한다(Redis는 쓰지 않기로 함).
# ponytail: 재시작하면 사라지고, 워커가 여럿이면 다른 워커의 작업을 못 찾으므로 워커는 하나로 띄운다.
# 끝난 작업도 지우지 않는다. 메모리가 문제가 되면 오래된 작업부터 지운다.
jobs: dict[str, dict] = {}
# 멈췄다 이어 가는 그래프의 상태 보관소. 작업과 같이 프로세스 메모리에만 둔다(thread_id = jobId).
checkpointer = InMemorySaver()

WAIT_EXPIRED = (
    "WAIT_EXPIRED",
    "네이버 조회 결과를 기다리는 시간이 지났습니다. 1차 분석부터 다시 요청해 주세요.",
)
RESULT_EXPIRED = (
    "RESULT_EXPIRED",
    "결과 보관 시간이 지나 이미지를 지웠습니다.",
)
# 결과에 이미지가 실려 보관 시간(IMAGE_RESULT_TTL_SECONDS)이 있는 작업 종류
IMAGE_JOB_TYPE = "image_draft"


class JobFailed(Exception):
    """정해진 오류 코드로 작업을 끝낸다(예: INSIGHT_VALIDATION_FAILED). 그 밖의 예외는 INTERNAL_ERROR다.

    message와 details는 작업 조회 응답에 그대로 나가므로 응답 원문·개인정보를 넣지 않는다.
    """

    def __init__(self, code: str, message: str, details: dict) -> None:
        super().__init__(code)
        self.code = code
        self.message = message
        self.details = details


def job_ids(job: dict) -> str:
    """작업 로그에 남기는 식별 값. 입력·응답 원문은 넣지 않는다(ROC-83)."""
    return (
        f"jobId={job['jobId']} type={job['type']} traceId={job['traceId']} "
        f"requestId={job.get('requestId', '-')}"
    )


def thread_config(job_id: str) -> dict:
    return {"configurable": {"thread_id": job_id}}


def start_job(
    background_tasks: BackgroundTasks,
    job_type: str,
    graph: CompiledStateGraph,
    graph_input: dict,
    request_id: str | None = None,
) -> dict:
    """작업을 만들고 그래프 실행을 응답 뒤로 미룬다. 접수 응답 본문을 돌려준다.

    request_id는 백엔드가 넘긴 X-Request-Id다(ROC-83). 작업 기록·LangSmith 메타데이터·작업 로그에 남겨
    requestId 하나로 백엔드 로그 → AI 작업(jobId·traceId) → LangSmith 실행을 찾게 한다. 작업 조회 응답에는 넣지 않는다.
    """
    expire_waiting()
    trace_id = uuid.uuid4()
    job = {
        "jobId": str(uuid.uuid4()),
        "type": job_type,
        "status": "CREATED",
        "traceId": str(trace_id),
    }
    if request_id:
        job["requestId"] = request_id
    jobs[job["jobId"]] = job
    logger.info("작업 접수 %s", job_ids(job))
    background_tasks.add_task(run_job, job, graph, graph_input, trace_id)
    return {"jobId": job["jobId"], "type": job_type, "status": "CREATED"}


def resume_job(
    background_tasks: BackgroundTasks,
    job: dict,
    graph: CompiledStateGraph,
    value: dict,
    request_id: str | None = None,
) -> dict:
    """WAITING 작업을 value로 이어 간다. 부르는 쪽이 WAITING인지 확인하고, 확인과 이 호출 사이에 await를 두지 않는다.

    traceId는 이어 간 실행의 것으로 바꾼다(LangSmith 실행 ID는 실행마다 달라야 한다).
    """
    trace_id = uuid.uuid4()
    job["status"] = "RUNNING"
    job["traceId"] = str(trace_id)
    job.pop("expiresAt", None)
    # 이어 가기 요청의 requestId는 따로 둔다(작업의 requestId는 접수 때 값). 이어 간 실행의 LangSmith 메타데이터에도
    # 들어가 naver-results 요청의 requestId로도 실행을 찾는다.
    if request_id:
        job["resumeRequestId"] = request_id
    logger.info("작업 이어 가기 %s resumeRequestId=%s", job_ids(job), request_id or "-")
    background_tasks.add_task(run_job, job, graph, Command(resume=value), trace_id)
    return {"jobId": job["jobId"], "type": job["type"], "status": "RUNNING"}


@track_job
async def run_job(
    job: dict,
    graph: CompiledStateGraph,
    graph_input: dict | Command,
    trace_id: uuid.UUID,
) -> None:
    job["status"] = "RUNNING"
    config = run_config(job, trace_id)
    # 체크포인터가 있는 그래프(멈췄다 이어 가는 그래프)만 thread_id가 필요하다.
    if getattr(graph, "checkpointer", None) is not None:
        config["configurable"] = thread_config(job["jobId"])["configurable"]
    logger.info("작업 시작 %s", job_ids(job))
    if tracing_enabled():
        # LangSmith로 보내는 값에서 비밀값·이메일·휴대전화를 가린다(ROC-84). 처음 한 번만 클라이언트를 만든다.
        install_redacting_client()
    try:
        # 추적은 tracing_enabled()일 때만 켠다. 꺼져 있거나 키가 없으면 LangSmith로 보내지 않는다.
        # 그래프 안의 app 로그(노드·에이전트·LLM 호출)에는 jobId·traceId가 붙는다(ROC-188).
        with (
            tracing_context(enabled=tracing_enabled()),
            job_logging(job["jobId"], job["traceId"]),
            budget.tracking(job),
        ):
            output = await graph.ainvoke(graph_input, config)
        waiting = (
            output.pop("__interrupt__", None) if isinstance(output, dict) else None
        )
        if waiting:
            job["result"] = waiting[0].value
            job["status"] = "WAITING"
            expires = datetime.now(UTC) + timedelta(
                seconds=settings.IDEA_WAIT_TTL_SECONDS
            )
            job["expiresAt"] = expires.isoformat(timespec="seconds")
            logger.info("작업 대기 %s %s", job_ids(job), budget.usage_text(job))
            return
        job["result"] = output
        job["status"] = "COMPLETED"
        if job["type"] == IMAGE_JOB_TYPE:
            expires = datetime.now(UTC) + timedelta(
                seconds=settings.IMAGE_RESULT_TTL_SECONDS
            )
            job["resultExpiresAt"] = expires.isoformat(timespec="milliseconds")
        logger.info("작업 완료 %s %s", job_ids(job), budget.usage_text(job))
    except JobFailed as exc:
        # details 전체는 남기지 않는다. failedAttempts 사유에 LLM 응답 조각이 섞인다(ai-agent-rules).
        logger.warning(
            "작업 실패 %s code=%s attempts=%s %s",
            job_ids(job),
            exc.code,
            exc.details.get("attempts"),
            budget.usage_text(job),
        )
        job["error"] = {
            "code": exc.code,
            "message": exc.message,
            "details": exc.details,
        }
        job["status"] = "FAILED"
    except Exception:
        logger.exception("작업 실패 %s %s", job_ids(job), budget.usage_text(job))
        job["error"] = {
            "code": "INTERNAL_ERROR",
            "message": "서버 내부 오류가 발생했습니다.",
            "details": {},
        }
        job["status"] = "FAILED"
    finally:
        if job["status"] == "FAILED":
            job.pop("result", None)
        if job["status"] != "WAITING":
            checkpointer.delete_thread(job["jobId"])


def expire_result_if_due(job: dict) -> bool:
    """보관 시간이 지난 이미지 작업의 결과를 지우고 FAILED(RESULT_EXPIRED)로 바꾼다. 바꿨으면 True."""
    expires_at = job.get("resultExpiresAt")
    if expires_at is None or datetime.now(UTC) < datetime.fromisoformat(expires_at):
        return False
    code, message = RESULT_EXPIRED
    job["status"] = "FAILED"
    job["error"] = {"code": code, "message": message, "details": {}}
    job.pop("result", None)
    job.pop("resultExpiresAt", None)
    logger.warning(
        "작업 결과 보관 시간 지남 jobId=%s type=%s", job["jobId"], job["type"]
    )
    return True


def expire_if_due(job: dict) -> bool:
    """기다리는 시간이 지난 WAITING 작업을 FAILED(WAIT_EXPIRED)로 바꾸고 그래프 상태를 지운다.
    끝난 이미지 작업은 보관 시간이 지났으면 결과를 지우고 FAILED(RESULT_EXPIRED)로 바꾼다. 바꿨으면 True."""
    if job["status"] == "COMPLETED":
        return expire_result_if_due(job)
    if job["status"] != "WAITING":
        return False
    if datetime.now(UTC) < datetime.fromisoformat(job["expiresAt"]):
        return False
    code, message = WAIT_EXPIRED
    job["status"] = "FAILED"
    job["error"] = {"code": code, "message": message, "details": {}}
    job.pop("expiresAt", None)
    job.pop("result", None)
    checkpointer.delete_thread(job["jobId"])
    logger.warning("작업 대기 시간 지남 jobId=%s", job["jobId"])
    return True


def expire_waiting() -> None:
    for job in list(jobs.values()):
        expire_if_due(job)
