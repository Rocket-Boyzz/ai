"""ROC-86·87: POST /ai/v1/idea-analyses가 202로 접수하고, 한 줄 소개를 서비스 세부 카테고리 하나로
분류하면서(ROC-86) 같은 그래프에서 병렬로 요소를 나눈다(ROC-87). 1차 결과가 나오면 작업은 WAITING이 되고
백엔드의 네이버 조회 결과를 기다린다(이어 가기는 tests/test_idea_resume.py).

Decisions API와 LLM은 부르지 않는다. 가짜 결정 클라이언트와 가짜 complete_json으로 처리만 확인한다.
"""

import asyncio
import json
import threading
import time
import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.tracers.base import BaseTracer

from app import settings
from app.agents import elements as elements_module
from app.agents.elements import PROMPT_VERSION as ELEMENTS_PROMPT_VERSION
from app.classification import category as category_module
from app.classification import decisions as decisions_module
from app.classification.decisions import DecisionUnavailable
from app.classification.prompts import PROMPT_VERSION
from app.graphs import idea_analysis as idea_analysis_module
from app.graphs.idea_analysis import idea_analysis_graph
from app.main import app
from tests.llm_errors import CONFIG_ERRORS

client = TestClient(app)

CATEGORIES = [
    {
        "id": 12,
        "path": ["식품", "라면/면류", "봉지라면"],
        "naverCategoryCode": "50013941",
    },
    {
        "id": 13,
        "path": ["식품", "라면/면류", "컵라면"],
        "naverCategoryCode": "50014000",
    },
]
REQUEST = {"oneLiner": "트러플 향을 더한 짜장 봉지라면", "categories": CATEGORIES}
ELEMENTS_REPLY = {
    "elements": [
        {
            "term": "트러플향",
            "type": "ingredient",
            "fromWord": "트러플 향을",
            "alternatives": ["트러플오일"],
            # 첫 후보와 같은 말·맛 표현·브랜드가 든 말은 서버가 거른다.
            "compoundCandidates": [
                "트러플봉지라면",
                "트러플라면",
                "트러플맛라면",
                "농심트러플라면",
            ],
        },
        {"term": "짜장", "type": "ingredient", "fromWord": "짜장", "alternatives": []},
        {
            "term": "봉지라면",
            "type": "product",
            "fromWord": "봉지라면",
            "alternatives": ["라면"],
        },
    ]
}


class RunRecorder(BaseTracer):
    """LangSmith 대신 실행(run)을 메모리에 모으는 추적기."""

    def __init__(self) -> None:
        super().__init__()
        self.runs = []

    def _persist_run(self, run) -> None:
        pass

    def _on_run_create(self, run) -> None:
        self.runs.append(run)


class FakeDecisions:
    """DecisionsClient.create 자리에 들어가 요청을 기록하고 정해 둔 응답 JSON을 돌려준다."""

    def __init__(self, choice: str, confidence: float, error: Exception | None = None):
        self.choice, self.confidence, self.error = choice, confidence, error
        self.requests: list[dict] = []

    def create(self, **request) -> dict:
        self.requests.append(request)
        if self.error:
            raise self.error
        answer = {
            "type": "choice",
            "name": "category",
            "choice": self.choice,
            "confidence": self.confidence,
            "probabilities": [{"value": self.choice, "probability": self.confidence}],
        }
        return {"answers": [answer]}


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    """결정 API 재시도 대기에서 실제로 잠들지 않는다."""
    monkeypatch.setattr(decisions_module.time, "sleep", lambda seconds: None)


@pytest.fixture(autouse=True)
def llm(monkeypatch) -> SimpleNamespace:
    """요소 분해 LLM 대신 ELEMENTS_REPLY를 돌려준다. before_reply가 있으면 응답 전에 부르고, error가 있으면 올린다."""
    fake = SimpleNamespace(calls=0, before_reply=None, error=None, reply=ELEMENTS_REPLY)

    async def fake_complete_json(model: str, system_prompt: str, user_prompt: str):
        fake.calls += 1
        if fake.before_reply:
            await fake.before_reply()
        if fake.error:
            raise fake.error
        return json.dumps(fake.reply)

    monkeypatch.setattr(elements_module, "complete_json", fake_complete_json)
    return fake


