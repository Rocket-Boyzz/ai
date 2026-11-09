"""ROC-83·ROC-188: 요청·작업·추적 ID 연결과 LLM 호출 기록.

TC 시나리오 없음(.feature에 해당 TC가 없다). 여기서 단위 테스트로 본다.
- ROC-83: 백엔드가 넘긴 X-Request-Id를 작업 기록·LangSmith 메타데이터·작업 로그에 남기고, 작업 조회 응답에는 넣지 않는다.
- ROC-188: 작업 실행 중 app 로그(노드·LLM 호출)에 jobId·traceId가 붙는다. LLM 호출은 LangSmith LLM 실행으로
  모델·토큰·비용·원문을 남기고, 로그에는 모델·토큰·비용·시간만 남긴다(원문 없음).
실제 LLM·LangSmith로는 아무것도 보내지 않는다.
"""

import asyncio
import json
import logging
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import litellm
import pytest
from fastapi.testclient import TestClient
from langsmith import Client, tracing_context
from langsmith.run_trees import RunTree

from app import llm
from app.classification.decisions import Choice, ask_choice, decision_usage
from app.jobs import jobs
from app.log_context import job_logging
from app.main import app
from app.tracing import run_config

client = TestClient(app)

INTRO_REQUEST = {
    "name": "단호박 찰떡 아이스",
    "categoryName": "아이스크림",
    "price": 3900,
    "unitLabel": "1팩",
    "keyFeatures": "비밀특징ZZZ 단호박 찰떡",
    "keywords": ["단호박"],
}
SECRET_PROMPT = "비밀특징ZZZ"


def reply(content: str) -> SimpleNamespace:
    usage = SimpleNamespace(prompt_tokens=120, completion_tokens=30, total_tokens=150)
    message = SimpleNamespace(content=content, tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=usage)


@pytest.fixture
def fake_llm(monkeypatch) -> SimpleNamespace:
    """초안 호출에는 초안, 검사 호출에는 문제 없음을 돌려준다. 비용은 0.00042달러로 고정한다."""
    fake = SimpleNamespace(calls=[])

    async def fake_acompletion(**kwargs) -> SimpleNamespace:
        fake.calls.append(kwargs)
        name = kwargs["response_format"].get("json_schema", {}).get("name")
        if name == "intro_draft":
            return reply(json.dumps({"description": "단호박 찰떡 아이스크림입니다."}))
        return reply(json.dumps({"hits": []}))

    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)
    monkeypatch.setattr(litellm, "completion_cost", lambda **_: 0.00042)
    return fake


# ---------- ROC-83: requestId ----------


def test_request_id_is_stored_logged_and_not_returned(fake_llm, caplog) -> None:
    with caplog.at_level(logging.INFO, logger="app"):
        accepted = client.post(
            "/ai/v1/intro-drafts",
            json=INTRO_REQUEST,
            headers={"X-Request-Id": "req_be0001"},
        )
    job_id = accepted.json()["jobId"]
    job = jobs[job_id]

    assert job["requestId"] == "req_be0001"
    assert (
        run_config(job, uuid.UUID(job["traceId"]))["metadata"]["requestId"]
        == "req_be0001"
    )
    assert "requestId" not in client.get(f"/ai/v1/jobs/{job_id}").json()
    for step in ("작업 접수", "작업 시작", "작업 완료"):
        line = next(
            r.getMessage() for r in caplog.records if r.getMessage().startswith(step)
        )
        assert f"jobId={job_id}" in line
        assert f"traceId={job['traceId']}" in line
        assert "requestId=req_be0001" in line


def test_request_id_is_made_when_header_is_missing(fake_llm) -> None:
    job_id = client.post("/ai/v1/intro-drafts", json=INTRO_REQUEST).json()["jobId"]

    assert jobs[job_id]["requestId"].startswith("req_")


def test_run_config_without_request_id_keeps_metadata() -> None:
    config = run_config({"jobId": "j", "type": "ping"}, uuid.uuid4())

    assert config["metadata"] == {"jobId": "j", "jobType": "ping"}


# ---------- ROC-188: 로그의 jobId ----------


