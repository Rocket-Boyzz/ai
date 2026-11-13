"""1차 분석 그래프 하나로 잇기(2026-11-04 결정): 1차 결과에서 멈추고(WAITING), 백엔드가 보낸 네이버 조회 결과로 이어 간다.

- POST /ai/v1/idea-analyses → 분류·요소 분해 → WAITING(result = 1차 결과, expiresAt)
- POST /ai/v1/idea-analyses/{jobId}/naver-results → 트렌드 해석 → COMPLETED(result = 1차 결과 + trend)
- 이미 이어 간 작업·끝난 작업에는 409 JOB_NOT_WAITING, 기다리는 시간이 지나면 409 JOB_EXPIRED
- 받은 값은 형식만 검사하고 1차 결과(요소)와 맞는지는 보지 않는다(백엔드 결과를 믿는다)
"""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import jobs as jobs_module
from app import settings
from app.agents import elements as elements_module
from app.agents import trend as trend_agent
from app.classification import category as category_module
from app.graphs import idea_analysis as idea_analysis_module
from app.graphs.idea_analysis import PHASE_ONE_KEYS, idea_analysis_graph
from app.jobs import thread_config
from app.main import app
from tests.trend_helpers import PhaseOneDecisions, fixture, naver_part, phase_one_body
from tests.trend_reply import reply_json

client = TestClient(app)
REALISTIC = fixture("realistic")


@pytest.fixture(autouse=True)
def fakes(monkeypatch) -> list[str]:
    """분류·요소 분해·트렌드 해석 LLM을 가짜로 바꾼다. 트렌드 LLM이 받은 사용자 프롬프트를 모은다."""
    monkeypatch.setattr(category_module, "default_client", PhaseOneDecisions)

    async def no_elements(model: str, system_prompt: str, user_prompt: str):
        return json.dumps({"elements": []})

    prompts: list[str] = []

    async def trend_reply(model, system_prompt, user_prompt, **kwargs):
        prompts.append(user_prompt)
        return reply_json()

    monkeypatch.setattr(elements_module, "complete_json", no_elements)
    monkeypatch.setattr(trend_agent, "complete_json", trend_reply)
    return prompts


def start(body: dict = REALISTIC) -> str:
    accepted = client.post("/ai/v1/idea-analyses", json=phase_one_body(body))
    assert accepted.status_code == 202
    return accepted.json()["jobId"]


def job_of(job_id: str) -> dict:
    return client.get(f"/ai/v1/jobs/{job_id}").json()


def submit(job_id: str, body: dict = REALISTIC):
    return client.post(
        f"/ai/v1/idea-analyses/{job_id}/naver-results", json=naver_part(body)
    )


def has_checkpoint(job_id: str) -> bool:
    return jobs_module.checkpointer.get_tuple(thread_config(job_id)) is not None


def test_phase_one_waits_with_its_result_and_deadline() -> None:
    job_id = start()

    job = job_of(job_id)

    assert job["status"] == "WAITING"
    assert list(job["result"]) == list(PHASE_ONE_KEYS)
    assert job["result"]["category"]["path"] == REALISTIC["category"]["path"]
    assert job["expiresAt"]
    assert has_checkpoint(job_id)


def test_resume_completes_with_phase_one_result_and_trend(fakes) -> None:
    job_id = start()
    waiting = job_of(job_id)["result"]

    assert submit(job_id).status_code == 202

    job = job_of(job_id)
    assert job["status"] == "COMPLETED"
    assert {k: job["result"][k] for k in PHASE_ONE_KEYS} == waiting
    assert job["result"]["trend"]["textSource"] == "llm"
    # 한 줄 소개·카테고리는 백엔드가 다시 보내지 않고 그래프 상태에서 붙인다.
    assert REALISTIC["oneLiner"] in fakes[0]
    # 끝난 작업의 그래프 상태는 지운다.
    assert not has_checkpoint(job_id)


def test_second_resume_is_rejected() -> None:
    job_id = start()
    assert submit(job_id).status_code == 202

    again = submit(job_id)

    assert again.status_code == 409
    assert again.json()["error"]["code"] == "JOB_NOT_WAITING"
    assert again.json()["error"]["details"] == {"status": "COMPLETED"}


def test_concurrent_resumes_continue_only_once() -> None:
    # TestClient는 백그라운드 작업까지 끝낸 뒤 응답하므로, 동시에 보내는 경우는 ASGI로 직접 확인한다.
    job_id = start()

    async def send_five() -> list[int]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as ac:
            url = f"/ai/v1/idea-analyses/{job_id}/naver-results"
            responses = await asyncio.gather(
                *(ac.post(url, json=naver_part(REALISTIC)) for _ in range(5))
            )
        return sorted(r.status_code for r in responses)

    assert asyncio.run(send_five()) == [202, 409, 409, 409, 409]
    assert job_of(job_id)["status"] == "COMPLETED"


