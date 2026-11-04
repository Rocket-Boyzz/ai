"""ROC-86: POST /ai/v1/idea-analyses가 202로 접수하고, 한 줄 소개를 서비스 세부 카테고리 하나로 분류한다.

Decisions API는 부르지 않는다. 가짜 결정 클라이언트로 요청 내용과 결과 처리만 확인한다.
"""

import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.tracers.base import BaseTracer

from app.classification import category as category_module
from app.classification import decisions as decisions_module
from app.classification.decisions import DecisionUnavailable
from app.classification.prompts import PROMPT_VERSION
from app.graphs import idea_analysis as idea_analysis_module
from app.main import app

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

    assert job["status"] == "COMPLETED"
    assert job["result"]["category"] == {
        "id": 12,
        "path": ["식품", "라면/면류", "봉지라면"],
        "naverCategoryCode": "50013941",
        "confidence": 0.93,
        "needsConfirmation": False,
    }


def test_low_confidence_category_needs_confirmation(decisions) -> None:
    decisions("50014000", 0.6)

    job = run()

    assert job["status"] == "COMPLETED"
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


def test_unmapped_category_fails_job(decisions) -> None:
    decisions("CATEGORY_UNMAPPED", 0.88)

    job = run()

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
            graph_input, {"callbacks": [recorder]}
        )
    )

    classify_run = next(r for r in recorder.runs if r.name == "classify")
    assert classify_run.metadata["model"] == decisions_module.decision_model()
    assert classify_run.metadata["promptVersion"] == PROMPT_VERSION