def test_node_and_llm_logs_carry_job_and_trace_ids(fake_llm, caplog) -> None:
    with caplog.at_level(logging.INFO, logger="app"):
        job_id = client.post("/ai/v1/intro-drafts", json=INTRO_REQUEST).json()["jobId"]
    trace_id = jobs[job_id]["traceId"]
    messages = [r.getMessage() for r in caplog.records]

    node_lines = [m for m in messages if m.startswith("노드 시작 graph=intro_draft")]
    llm_lines = [m for m in messages if m.startswith("LLM 호출 ")]
    assert node_lines and llm_lines
    for line in node_lines + llm_lines:
        assert f"jobId={job_id}" in line and f"traceId={trace_id}" in line


def test_llm_log_has_model_tokens_cost_but_no_prompt_or_answer(
    fake_llm, caplog
) -> None:
    with caplog.at_level(logging.INFO, logger="app"):
        client.post("/ai/v1/intro-drafts", json=INTRO_REQUEST)

    line = next(
        r.getMessage() for r in caplog.records if r.getMessage().startswith("LLM 호출 ")
    )
    assert "model=openai/gpt-6-luna" in line
    assert "inputTokens=120 outputTokens=30 costUsd=0.00042" in line
    assert (
        SECRET_PROMPT not in caplog.text
        and "단호박 찰떡 아이스크림입니다" not in caplog.text
    )


def test_failed_llm_call_is_logged_with_error_type(monkeypatch, caplog) -> None:
    async def boom(**_):
        raise litellm.Timeout("느림", model="m", llm_provider="openai")

    monkeypatch.setattr(litellm, "acompletion", boom)
    with (
        caplog.at_level(logging.WARNING, logger="app.llm"),
        pytest.raises(litellm.Timeout),
    ):
        asyncio.run(llm.complete_json("openai/m", "시스템", "사용자"))

    assert "LLM 호출 실패 model=openai/m errorType=Timeout" in caplog.text


def test_logs_outside_a_job_are_unchanged(caplog) -> None:
    with caplog.at_level(logging.INFO, logger="app"):
        logging.getLogger("app.test").info("작업 밖 로그 100%")

    assert caplog.records[-1].getMessage() == "작업 밖 로그 100%"


def test_job_context_keeps_literal_percent_and_args(caplog) -> None:
    with caplog.at_level(logging.INFO, logger="app"), job_logging("j-1", "t-1"):
        logging.getLogger("app.test").info("비율 100%")
        logging.getLogger("app.test").info("값=%d", 3)

    assert [r.getMessage() for r in caplog.records[-2:]] == [
        "비율 100% jobId=j-1 traceId=t-1",
        "값=3 jobId=j-1 traceId=t-1",
    ]


# ---------- ROC-188: LangSmith LLM 실행 ----------


def test_llm_call_becomes_langsmith_llm_run_with_usage_cost_and_text(fake_llm) -> None:
    fake_client = MagicMock(spec=Client)
    parent = RunTree(name="노드", run_type="chain", client=fake_client)
    response_format = llm.json_schema_format("intro_draft", {"type": "object"})

    with tracing_context(enabled=True, parent=parent, client=fake_client):
        asyncio.run(
            llm.complete_json(
                "openai/gpt-6-luna", "시스템 지시", "사용자 프롬프트", response_format
            )
        )

    run = parent.child_runs[0]
    assert run.run_type == "llm"
    assert run.inputs["messages"][1] == {"role": "user", "content": "사용자 프롬프트"}
    assert run.inputs["response_format"] == "intro_draft"
    assert "description" in run.outputs["choices"][0]["message"]["content"]
    metadata = run.extra["metadata"]
    assert (
        metadata["ls_provider"] == "openai"
        and metadata["ls_model_name"] == "gpt-6-luna"
    )
    assert metadata["usage_metadata"] == {
        "input_tokens": 120,
        "output_tokens": 30,
        "total_tokens": 150,
        "total_cost": 0.00042,
    }


