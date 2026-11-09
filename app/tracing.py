"""LangSmith 실행 추적 설정(ROC-82, ADR-019). 켜는 법은 CLAUDE.md의 "실행 추적"을 본다."""

import os
import uuid

from langchain_core.runnables import RunnableConfig


def tracing_enabled() -> bool:
    """추적 스위치(LANGSMITH_TRACING=true)가 켜져 있고 API 키가 있을 때만 True.

    langsmith는 키가 없어도 스위치만 켜져 있으면 전송을 시도하므로, 키 확인은 여기서 한다.
    """
    return os.environ.get("LANGSMITH_TRACING", "").lower() == "true" and bool(
        os.environ.get("LANGSMITH_API_KEY")
    )


def run_config(job: dict, trace_id: uuid.UUID) -> RunnableConfig:
    """그래프 실행 설정. run_id를 traceId로 주면 LangSmith 실행 ID가 traceId와 같아진다.

    메타데이터에는 작업 식별 값만 넣는다. 개인정보·API 키는 넣지 않는다(ADR-018).
    """
    metadata = {"jobId": job["jobId"], "jobType": job["type"]}
    # 백엔드가 넘긴 요청 ID(ROC-83). 백엔드 로그의 requestId로 이 실행을 찾는다.
    for key in ("requestId", "resumeRequestId"):
        if job.get(key):
            metadata[key] = job[key]
    return {"run_id": trace_id, "metadata": metadata}
