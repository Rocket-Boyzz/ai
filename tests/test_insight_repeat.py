"""ROC-225: 인사이트 반복 실행의 원인 분류·집계(LLM 호출 없음)."""

from evals.insight.repeat import failure_cause, summarize_repeat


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
    assert (
        failure_cause(
            failed("INSIGHT_VALIDATION_FAILED", ["numbers: x"], ["smallSample: y"])
        )
        == "표본 부족"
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
