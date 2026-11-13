"""ROC-77: 요청별 LLM 비용 기록과 월 예산 상한(NFR-009).

인사이트 접수의 비용 기록·상한 경계(19.99·20·20.01달러)·상한 뒤 작업 조회는 TC-AI-018 시나리오
(tests/features/ai-insight.feature)가 본다. 여기서는 그보다 세밀한 동작과 다른 접수 경로를 본다.
- LLM 호출 사용량을 작업 합계(job["usage"], 작업 로그)와 이번 달(한국 시간) 누적 파일에 더한다.
- 이번 달 누적 비용이 상한 이상이면 새 생성 요청은 503 AI_BUDGET_EXCEEDED. 작업 조회·ping은 막지 않는다.
- 카테고리 분류(Decisions API) 호출도 비용을 더하고 LangSmith LLM 실행으로 남긴다.
실제 LLM·LangSmith로는 아무것도 보내지 않는다. 예산 파일은 conftest가 임시 폴더로 바꾼다.
"""

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import litellm
import pytest
from fastapi.testclient import TestClient
from langsmith import Client, tracing_context
from langsmith.run_trees import RunTree

from app import budget, settings
from app.classification.decisions import Choice, ask_choice
from app.jobs import jobs
from app.main import app
from tests.draft_text import in_range
from tests.insight_inputs import sample_request

client = TestClient(app)

INTRO_REQUEST = {
    "name": "단호박 찰떡 아이스",
    "categoryName": "아이스크림",
    "price": 3900,
    "unitLabel": "1팩",
    "keyFeatures": "단호박 찰떡",
    "keywords": ["단호박"],
}
CATEGORIES = [
    {
        "id": 1,
        "path": ["식품", "아이스크림/빙수", "아이스크림"],
        "naverCategoryCode": "50000152",
    },
]


def reply(content: str) -> SimpleNamespace:
    usage = SimpleNamespace(prompt_tokens=100, completion_tokens=20, total_tokens=120)
    message = SimpleNamespace(content=content, tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=usage)


@pytest.fixture
def fake_llm(monkeypatch) -> SimpleNamespace:
    """초안 호출에는 초안(draft, 기본은 글자 수 범위 안), 검사 호출에는 문제 없음. 호출마다 비용 0.001달러."""
    fake = SimpleNamespace(draft=in_range("단호박 찰떡 아이스크림입니다."))

    async def fake_acompletion(**kwargs) -> SimpleNamespace:
        name = kwargs["response_format"].get("json_schema", {}).get("name")
        if name == "intro_draft":
            return reply(json.dumps({"description": fake.draft}))
        return reply(json.dumps({"hits": []}))

    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)
    monkeypatch.setattr(litellm, "completion_cost", lambda **_: 0.001)
    return fake


def month_file() -> dict:
    return json.loads(Path(settings.AI_BUDGET_FILE).read_text(encoding="utf-8"))


# ---------- 누적과 상한 ----------


def test_month_key_uses_korean_time() -> None:
    assert budget.month_key(datetime(2026, 10, 31, 15, 30, tzinfo=UTC)) == "2026-11"
    assert budget.month_key(datetime(2026, 10, 31, 14, 59, tzinfo=UTC)) == "2026-10"


def test_record_adds_to_this_month_file() -> None:
    budget.record({"input_tokens": 100, "output_tokens": 20, "total_cost": 0.001})
    budget.record({"input_tokens": 50, "output_tokens": 5, "total_cost": 0.0005})

    assert month_file()[budget.month_key()] == {
        "calls": 2,
        "inputTokens": 150,
        "outputTokens": 25,
        "costUsd": 0.0015,
    }


def test_usage_without_price_counts_tokens_only(caplog) -> None:
    with caplog.at_level(logging.WARNING, logger="app.budget"):
        budget.record({"input_tokens": 10, "output_tokens": 2})

    assert budget.month_usage()["costUsd"] == 0
    assert budget.month_usage()["inputTokens"] == 10
    assert "토큰만" in caplog.text