def test_unknown_price_keeps_tokens_without_cost(fake_llm, monkeypatch) -> None:
    def no_price(**_):
        raise litellm.NotFoundError("가격 없음", model="m", llm_provider="openai")

    monkeypatch.setattr(litellm, "completion_cost", no_price)

    assert llm.usage_of(reply("{}")) == {
        "input_tokens": 120,
        "output_tokens": 30,
        "total_tokens": 150,
    }


# ---------- 리뷰 반영 ----------


@pytest.mark.parametrize("bad", ["a" * 65, "req id with space", "req;drop"])
def test_bad_request_id_header_is_replaced(fake_llm, bad) -> None:
    job_id = client.post(
        "/ai/v1/intro-drafts", json=INTRO_REQUEST, headers={"X-Request-Id": bad}
    ).json()["jobId"]

    assert jobs[job_id]["requestId"] != bad
    assert jobs[job_id]["requestId"].startswith("req_")


def test_resume_request_id_goes_to_trace_metadata_but_not_response() -> None:
    job = {
        "jobId": "j",
        "type": "idea_analysis",
        "requestId": "req_a",
        "resumeRequestId": "req_b",
    }
    jobs["j-resume"] = {
        **job,
        "jobId": "j-resume",
        "status": "COMPLETED",
        "traceId": "t",
    }

    metadata = run_config(job, uuid.uuid4())["metadata"]
    body = client.get("/ai/v1/jobs/j-resume").json()

    assert metadata["requestId"] == "req_a" and metadata["resumeRequestId"] == "req_b"
    assert "requestId" not in body and "resumeRequestId" not in body


def test_other_libraries_named_like_app_are_not_tagged(caplog) -> None:
    with caplog.at_level(logging.INFO), job_logging("j-1", "t-1"):
        logging.getLogger("appdirs").info("다른 라이브러리")

    assert caplog.records[-1].getMessage() == "다른 라이브러리"


# ---------- 카테고리 분류(Decisions API) 호출 ----------


class UsageDecisions:
    """정해 둔 답과 사용량(usage)을 돌려주는 Decisions 클라이언트."""

    def create(self, **request) -> dict:
        return {
            "answers": [
                {
                    "type": "choice",
                    "name": "category",
                    "choice": "50000152",
                    "confidence": 0.9,
                    "probabilities": [{"value": "50000152", "probability": 0.9}],
                }
            ],
            "usage": {"input_tokens": 300, "output_tokens": 10},
        }


def test_decision_call_becomes_langsmith_llm_run_with_usage_and_cost(
    monkeypatch, caplog
) -> None:
    monkeypatch.setattr(litellm, "cost_per_token", lambda **_: (0.00003, 0.000005))
    fake_client = MagicMock(spec=Client)
    parent = RunTree(name="classify", run_type="chain", client=fake_client)

    with (
        tracing_context(enabled=True, parent=parent, client=fake_client),
        caplog.at_level(logging.INFO, logger="app.classification.decisions"),
    ):
        answer = ask_choice(
            UsageDecisions(),
            "지시",
            {"name": "단호박 비밀상품ZZZ"},
            Choice("고르기", {"50000152": "아이스크림"}),
        )

    assert answer.choice == "50000152"
    run = parent.child_runs[0]
    assert run.run_type == "llm"
    assert run.extra["metadata"]["ls_model_name"] == "gpt-6-luna"
    assert run.extra["metadata"]["usage_metadata"] == {
        "input_tokens": 300,
        "output_tokens": 10,
        "total_tokens": 310,
        "total_cost": 0.000035,
    }
    assert run.inputs["input"][1]["content"][0]["data"]["name"] == "단호박 비밀상품ZZZ"
    assert run.outputs["answers"][0]["choice"] == "50000152"
    assert "결정 호출 model=gpt-6-luna inputTokens=300 outputTokens=10" in caplog.text
    assert "비밀상품ZZZ" not in caplog.text  # 로그에는 원문을 남기지 않는다


@pytest.mark.parametrize(
    "response",
    [{}, {"usage": None}, {"usage": {"prompt_tokens": "x"}}, "문자열 응답"],
)
def test_decision_usage_tolerates_missing_or_odd_usage(response) -> None:
    assert decision_usage("gpt-6-luna", response) == {}
