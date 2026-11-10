"""ROC-225: 인사이트 반복 실행의 원인 분류·집계(LLM 호출 없음)."""

import asyncio

from evals.insight.repeat import (
    failure_cause,
    markdown,
    run_all,
    summarize_repeat,
)


def failed(code, *attempt_reasons):
    attempts = [{"attempt": i + 1, "reasons": r} for i, r in enumerate(attempt_reasons)]
    return {
        "case": 1,
        "run": 1,
        "status": "FAILED",
        "code": code,
        "attempts": len(attempts),
        "failedAttempts": attempts,
        "replies": [],
        "usage": [],
    }


def test_원인_분류():
    assert failure_cause({"status": "COMPLETED"}) is None
    assert failure_cause(failed("AI_UNAVAILABLE", ["llm: Timeout"])) == "LLM 호출"
    assert failure_cause(failed("NO_DATA")) == "표본 부족"
    assert failure_cause(failed("INTERNAL_ERROR")) == "기타"
    assert failure_cause(failed("INSIGHT_VALIDATION_FAILED", ["numbers: x"])) == "검증"
    # 소표본 인용 실패도 검증이다(NO_DATA만 표본 부족, ADR 2026-11-09 결정 1)
    assert (
        failure_cause(failed("INSIGHT_VALIDATION_FAILED", ["smallSample: y"])) == "검증"
    )


def test_집계():
    ok = {
        "case": 1,
        "run": 2,
        "status": "COMPLETED",
        "attempts": 2,
        "failedAttempts": [{"attempt": 1, "reasons": ["schema: a", "schema: b"]}],
        "replies": ["r", "r"],
        "usage": [{"input_tokens": 10, "output_tokens": 5, "total_cost": 0.5}],
    }
    bad = failed("INSIGHT_VALIDATION_FAILED", ["numbers: x"], ["numbers: x"])
    s = summarize_repeat([ok, bad])
    assert (s["runs"], s["failed"], s["failRate"]) == (2, 1, 0.5)
    assert s["causes"] == {"검증": 1}
    assert s["failedCheckAttempts"] == {"numbers": 2, "schema": 1}
    assert s["costUsd"] == 0.5 and s["inputTokens"] == 10


def test_비용_상한이면_일부만_실행하고_멈춤():
    ran = []

    async def fake_run_once(case, run_no, limit):
        async with limit:
            ran.append((case, run_no))
            await asyncio.sleep(0)
            return {
                "case": case,
                "run": run_no,
                "status": "COMPLETED",
                "attempts": 1,
                "failedAttempts": [],
                "replies": ["r"],
                "usage": [{"total_cost": 1.0}],
            }

    records, stopped = asyncio.run(
        run_all(fake_run_once, [1, 2], runs=50, max_cost=3.0, concurrency=2)
    )
    assert stopped
    # 상한(3) 이후 이미 들어간 동시 실행 수(2)만큼만 넘을 수 있다
    assert 4 <= len(records) <= 6 < 100
    assert len(records) == len(ran)


def test_상한_안이면_전부_실행():
    async def fake_run_once(case, run_no, limit):
        async with limit:
            return {
                "case": case,
                "run": run_no,
                "status": "COMPLETED",
                "attempts": 1,
                "failedAttempts": [],
                "replies": [],
                "usage": [],
            }

    records, stopped = asyncio.run(
        run_all(fake_run_once, [1], runs=10, max_cost=1.0, concurrency=3)
    )
    assert not stopped and len(records) == 10


def test_빈_기록과_비용_없음():
    s = summarize_repeat([])
    assert s["runs"] == 0 and s["failRate"] is None and s["costUsd"] is None
    meta = {
        "date": "d",
        "json": "j",
        "model": "m",
        "commit": "c",
        "runsPerCase": 0,
        "maxCostUsd": 2,
        "stoppedByBudget": False,
        "seconds": 0,
        "concurrency": 1,
    }
    text = markdown(meta, s, {})
    assert "| 총 회차 | 0 |" in text and "모름" in text and "(실패 없음)" in text