def test_broken_file_is_set_aside_and_counting_restarts(caplog) -> None:
    Path(settings.AI_BUDGET_FILE).write_text("{깨진", encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="app.budget"):
        assert budget.month_usage()["costUsd"] == 0
    assert "0부터" in caplog.text
    assert (
        Path(settings.AI_BUDGET_FILE + ".broken").read_text(encoding="utf-8") == "{깨진"
    )


def test_saved_month_total_is_continued_after_restart(monkeypatch, tmp_path) -> None:
    # 다시 켠 서버처럼 처음 쓰는 경로의 파일 값에 이어 더한다.
    path = tmp_path / "restart.json"
    path.write_text(
        json.dumps(
            {
                budget.month_key(): {
                    "calls": 3,
                    "inputTokens": 30,
                    "outputTokens": 3,
                    "costUsd": 19.5,
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(settings, "AI_BUDGET_FILE", str(path))

    budget.record({"input_tokens": 10, "output_tokens": 1, "total_cost": 0.5})

    assert month_file()[budget.month_key()] == {
        "calls": 4,
        "inputTokens": 40,
        "outputTokens": 4,
        "costUsd": 20.0,
    }
    assert budget.is_exceeded()  # 기본 상한 $20


def test_unreadable_file_is_not_overwritten_and_memory_keeps_counting(
    monkeypatch, caplog
) -> None:
    # 리뷰 지적: 잠깐 못 읽은 파일을 0으로 보고 덮어쓰면 누적이 사라진다.
    path = Path(settings.AI_BUDGET_FILE)
    saved = json.dumps(
        {
            budget.month_key(): {
                "calls": 1,
                "inputTokens": 1,
                "outputTokens": 1,
                "costUsd": 19.0,
            }
        }
    )
    path.write_text(saved, encoding="utf-8")
    real_read = Path.read_text

    def locked(self, *args, **kwargs):
        if self == path:
            raise PermissionError("잠김")
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", locked)
    monkeypatch.setattr(settings, "AI_MONTHLY_BUDGET_USD", 0.5)
    with caplog.at_level(logging.WARNING, logger="app.budget"):
        budget.record({"input_tokens": 1, "output_tokens": 1, "total_cost": 0.6})

    assert real_read(path, encoding="utf-8") == saved  # 덮어쓰지 않았다
    assert budget.is_exceeded()  # 메모리 누적으로 상한 검사
    assert "메모리로만" in caplog.text

    monkeypatch.setattr(
        Path, "read_text", real_read
    )  # 다시 읽히면 파일 값에 이어 더한다
    budget.record({"input_tokens": 1, "output_tokens": 1, "total_cost": 0.4})
    assert month_file()[budget.month_key()]["costUsd"] == 20.0


def test_write_failure_keeps_memory_total(monkeypatch, caplog) -> None:
    monkeypatch.setattr(settings, "AI_MONTHLY_BUDGET_USD", 0.001)

    def fail(*args, **kwargs):
        raise OSError("읽기 전용")

    monkeypatch.setattr(budget.os, "replace", fail)
    with caplog.at_level(logging.WARNING, logger="app.budget"):
        budget.record({"input_tokens": 1, "output_tokens": 1, "total_cost": 0.002})

    assert budget.is_exceeded()
    assert "쓰지 못했습니다" in caplog.text


def test_zero_limit_never_rejects(monkeypatch) -> None:
    # 상한 아래·같음·초과 경계는 TC-AI-018 시나리오가 본다. 상한 0(끔)만 여기서 본다.
    monkeypatch.setattr(settings, "AI_MONTHLY_BUDGET_USD", 0)
    budget.record({"input_tokens": 1, "output_tokens": 1, "total_cost": 5.0})

    assert budget.is_exceeded() is False


# ---------- 요청별 비용(작업 합계) ----------


def test_job_usage_is_summed_logged_and_not_returned(fake_llm, caplog) -> None:
    with caplog.at_level(logging.INFO, logger="app.jobs"):
        job_id = client.post("/ai/v1/intro-drafts", json=INTRO_REQUEST).json()["jobId"]

    # 설명 초안은 초안·검사 두 번 부른다.
    assert jobs[job_id]["usage"] == {
        "calls": 2,
        "inputTokens": 200,
        "outputTokens": 40,
        "costUsd": 0.002,
    }
    done = next(
        r.getMessage() for r in caplog.records if r.getMessage().startswith("작업 완료")
    )
    assert "calls=2 inputTokens=200 outputTokens=40 costUsd=0.002" in done
    assert "usage" not in client.get(f"/ai/v1/jobs/{job_id}").json()
    assert budget.month_usage()["costUsd"] == 0.002


def test_rewritten_drafts_are_counted_in_usage(fake_llm) -> None:
    # ROC-279: 글자 수 범위 밖이라 다시 쓴 초안 호출도 작업 합계와 달 누적에 더한다.
    fake_llm.draft = "짧은 초안입니다."

    job_id = client.post("/ai/v1/intro-drafts", json=INTRO_REQUEST).json()["jobId"]

    assert jobs[job_id]["usage"]["calls"] == 4  # 초안 3번 + 검사 1번
    assert budget.month_usage()["costUsd"] == 0.004


# ---------- 상한 도달 시 거절 ----------


@pytest.fixture
def used_up(monkeypatch) -> None:
    monkeypatch.setattr(settings, "AI_MONTHLY_BUDGET_USD", 0.001)
    budget.record({"input_tokens": 1, "output_tokens": 1, "total_cost": 0.001})


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/ai/v1/intro-drafts", INTRO_REQUEST),
        ("/ai/v1/insights", sample_request()),
        (
            "/ai/v1/idea-analyses",
            {"oneLiner": "단호박 찰떡 아이스크림", "categories": CATEGORIES},
        ),
    ],
)
def test_generation_is_rejected_when_budget_is_used_up(used_up, path, body) -> None:
    before = len(jobs)

    response = client.post(path, json=body, headers={"X-Request-Id": "req_budget1"})

    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "AI_BUDGET_EXCEEDED"
    assert error["requestId"] == "req_budget1"
    assert len(jobs) == before  # 작업을 만들지 않는다


def test_invalid_input_is_still_400_when_budget_is_used_up(used_up) -> None:
    response = client.post("/ai/v1/intro-drafts", json=INTRO_REQUEST | {"name": " "})

    assert response.status_code == 400


def test_job_query_and_ping_are_not_blocked(used_up) -> None:
    accepted = client.post("/ai/v1/ping", json={"message": "hi"})

    assert accepted.status_code == 202
    assert client.get(f"/ai/v1/jobs/{accepted.json()['jobId']}").status_code == 200


# ---------- 카테고리 분류(Decisions API) ----------


class UsageDecisions:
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


def test_decision_call_adds_cost_and_becomes_langsmith_llm_run(monkeypatch) -> None:
    monkeypatch.setattr(litellm, "cost_per_token", lambda **_: (0.00003, 0.000005))
    fake_client = MagicMock(spec=Client)
    parent = RunTree(name="분류 노드", run_type="chain", client=fake_client)

    with tracing_context(enabled=True, parent=parent, client=fake_client):
        answer = ask_choice(
            UsageDecisions(),
            "지시",
            {"name": "단호박"},
            Choice("고르기", {"50000152": "아이스크림"}),
        )

    assert answer.choice == "50000152"
    run = parent.child_runs[0]
    assert run.run_type == "llm"
    assert run.extra["metadata"]["usage_metadata"] == {
        "input_tokens": 300,
        "output_tokens": 10,
        "total_tokens": 310,
        "total_cost": 0.000035,
    }
    assert run.outputs["answers"][0]["choice"] == "50000152"
    assert budget.month_usage() == {
        "calls": 1,
        "inputTokens": 300,
        "outputTokens": 10,
        "costUsd": 0.000035,
    }