@pytest.fixture
def decisions(monkeypatch):
    """기본 결정 클라이언트를 가짜로 바꾼다. 테스트가 답을 고른다."""

    def use(choice: str, confidence: float = 0.93, error: Exception | None = None):
        fake = FakeDecisions(choice, confidence, error)
        monkeypatch.setattr(category_module, "default_client", lambda: fake)
        return fake

    return use


def run(body: dict = REQUEST) -> dict:
    accepted = client.post("/ai/v1/idea-analyses", json=body)
    assert accepted.status_code == 202
    return client.get(f"/ai/v1/jobs/{accepted.json()['jobId']}").json()


def test_idea_analysis_request_returns_job(decisions) -> None:
    decisions("50013941")

    accepted = client.post("/ai/v1/idea-analyses", json=REQUEST)

    assert accepted.status_code == 202
    assert accepted.json() == {
        "jobId": accepted.json()["jobId"],
        "type": "idea_analysis",
        "status": "CREATED",
    }


def test_confident_category_is_mapped_to_service_category(decisions) -> None:
    decisions("50013941", 0.93)

    job = run()

    assert job["status"] == "WAITING"
    assert job["result"]["category"] == {
        "id": 12,
        "path": ["식품", "라면/면류", "봉지라면"],
        "naverCategoryCode": "50013941",
        "confidence": 0.93,
        "needsConfirmation": False,
    }


def reply_of(*items: dict) -> dict:
    return {
        "elements": [{"fromWord": i["term"], "alternatives": [], **i} for i in items]
    }


def test_compound_candidates_use_category_name_when_no_product_element(
    decisions, llm
) -> None:
    decisions("50013941", 0.93)
    llm.reply = reply_of(
        {"term": "트러플", "type": "ingredient", "compoundCandidates": ["트러플라면"]}
    )
    request = {**REQUEST, "oneLiner": "트러플 듬뿍"}

    job = run(request)

    assert job["result"]["elements"][0]["compoundCandidates"] == [
        {"product": "봉지라면", "terms": ["트러플봉지라면", "트러플라면"]}
    ]


def test_compound_candidates_per_product_when_two_products(decisions, llm) -> None:
    decisions("50013941", 0.93)
    llm.reply = reply_of(
        {
            "term": "치즈",
            "type": "ingredient",
            "compoundCandidates": ["치즈피자", "치즈파스타", "치즈도시락"],
        },
        {"term": "피자", "type": "product", "alternatives": ["냉동피자"]},
        {"term": "파스타", "type": "product"},
    )

    job = run({**REQUEST, "oneLiner": "치즈 피자 파스타"})

    elements = job["result"]["elements"]
    assert elements[0]["compoundCandidates"] == [
        {"product": "피자", "terms": ["치즈피자"]},
        {"product": "파스타", "terms": ["치즈파스타"]},
    ]
    assert elements[1]["compoundCandidates"] == elements[2]["compoundCandidates"] == []


def test_fallback_elements_have_no_compound_candidates(decisions, llm) -> None:
    decisions("50013941", 0.93)
    llm.reply = {"elements": []}

    job = run()

    result = job["result"]
    assert result["elementSource"] == "fallback"
    assert all(e["compoundCandidates"] == [] for e in result["elements"])


def test_job_result_has_category_and_elements(decisions) -> None:
    decisions("50013941", 0.93)

    job = run()

    assert job["status"] == "WAITING"
    assert job["result"] == {
        "category": {
            "id": 12,
            "path": ["식품", "라면/면류", "봉지라면"],
            "naverCategoryCode": "50013941",
            "confidence": 0.93,
            "needsConfirmation": False,
        },
        "elements": [
            {
                "term": "트러플",
                "type": "ingredient",
                "fromWord": "트러플 향을",
                "alternatives": ["트러플오일"],
                "compoundCandidates": [
                    {"product": "봉지라면", "terms": ["트러플봉지라면", "트러플라면"]}
                ],
            },
            {
                "term": "짜장",
                "type": "ingredient",
                "fromWord": "짜장",
                "alternatives": [],
                "compoundCandidates": [
                    {"product": "봉지라면", "terms": ["짜장봉지라면"]}
                ],
            },
            {
                "term": "봉지라면",
                "type": "product",
                "fromWord": "봉지라면",
                "alternatives": ["라면"],
                "compoundCandidates": [],
            },
        ],
        "elementSource": "llm",
        "keywords": ["트러플", "짜장", "봉지라면"],
        "combinations": ["트러플짜장"],
        "attempts": 1,
    }


