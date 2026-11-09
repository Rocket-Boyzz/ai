"""작업 로그 문맥(ROC-83·ROC-188). 작업이 실행되는 동안 app 로그 끝에 jobId·traceId를 붙인다.

그래프 노드·에이전트·LLM 호출 로그는 jobId를 모른다. 작업을 실행할 때 문맥(contextvar)에 넣어 두고,
로그 레코드를 만들 때 붙인다. LangGraph는 노드를 실행할 때 문맥을 복사하므로 노드 안 로그에도 붙는다.
로그의 jobId로 같은 작업의 LangSmith 실행(실행 ID = traceId, 메타데이터 jobId)을 찾는다.
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

job_context: ContextVar[dict[str, str] | None] = ContextVar("job_context", default=None)
_base_factory = logging.getLogRecordFactory()


def _record_factory(*args, **kwargs) -> logging.LogRecord:
    record = _base_factory(*args, **kwargs)
    context = job_context.get()
    # app 로그에만 붙인다. 이미 jobId를 적은 로그(jobs.py의 작업 접수·종료 등)는 그대로 둔다.
    if (
        context is None
        or not (record.name == "app" or record.name.startswith("app."))
        or "jobId=" in str(record.msg)
        or not isinstance(record.args, tuple)
    ):
        return record
    message = str(record.msg)
    if not record.args:
        # 인자가 없던 메시지는 % 포맷을 거치지 않았으므로, 인자를 붙이기 전에 %를 이스케이프한다.
        message = message.replace("%", "%%")
    record.msg = f"{message} jobId=%s traceId=%s"
    record.args = (*record.args, context["jobId"], context["traceId"])
    return record


def install() -> None:
    """로그 레코드 생성기를 바꾼다. 여러 번 불러도 한 번만 바꾼다."""
    if logging.getLogRecordFactory() is not _record_factory:
        logging.setLogRecordFactory(_record_factory)


@contextmanager
def job_logging(job_id: str, trace_id: str) -> Iterator[None]:
    """이 블록 안(과 여기서 만든 작업·스레드)의 app 로그에 jobId·traceId를 붙인다."""
    token = job_context.set({"jobId": job_id, "traceId": trace_id})
    try:
        yield
    finally:
        job_context.reset(token)
