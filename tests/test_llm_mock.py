"""ROC-243: LLM_MODE=mock이면 OPENAI_API_KEY 없이 LLM·결정 모델을 부르지 않고 세 그래프가 끝까지 COMPLETED가 된다."""

import httpx
import litellm
import pytest
from fastapi.testclient import TestClient

from app import settings
from app.agents.insight import mock_insight
from app.main import app
from app.tools.validate_insight import validate_insight
from tests.insight_inputs import (
    five_card_input,
    flat_overlap_input,
    key_target_close_input,
    key_target_distinct_input,
    near_tie_input,
    sample_input,
    sample_request,
)
from tests.trend_helpers import fixture, naver_part, phase_one_body

client = TestClient(app)

INPUTS = [
    sample_input,
    five_card_input,
    near_tie_input,
    flat_overlap_input,
    key_target_close_input,
    key_target_distinct_input,
]


@pytest.fixture(autouse=True)
def mock_mode(monkeypatch) -> None:
    monkeypatch.setattr(settings, "LLM_MOCK", True)

    async def forbidden(**kwargs):
        raise AssertionError("mock 모드에서 LLM을 불렀다")

    monkeypatch.setattr(litellm, "acompletion", forbidden)

    # 결정 모델(httpx) 경로도 막는다. 분류 mock 분기가 빠지면 호출 시도로 실패한다.
    def forbidden_decisions(*args, **kwargs):
        raise AssertionError("mock 모드에서 결정 모델을 불렀다")

    monkeypatch.setattr(httpx.Client, "send", forbidden_decisions)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-used")


def job_of(job_id: str) -> dict:
    return client.get(f"/ai/v1/jobs/{job_id}").json()


@pytest.mark.parametrize("make_input", INPUTS)
def test_mock_insight_passes_validation(make_input) -> None:
    agent_input = make_input()

    result = validate_insight(mock_insight(agent_input), agent_input)

    assert result.passed, result.reasons
    metrics = agent_input["metrics"]
    cited = {e.metric: e.value for e in result.insight.evidence}
    assert cited["가상 구매 전환율(%)"] == metrics["가상 구매 전환율(%)"]


@pytest.mark.parametrize("sample", ["insufficient", "preliminary", "judgeable"])
def test_mock_insight_follows_sample_card(sample) -> None:
    agent_input = sample_input()
    for card in agent_input["judgements"]:
        if card["key"] == "sample":
            card["judgement"]["code"] = sample

    result = validate_insight(mock_insight(agent_input), agent_input)

    assert result.passed, result.reasons


def test_mock_insight_job_completes_with_nine_fields() -> None:
    job_id = client.post("/ai/v1/insights", json=sample_request()).json()["jobId"]

    job = job_of(job_id)

    assert job["status"] == "COMPLETED"
    assert job["result"]["attempts"] == 1
    assert set(job["result"]["insight"]) == {
        "conclusion", "summary", "evidence", "target", "improve", "limit", "risk", "next", "charts",
    }  # fmt: skip
    assert all(job["result"]["insight"].values())


def test_mock_idea_analysis_reaches_phase_one_and_finishes_with_failed_naver() -> None:
    body = fixture("all-failed")
    job_id = client.post("/ai/v1/idea-analyses", json=phase_one_body(body)).json()[
        "jobId"
    ]

    waiting = job_of(job_id)
    assert waiting["status"] == "WAITING"
    assert waiting["result"]["category"]["path"] == body["category"]["path"]
    assert waiting["result"]["elements"]

    # 네이버 결과를 모두 failed로 받아도 트렌드 LLM 없이 끝난다.
    resumed = client.post(
        f"/ai/v1/idea-analyses/{job_id}/naver-results", json=naver_part(body)
    )
    done = job_of(job_id)
    assert resumed.status_code == 202
    assert done["status"] == "COMPLETED"
    assert done["result"]["category"] == waiting["result"]["category"]


def test_mock_intro_draft_completes() -> None:
    request = {
        "name": "단호박 찰떡 아이스",
        "categoryName": "아이스크림",
        "price": 3900,
        "unitLabel": "1팩",
        "keyFeatures": "단호박을 갈아 넣은 찰떡 아이스크림",
        "description": "",
        "keywords": ["단호박"],
        "totalAmount": 450.5,
        "amountUnit": "g",
    }

    job = job_of(client.post("/ai/v1/intro-drafts", json=request).json()["jobId"])

    assert job["status"] == "COMPLETED"
    assert job["result"]["description"]
    assert job["result"]["productCheck"]["result"] == "pass"


@pytest.mark.parametrize(
    ("mode", "expected"),
    [(None, False), ("", False), ("real", False), ("MOCK", True), (" mock ", True)],
)
def test_llm_mode_parsing(mode, expected) -> None:
    assert settings.is_llm_mock(mode) is expected


@pytest.mark.parametrize(
    ("name", "key_features", "unit_label"),
    [("떡", "쫀득", "팩"), ("가" * 50, "나" * 500, "다" * 100)],
    ids=["shortest", "longest"],
)
def test_mock_intro_draft_stays_in_length_range(name, key_features, unit_label) -> None:
    # ROC-279: mock 초안도 공백 포함 100~500자라 한 번에 끝난다.
    request = {
        "name": name,
        "categoryName": "떡",
        "price": 1000,
        "unitLabel": unit_label,
        "keyFeatures": key_features,
        "keywords": [],
    }

    result = job_of(client.post("/ai/v1/intro-drafts", json=request).json()["jobId"])[
        "result"
    ]

    assert result["attempts"] == 1
    assert result["lengthCheck"]["result"] == "pass"