def test_classification_and_elements_run_in_parallel(decisions, llm) -> None:
    # 두 노드가 서로 상대가 시작하기를 기다린다. 차례로 실행되면 먼저 도는 쪽이 시간 초과로 False를 본다.
    classify_started, elements_started = threading.Event(), threading.Event()
    seen = {}
    fake = decisions("50013941")
    create = fake.create

    def create_after_elements_start(**request) -> dict:
        classify_started.set()
        seen["classify"] = elements_started.wait(5)
        return create(**request)

    async def wait_for_classify() -> None:
        elements_started.set()
        seen["elements"] = await asyncio.to_thread(classify_started.wait, 5)

    fake.create = create_after_elements_start
    llm.before_reply = wait_for_classify

    job = run()

    assert seen == {"classify": True, "elements": True}
    assert job["status"] == "WAITING"
    assert set(job["result"]) >= {"category", "elements"}


def test_graph_starts_both_nodes_from_start() -> None:
    edges = {(e.source, e.target) for e in idea_analysis_graph.get_graph().edges}

    assert {("__start__", "classify"), ("__start__", "split_elements")} <= edges
    # 두 노드가 모두 끝난 뒤 한 곳(finish)에서 실패 여부를 정한다.
    assert {("classify", "finish"), ("split_elements", "finish")} <= edges
    # 요소가 있으면 멈춰서 네이버 조회 결과를 기다리고, 없으면 바로 끝난다.
    assert {("finish", "wait_naver"), ("finish", "__end__")} <= edges
    assert ("wait_naver", "trend_analysis") in edges


def test_low_confidence_category_needs_confirmation(decisions) -> None:
    decisions("50014000", 0.6)

    job = run()

    assert job["status"] == "WAITING"
    assert job["result"]["category"]["id"] == 13
    assert job["result"]["category"]["needsConfirmation"] is True


def test_classifier_gets_one_liner_and_request_categories(decisions) -> None:
    fake = decisions("50013941")

    run()

    request = fake.requests[0]
    choices = [c["value"] for c in request["questions"][0]["choices"]]
    descriptions = [c["description"] for c in request["questions"][0]["choices"]]
    # 선택지는 요청의 서비스 카테고리(네이버 코드)와 '해당 없음'뿐이다.
    assert choices == ["50013941", "50014000", "CATEGORY_UNMAPPED"]
    assert descriptions[0].startswith("식품 > 라면/면류 > 봉지라면")
    data = request["input"][1]["content"][0]["data"]
    assert data["상품명"] == "트러플 향을 더한 짜장 봉지라면"


def test_unmapped_category_fails_job(decisions, llm) -> None:
    decisions("CATEGORY_UNMAPPED", 0.88)

    job = run()

    # 요소 분해가 성공해도 분류가 실패하면 작업은 CATEGORY_UNMAPPED로 끝난다.
    assert llm.calls == 1

    assert job["status"] == "FAILED"
    assert job["error"] == {
        "code": "CATEGORY_UNMAPPED",
        "message": "서비스 카테고리 중 맞는 것을 찾지 못했습니다.",
        "details": {},
    }
    assert "result" not in job


def test_decisions_api_unavailable_fails_job(monkeypatch) -> None:
    def unavailable():
        raise DecisionUnavailable("OPENAI_API_KEY가 설정되지 않았습니다")

    monkeypatch.setattr(category_module, "default_client", unavailable)

    job = run()

    assert job["status"] == "FAILED"
    assert job["error"]["code"] == "AI_UNAVAILABLE"
    assert job["error"]["details"] == {}
    assert "result" not in job


