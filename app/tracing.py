"""LangSmith 실행 추적 설정(ROC-82, ADR-019). 켜는 법은 CLAUDE.md의 "실행 추적"을 본다."""

import os
import uuid

from langchain_core.runnables import RunnableConfig
from langsmith import Client, run_trees
from langsmith.run_trees import configure

from app.redaction import langsmith_anonymizer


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


def install_redacting_client() -> None:
    """LangSmith로 보내는 모든 실행(그래프·노드·LLM·분류)의 입력·출력·메타데이터·오류에서
    비밀값·이메일·휴대전화를 가리는 클라이언트를 전역으로 쓴다(ROC-84, app/redaction.py).

    LangGraph 추적기와 langsmith trace 모두 전역 클라이언트(run_trees.get_cached_client)를 쓴다.
    추적이 켜져 있을 때만, 작업을 실행하기 직전에 부른다(run_job). Client는 만들 때 LangSmith에 접속하고
    백그라운드 스레드를 띄우며 그때의 키·주소를 읽으므로, 추적이 꺼져 있으면 만들지 않는다.
    이미 가리기가 붙은 전역 클라이언트가 있으면 그대로 쓴다.
    """
    current = run_trees._CLIENT
    if current is not None and getattr(current, "_anonymizer", None) is not None:
        return
    configure(client=Client(anonymizer=langsmith_anonymizer()))
