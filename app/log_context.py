"""작업 로그 문맥(ROC-83·ROC-188). 작업이 실행되는 동안 app 로그 끝에 jobId·traceId를 붙인다.

그래프 노드·에이전트·LLM 호출 로그는 jobId를 모른다. 작업을 실행할 때 문맥(contextvar)에 넣어 두고,
로그 레코드를 만들 때 붙인다. LangGraph는 노드를 실행할 때 문맥을 복사하므로 노드 안 로그에도 붙는다.
로그의 jobId로 같은 작업의 LangSmith 실행(실행 ID = traceId, 메타데이터 jobId)을 찾는다.

모든 로그(라이브러리 로그 포함)의 메시지와 예외 traceback에서 비밀값·이메일·휴대전화를 가린다(ROC-84, app/redaction.py).
LLM 라이브러리 오류 메시지에는 키 일부나 요청 내용이 섞일 수 있다.
가리는 것은 로그 문자열(메시지·exc_text)이다. 레코드의 원래 예외 객체(exc_info)를 직접 읽는 핸들러에는 적용되지 않는다.
"""

import logging
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from app.redaction import redact

job_context: ContextVar[dict[str, str] | None] = ContextVar("job_context", default=None)
_base_factory = logging.getLogRecordFactory()


def _record_factory(*args, **kwargs) -> logging.LogRecord:
    record = _base_factory(*args, **kwargs)
    _add_job_ids(record)
    _redact(record)
    return record


def _redact(record: logging.LogRecord) -> None:
    """메시지와 예외 traceback을 가린다. 가릴 것이 없으면 레코드를 바꾸지 않는다."""
    try:
        message = record.getMessage()
    except Exception:  # noqa: BLE001  인자가 맞지 않는 로그는 logging이 원래대로 오류를 알린다
        return
    masked = redact(message)
    if masked != message:
        record.msg, record.args = masked, ()
    if record.exc_info and record.exc_info[0] is not None:
        # Formatter는 exc_text가 있으면 그 값을 쓴다. 미리 만든 traceback을 가려서 넣는다.
        text = "".join(traceback.format_exception(*record.exc_info)).rstrip("\n")
        masked_text = redact(text)
        if masked_text != text:
            record.exc_text = masked_text


def _add_job_ids(record: logging.LogRecord) -> None:
    context = job_context.get()
    # app 로그에만 붙인다. 이미 jobId를 적은 로그(jobs.py의 작업 접수·종료 등)는 그대로 둔다.
    if (
        context is None
        or not (record.name == "app" or record.name.startswith("app."))
        or "jobId=" in str(record.msg)
        or not isinstance(record.args, tuple)
    ):
        return
    message = str(record.msg)
    if not record.args:
        # 인자가 없던 메시지는 % 포맷을 거치지 않았으므로, 인자를 붙이기 전에 %를 이스케이프한다.
        message = message.replace("%", "%%")
    record.msg = f"{message} jobId=%s traceId=%s"
    record.args = (*record.args, context["jobId"], context["traceId"])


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