def test_failure_after_resume_has_only_error(monkeypatch) -> None:
    async def broken(*args, **kwargs):
        raise RuntimeError("코드 오류")

    monkeypatch.setattr(trend_agent, "complete_json", broken)
    job_id = start()

    assert submit(job_id).status_code == 202

    job = job_of(job_id)
    assert job["status"] == "FAILED"
    assert job["error"]["code"] == "INTERNAL_ERROR"
    assert "result" not in job
    assert not has_checkpoint(job_id)


def test_new_job_expires_other_waiting_jobs() -> None:
    old = start()
    # 앞 작업의 기한이 이미 지난 것으로 만든다.
    jobs_module.jobs[old]["expiresAt"] = "2000-01-01T00:00:00+00:00"

    start()

    assert jobs_module.jobs[old]["status"] == "FAILED"
    assert jobs_module.jobs[old]["error"]["code"] == "WAIT_EXPIRED"


def test_pause_is_logged_as_paused_not_failed(caplog) -> None:
    caplog.set_level("INFO", logger="app.graphs.idea_analysis")

    start()

    assert "node=wait_naver ok=paused" in caplog.text
    assert "node=wait_naver ok=False" not in caplog.text


def test_resume_of_unknown_or_other_job_is_not_found() -> None:
    assert submit("없는작업").status_code == 404
    ping = client.post("/ai/v1/ping", json={"message": "hi"}).json()["jobId"]

    response = submit(ping)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "JOB_NOT_FOUND"


def test_resume_is_rejected_when_monthly_budget_is_used_up(monkeypatch) -> None:
    # ROC-77: 이어 가기도 새 생성(트렌드 해석 LLM)이라 월 예산 상한이면 503으로 거절하고, 작업은 WAITING으로 둔다.
    job_id = start()
    monkeypatch.setattr("app.budget.is_exceeded", lambda: True)

    response = submit(job_id)

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "AI_BUDGET_EXCEEDED"
    assert job_of(job_id)["status"] == "WAITING"


def test_failed_phase_one_cannot_be_resumed(monkeypatch) -> None:
    class Unmapped(PhaseOneDecisions):
        def create(self, **request) -> dict:
            answer = super().create(**request)
            answer["answers"][0]["choice"] = "99999999"
            return answer

    monkeypatch.setattr(category_module, "default_client", Unmapped)
    job_id = start()
    assert job_of(job_id)["error"]["code"] == "CATEGORY_UNMAPPED"

    response = submit(job_id)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "JOB_NOT_WAITING"


def test_waiting_job_expires(monkeypatch) -> None:
    monkeypatch.setattr(settings, "IDEA_WAIT_TTL_SECONDS", 0)
    job_id = start()

    response = submit(job_id)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "JOB_EXPIRED"
    job = job_of(job_id)
    assert job["status"] == "FAILED"
    assert job["error"]["code"] == "WAIT_EXPIRED"
    assert "result" not in job and "expiresAt" not in job
    assert not has_checkpoint(job_id)


def test_polling_marks_expired_job_failed(monkeypatch) -> None:
    monkeypatch.setattr(settings, "IDEA_WAIT_TTL_SECONDS", 0)
    job_id = start()

    assert job_of(job_id)["error"]["code"] == "WAIT_EXPIRED"


def test_naver_results_are_not_checked_against_phase_one_elements() -> None:
    # 1차 요소(한 줄 소개 낱말)와 다른 요소로 조회했어도 받는다. 백엔드 결과를 믿는다.
    body = fixture("sparse")
    job_id = start(REALISTIC)

    assert submit(job_id, body).status_code == 202
    trend = job_of(job_id)["result"]["trend"]
    assert {c["term"] for c in trend["cards"]} >= {"닭가슴살", "냉동"}


def test_no_elements_completes_without_waiting(monkeypatch) -> None:
    monkeypatch.setattr(idea_analysis_module, "fallback_elements", lambda text: [])
    job_id = start()

    job = job_of(job_id)

    assert job["status"] == "COMPLETED"
    assert job["result"]["elements"] == []
    assert "trend" not in job["result"]
    assert not has_checkpoint(job_id)


def test_one_graph_from_start_to_end_with_trend_inside() -> None:
    graph = idea_analysis_graph.get_graph(xray=True)
    nodes = set(graph.nodes)

    assert {"classify", "split_elements", "finish", "wait_naver"} <= nodes
    assert {
        "trend_analysis:compute_facts",
        "trend_analysis:interpret",
        "trend_analysis:skip_llm",
        "trend_analysis:assemble",
    } <= nodes