def test_decisions_api_errors_three_times_fails_job(decisions) -> None:
    fake = decisions("50013941", error=httpx.ReadTimeout("timeout"))

    job = run()

    assert job["status"] == "FAILED"
    assert job["error"]["code"] == "AI_UNAVAILABLE"
    assert len(fake.requests) == 3


@pytest.mark.parametrize("one_liner", ["", "   ", "\n\t"])
def test_blank_one_liner_is_rejected(one_liner: str) -> None:
    response = client.post(
        "/ai/v1/idea-analyses",
        json={"oneLiner": one_liner, "categories": CATEGORIES},
        headers={"X-Request-Id": "req_from_backend"},
    )

    assert response.status_code == 400
    assert response.json() == {
        "error": {
            "code": "ONE_LINER_REQUIRED",
            "message": "한 줄 소개를 입력해 주세요.",
            "requestId": "req_from_backend",
            "details": {},
        }
    }


def test_empty_categories_are_rejected() -> None:
    response = client.post(
        "/ai/v1/idea-analyses", json={"oneLiner": "짜장 라면", "categories": []}
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_INPUT"


@pytest.mark.parametrize(
    "answer",
    [
        {"type": "choice", "name": "다른질문", "choice": "50013941"},
        {"type": "choice", "name": "category"},
        {
            "type": "choice",
            "name": "category",
            "choice": "50013941",
            "confidence": "높음",
            "probabilities": [],
        },
        {
            "type": "choice",
            "name": "category",
            "choice": "50013941",
            "confidence": 1.5,
            "probabilities": [],
        },
    ],
    ids=[
        "no-category-answer",
        "missing-fields",
        "confidence-not-number",
        "confidence-out-of-range",
    ],
)
def test_unparsable_decisions_response_fails_job(monkeypatch, answer) -> None:
    fake = FakeDecisions("50013941", 0.93)
    fake.create = lambda **request: {"answers": [answer]}
    monkeypatch.setattr(category_module, "default_client", lambda: fake)

    job = run()

    assert job["status"] == "FAILED"
    assert job["error"]["code"] == "AI_UNAVAILABLE"


def test_too_long_one_liner_is_rejected() -> None:
    response = client.post(
        "/ai/v1/idea-analyses", json={"oneLiner": "가" * 201, "categories": CATEGORIES}
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_INPUT"


def test_one_liner_of_max_length_is_accepted(decisions) -> None:
    decisions("50013941")

    response = client.post(
        "/ai/v1/idea-analyses", json={"oneLiner": "가" * 200, "categories": CATEGORIES}
    )

    assert response.status_code == 202


@pytest.mark.parametrize(
    "duplicate",
    [
        {"id": 12, "path": ["식품", "라면/면류", "짜장라면"], "naverCategoryCode": "1"},
        {
            "id": 99,
            "path": ["식품", "라면/면류", "짜장라면"],
            "naverCategoryCode": "50013941",
        },
    ],
    ids=["same-id", "same-naver-code"],
)
def test_duplicate_categories_are_rejected(duplicate: dict) -> None:
    response = client.post(
        "/ai/v1/idea-analyses",
        json={"oneLiner": "짜장 라면", "categories": [*CATEGORIES, duplicate]},
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_INPUT"


def test_element_config_error_fails_job_even_if_classified(decisions, llm) -> None:
    # 분류는 성공해도 요소 분해 LLM이 설정 오류(401 등)면 작업 전체를 AI_UNAVAILABLE로 끝낸다(사용자 결정).
    decisions("50013941", 0.93)
    llm.error = CONFIG_ERRORS["auth"]()

    job = run()

    assert job["status"] == "FAILED"
    assert job["error"]["code"] == "AI_UNAVAILABLE"
    assert job["error"]["details"] == {"attempts": 1}
    assert llm.calls == 1
    assert "result" not in job


@pytest.mark.parametrize("first", ["classify", "split_elements"])
def test_both_failures_pick_ai_unavailable_regardless_of_order(
    decisions, llm, first
) -> None:
    # 분류는 CATEGORY_UNMAPPED, 요소 분해는 설정 오류로 둘 다 실패한다. 어느 쪽이 먼저 끝나도
    # AI_UNAVAILABLE(설정·호출 오류)이 CATEGORY_UNMAPPED보다 앞선다. 시스템 오류는 운영자가 알아야 하고,
    # 그 상태의 분류 결과도 믿기 어렵다(2026-11-03 사용자 결정).
    classify_done, elements_done = threading.Event(), threading.Event()
    fake = decisions("CATEGORY_UNMAPPED", 0.9)
    create = fake.create

    def create_in_order(**request) -> dict:
        if first == "split_elements":
            elements_done.wait(5)
            time.sleep(0.2)  # 요소 노드가 실패를 올릴 시간
        reply = create(**request)
        classify_done.set()
        return reply

    async def reply_in_order() -> None:
        if first == "classify":
            await asyncio.to_thread(classify_done.wait, 5)
            await asyncio.sleep(0.2)  # 분류 노드가 실패를 올릴 시간
        elements_done.set()

    fake.create = create_in_order
    llm.before_reply = reply_in_order
    llm.error = CONFIG_ERRORS["auth"]()

    job = run()

    assert job["status"] == "FAILED"
    assert job["error"]["code"] == "AI_UNAVAILABLE"
    assert job["error"]["details"] == {"attempts": 1}


@pytest.mark.parametrize("error", [KeyError("x"), TypeError("x"), ValueError("x")])
def test_classifier_code_bug_is_internal_error_not_ai_unavailable(
    monkeypatch, error
) -> None:
    # 응답 형식 오류는 DecisionUnavailable로만 받는다. 분류 코드의 실제 버그는 가리지 않고 INTERNAL_ERROR로 끝낸다.
    def broken(*args, **kwargs):
        raise error

    monkeypatch.setattr(idea_analysis_module, "classify_category", broken)

    job = run()

    assert job["status"] == "FAILED"
    assert job["error"]["code"] == "INTERNAL_ERROR"


def test_classify_node_logs_model_and_prompt_version(decisions, caplog) -> None:
    decisions("50013941")
    caplog.set_level("INFO", logger="app.graphs.idea_analysis")

    run()

    assert (
        f"model={decisions_module.decision_model()} "
        f"promptVersion={PROMPT_VERSION}" in caplog.text
    )
    # 한 줄 소개 원문은 로그에 남기지 않는다.
    assert REQUEST["oneLiner"] not in caplog.text


def test_classify_run_metadata_has_model_and_prompt_version(decisions) -> None:
    decisions("50013941")
    recorder = RunRecorder()
    graph_input = {"one_liner": REQUEST["oneLiner"], "categories": CATEGORIES}

    asyncio.run(
        idea_analysis_module.idea_analysis_graph.ainvoke(
            graph_input,
            {"callbacks": [recorder], "configurable": {"thread_id": str(uuid.uuid4())}},
        )
    )

    classify_run = next(r for r in recorder.runs if r.name == "classify")
    assert classify_run.metadata["model"] == decisions_module.decision_model()
    assert classify_run.metadata["promptVersion"] == PROMPT_VERSION


def test_elements_node_logs_model_and_prompt_version(decisions, caplog) -> None:
    decisions("50013941")
    caplog.set_level("INFO", logger="app.graphs.idea_analysis")

    run()

    assert (
        f"model={settings.IDEA_MODEL} promptVersion={ELEMENTS_PROMPT_VERSION}"
        in caplog.text
    )
    assert REQUEST["oneLiner"] not in caplog.text


def test_elements_run_metadata_has_model_and_prompt_version(decisions) -> None:
    decisions("50013941")
    recorder = RunRecorder()
    graph_input = {"one_liner": REQUEST["oneLiner"], "categories": CATEGORIES}

    asyncio.run(
        idea_analysis_module.idea_analysis_graph.ainvoke(
            graph_input,
            {"callbacks": [recorder], "configurable": {"thread_id": str(uuid.uuid4())}},
        )
    )

    elements_run = next(r for r in recorder.runs if r.name == "split_elements")
    assert elements_run.metadata["model"] == settings.IDEA_MODEL
    assert elements_run.metadata["promptVersion"] == ELEMENTS_PROMPT_VERSION
