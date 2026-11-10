"""ROC-92·94: POST /ai/v1/insights가 202로 접수하고, 요청의 input(집계·서버 판정)으로 8개 항목 인사이트를 만든다."""

import json
import logging
from types import SimpleNamespace
from typing import get_origin

import litellm
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import settings
from app.agents.insight import (
    RESPONSE_SCHEMA,
    SCHEMA_NAME,
    SYSTEM_PROMPT,
    Charts,
    Evidence,
    Insight,
)
from app.graphs.insight import MAX_ATTEMPTS
from app.llm import json_schema_format
from app.main import app
from tests.insight_inputs import CHARTS, sample_input, sample_request
from tests.llm_errors import CONFIG_ERRORS, TRANSIENT_ERRORS

client = TestClient(app)

REQUEST = sample_request()
INSIGHT = {
    "conclusion": "판정 가능한 표본이고, 출시 여부를 정하려면 추가 검증이 필요합니다.",
    "summary": "고유 조회자 100명 중 15명이 가상 구매했습니다.",
    "evidence": [
        {"metric": "고유 조회자 수", "value": 100},
        {"metric": "가상 구매 전환율(%)", "value": 15},
    ],
    "target": "서버 판정에 핵심 타깃 후보가 없어 핵심 타깃을 정하기 어렵습니다.",
    "improve": "카테고리 대비 반응이 낮지 않아 가격을 먼저 점검할 근거는 없습니다.",
    "limit": "연령대 40대는 고유 조회자가 30명 미만이라 해석에 한계가 있습니다.",
    "risk": "고객군별 반응 차이는 아직 확인되지 않아 특정 고객층에 맞춘 판단은 이릅니다.",
    "next": [
        "고객군별 표본을 더 모아 전환율을 다시 확인합니다.",
        "기간을 늘려 주별 추이를 다시 봅니다.",
    ],
    "charts": dict(CHARTS),
}


@pytest.fixture
def llm(monkeypatch) -> SimpleNamespace:
    """실제 LLM 대신 replies에 넣은 응답(없으면 INSIGHT)을 돌려주고, 호출 인자를 calls에 모은다."""
    fake = SimpleNamespace(calls=[], replies=[])

    async def fake_acompletion(**kwargs) -> SimpleNamespace:
        fake.calls.append(kwargs)
        content = fake.replies.pop(0) if fake.replies else json.dumps(INSIGHT)
        if isinstance(content, Exception):
            raise content
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
        )

    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)
    return fake


def test_insight_request_returns_job_and_completes(llm) -> None:
    accepted = client.post("/ai/v1/insights", json=REQUEST)
    job_id = accepted.json()["jobId"]
    job = client.get(f"/ai/v1/jobs/{job_id}").json()

    assert accepted.status_code == 202
    assert accepted.json() == {"jobId": job_id, "type": "insight", "status": "CREATED"}
    assert job["status"] == "COMPLETED"
    assert job["result"] == {
        "attempts": 1,
        "insight": INSIGHT,
        "checks": {
            "schema": "pass",
            "numbers": "pass",
            "bannedPhrases": "pass",
            "smallSample": "pass",
            "judgement": "pass",
        },
        "failedAttempts": [],
    }
    assert len(llm.calls) == 1


def test_insight_agent_gets_input_with_structured_output(llm) -> None:
    client.post("/ai/v1/insights", json=REQUEST)

    call = llm.calls[0]
    system, user = call["messages"]
    assert call["model"] == settings.INSIGHT_MODEL
    assert call["timeout"] == settings.LLM_TIMEOUT_SECONDS
    # ROC-97: JSON 스키마 strict 구조화 출력
    assert call["response_format"] == json_schema_format(SCHEMA_NAME, RESPONSE_SCHEMA)
    # 에이전트에는 도구를 주지 않는다.
    assert "tools" not in call
    assert system == {"role": "system", "content": SYSTEM_PROMPT}
    assert user["role"] == "user"
    assert "<집계>" in user["content"]
    assert '"가상 구매 전환율(%)": 15' in user["content"]


def test_insight_agent_gets_request_input_unchanged(llm) -> None:
    # ROC-94: 요청의 input을 고치거나 다시 계산하지 않고 그대로 에이전트에 넘긴다(AIR-013).
    client.post("/ai/v1/insights", json=REQUEST)

    user = llm.calls[0]["messages"][1]["content"]
    sent = json.loads(user.split("<집계>")[1].split("</집계>")[0])
    assert sent == sample_input()


def test_unknown_input_fields_are_ignored(llm) -> None:
    # BE가 나중에 지표·카드·필드를 더해도 받는다. 모르는 필드는 에이전트에 넘기지 않는다.
    body = sample_request()
    body["input"]["newField"] = "무시"
    body["input"]["metrics"]["새 지표"] = 3
    body["input"]["judgements"][0]["extra"] = "무시"
    body["extra"] = 1

    response = client.post("/ai/v1/insights", json=body)

    assert response.status_code == 202
    user = llm.calls[0]["messages"][1]["content"]
    assert "newField" not in user and "extra" not in user
    assert '"새 지표": 3' in user


@pytest.mark.parametrize("code", ["close", "distinct"])
def test_key_target_gap_is_passed_to_agent(llm, code) -> None:
    # ROC-239: backend(ROC-212)가 보내는 핵심 타깃 1·2위 판정 코드를 버리지 않고 그대로 에이전트에 넘긴다.
    body = sample_request()
    body["input"]["keyTargetGap"] = {"code": code}

    assert client.post("/ai/v1/insights", json=body).status_code == 202
    user = llm.calls[0]["messages"][1]["content"]
    sent = json.loads(user.split("<집계>")[1].split("</집계>")[0])
    assert sent == body["input"]


@pytest.mark.parametrize("value", [None, "missing"], ids=["null", "missing"])
def test_absent_key_target_gap_is_not_passed_to_agent(llm, value) -> None:
    # ROC-239: 후보 2개 미만이면 backend는 키를 넣지 않는다. null도 키 없음과 같게 보고 에이전트에 넘기지 않는다.
    body = sample_request()
    if value is None:
        body["input"]["keyTargetGap"] = None

    assert client.post("/ai/v1/insights", json=body).status_code == 202
    assert "keyTargetGap" not in llm.calls[0]["messages"][1]["content"]


@pytest.mark.parametrize(
    ("gap", "field"),
    [
        ({"code": "near"}, "input.keyTargetGap.code"),
        ({"code": "CLOSE"}, "input.keyTargetGap.code"),
        ({"code": ""}, "input.keyTargetGap.code"),
        ({"code": None}, "input.keyTargetGap.code"),
        ({}, "input.keyTargetGap.code"),
        ("close", "input.keyTargetGap"),
    ],
    ids=["unknown", "upper", "blank", "null-code", "no-code", "not-object"],
)
def test_invalid_key_target_gap_is_rejected(llm, gap, field) -> None:
    # ROC-239: code는 close·distinct만 받는다. 다른 값은 고치지 않고 400으로 거절한다(metrics 값과 같은 관례).
    body = sample_request()
    body["input"]["keyTargetGap"] = gap

    assert invalid_input_fields(body) == [field]
    assert llm.calls == []


@pytest.mark.parametrize("viewers", [0, None], ids=["zero", "missing"])
def test_no_unique_viewers_ends_with_no_data_without_llm(llm, viewers) -> None:
    body = sample_request()
    if viewers is None:
        del body["input"]["metrics"]["고유 조회자 수"]
    else:
        body["input"]["metrics"]["고유 조회자 수"] = viewers

    job_id = client.post("/ai/v1/insights", json=body).json()["jobId"]
    job = client.get(f"/ai/v1/jobs/{job_id}").json()

    assert job["status"] == "FAILED"
    assert job["error"]["code"] == "NO_DATA"
    assert job["error"]["details"] == {}
    assert "result" not in job
    assert llm.calls == []


def test_one_unique_viewer_is_not_no_data(llm) -> None:
    # ROC-211: NO_DATA(표본 부족)는 조회자 0명뿐이다. 1~29명은 소표본이어도 리포트를 만든다(결론 보류는 리포트 안에서).
    body = sample_request()
    body["input"]["metrics"]["고유 조회자 수"] = 1
    body["input"]["smallSample"] = True
    sample_card = next(j for j in body["input"]["judgements"] if j["key"] == "sample")
    sample_card["judgement"]["code"] = "insufficient"
    # 집계(1명)·판정 보류에 맞는 응답이라 검사를 모두 통과한다. 다른 이유로 실패하면 COMPLETED가 아니다.
    llm.replies.append(
        json.dumps(
            {
                **INSIGHT,
                "conclusion": "표본이 충분하지 않아 추가 수집이 필요합니다.",
                "summary": "고른 기간의 고유 조회자는 1명입니다.",
                "evidence": [{"metric": "고유 조회자 수", "value": 1}],
            }
        )
    )

    job_id = client.post("/ai/v1/insights", json=body).json()["jobId"]
    job = client.get(f"/ai/v1/jobs/{job_id}").json()

    assert job["status"] == "COMPLETED", job.get("error")
    assert job["result"]["attempts"] == 1
    assert len(llm.calls) == 1


def test_input_without_cards_still_runs(llm) -> None:
    # 카드가 없는 항목은 판정하지 않은 것으로 본다(명세 6절). judgements가 비어 있어도 작업은 돈다.
    body = sample_request()
    body["input"]["judgements"] = []

    job_id = client.post("/ai/v1/insights", json=body).json()["jobId"]
    job = client.get(f"/ai/v1/jobs/{job_id}").json()

    assert job["status"] == "COMPLETED"


def test_prompt_reads_judgement_codes_and_missing_cards() -> None:
    # 프롬프트가 영문 입력 필드와 code, 카드 없음 규칙을 설명한다.
    for word in (
        "judgements",
        "judgement.code",
        "smallSampleGroups",
        "keyTargetGroups",
    ):
        assert word in SYSTEM_PROMPT
    for code in (
        "insufficient",
        "preliminary",
        "judgeable",
        "not_comparable",
        "candidates",
    ):
        assert code in SYSTEM_PROMPT


@pytest.mark.parametrize(
    "reply",
    ["JSON이 아닌 응답", '{"summary": "risk 항목이 없음"}'],
    ids=["not-json", "missing-fields"],
)
def test_schema_failure_is_not_exposed(llm, reply) -> None:
    # ROC-93: 형식 오류 결과는 노출하지 않는다. ROC-97: 3번 모두 실패하면 작업이 끝난다.
    llm.replies.extend([reply] * MAX_ATTEMPTS)

    job = run_insight()

    assert job["status"] == "FAILED"
    assert job["error"]["code"] == "INSIGHT_VALIDATION_FAILED"
    assert job["error"]["details"]["attempts"] == MAX_ATTEMPTS
    failed = job["error"]["details"]["failedAttempts"]
    assert [f["attempt"] for f in failed] == [1, 2, 3]
    assert all(f["reasons"][0].startswith("schema: ") for f in failed)
    assert "result" not in job


def test_number_mismatch_is_not_exposed(llm) -> None:
    # ROC-93: 근거 지표 값이 집계와 다르거나 문장 속 수치가 집계에 없으면 노출하지 않는다.
    reply = json.dumps(
        {
            **INSIGHT,
            "summary": "고유 조회자 100명 중 1,234명이 가상 구매했습니다.",
            "evidence": [{"metric": "가상 구매 전환율(%)", "value": 20}],
        }
    )
    llm.replies.extend([reply] * MAX_ATTEMPTS)

    job = run_insight()

    assert job["status"] == "FAILED"
    assert job["error"]["code"] == "INSIGHT_VALIDATION_FAILED"
    assert job["error"]["details"]["failedAttempts"][0]["reasons"] == [
        "numbers: 근거 지표 '가상 구매 전환율(%)' 값 다름(인용 20, 집계 15)",
        "numbers: summary에 집계에 없는 수치 '1,234명'",
    ]
    assert "result" not in job


def test_invalid_llm_reply_is_not_logged_verbatim(llm, caplog) -> None:
    # 스키마 검증 오류에는 응답 원문(input_value)이 들어가므로, 사유에는 실패한 필드 위치만 남아야 한다.
    # 사유는 작업 오류 details로만 나간다. 로그에는 오류 코드와 시도 수만 남는다(ROC-97).
    llm.replies.extend(
        ['{"summary": "응답원문표식", "evidence": "응답원문표식"}'] * MAX_ATTEMPTS
    )

    job = run_insight()

    assert job["status"] == "FAILED"
    assert "응답원문표식" not in caplog.text
    details = json.dumps(job["error"]["details"], ensure_ascii=False)
    assert "응답원문표식" not in details
    assert "evidence" in details


def run_insight() -> dict:
    job_id = client.post("/ai/v1/insights", json=REQUEST).json()["jobId"]
    return client.get(f"/ai/v1/jobs/{job_id}").json()


def user_prompts(llm) -> list[str]:
    return [call["messages"][1]["content"] for call in llm.calls]


MISSING_RISK = json.dumps({k: v for k, v in INSIGHT.items() if k != "risk"})


def test_first_attempt_has_no_retry_section_and_retry_has_reasons_outside_metrics(
    llm,
) -> None:
    # ROC-97: 실패 사유는 다시 만들 때만, <집계> 밖 별도 구역에 넣는다. 직전 응답 원문은 넣지 않는다.
    llm.replies.append(json.dumps({**INSIGHT, "summary": "응답원문표식 1,234명"}))

    job = run_insight()

    first, second = user_prompts(llm)
    assert job["status"] == "COMPLETED"
    assert "<이전 검사 실패 사유>" not in first
    retry = second.split("</집계>")[1]
    assert "<이전 검사 실패 사유>" in retry
    for reason in job["result"]["failedAttempts"][0]["reasons"]:
        assert reason in retry
    assert "응답원문표식" not in second
    assert second.split("</집계>")[0] == first.split("</집계>")[0]


def test_retry_after_llm_error_records_it_without_retry_section(llm) -> None:
    # 고칠 인사이트가 없으므로 LLM 오류 사유는 프롬프트에 넣지 않고 failedAttempts에만 남긴다.
    llm.replies.append(TRANSIENT_ERRORS["timeout"]())

    job = run_insight()

    assert job["status"] == "COMPLETED"
    assert job["result"]["attempts"] == 2
    assert job["result"]["failedAttempts"] == [
        {"attempt": 1, "reasons": ["llm: Timeout"]}
    ]
    assert "<이전 검사 실패 사유>" not in user_prompts(llm)[1]


NUMBERS_MISMATCH = json.dumps(
    {**INSIGHT, "evidence": [{"metric": "가상 구매 전환율(%)", "value": 20}]}
)


def test_only_latest_check_failure_reasons_are_passed(llm) -> None:
    llm.replies.extend([NUMBERS_MISMATCH, MISSING_RISK])

    run_insight()

    third = user_prompts(llm)[2]
    assert "schema: risk missing" in third
    assert "numbers: " not in third


def test_llm_error_attempt_is_skipped_for_latest_check_failure_reasons(llm) -> None:
    # 1번 검사 실패, 2번 Timeout이면 3번에는 1번 사유가 들어간다.
    llm.replies.extend([MISSING_RISK, TRANSIENT_ERRORS["timeout"]()])

    run_insight()

    third = user_prompts(llm)[2]
    assert "schema: risk missing" in third
    assert "llm: Timeout" not in third


def test_success_on_last_attempt_completes_with_two_failed_attempts(llm) -> None:
    llm.replies.extend([MISSING_RISK, NUMBERS_MISMATCH])

    job = run_insight()

    assert job["status"] == "COMPLETED"
    assert job["result"]["attempts"] == MAX_ATTEMPTS
    assert [f["attempt"] for f in job["result"]["failedAttempts"]] == [1, 2]


@pytest.mark.parametrize(
    ("replies", "code"),
    [
        ([MISSING_RISK, MISSING_RISK, "rate_limit"], "AI_UNAVAILABLE"),
        (["server", "server", MISSING_RISK], "INSIGHT_VALIDATION_FAILED"),
        (["timeout", "rate_limit", "unavailable"], "AI_UNAVAILABLE"),
    ],
    ids=["last-llm-error", "last-validation", "all-llm-errors"],
)
def test_three_failures_use_last_attempt_kind_for_code(llm, replies, code) -> None:
    # ROC-97: 3번 모두 실패하면 마지막 시도의 실패 종류로 오류 코드를 정한다.
    llm.replies.extend(
        TRANSIENT_ERRORS[r]() if r in TRANSIENT_ERRORS else r for r in replies
    )

    job = run_insight()

    assert job["status"] == "FAILED"
    assert job["error"]["code"] == code
    details = job["error"]["details"]
    assert details["attempts"] == MAX_ATTEMPTS
    assert [f["attempt"] for f in details["failedAttempts"]] == [1, 2, 3]
    assert len(llm.calls) == MAX_ATTEMPTS
    assert "result" not in job


@pytest.mark.parametrize("kind", sorted(CONFIG_ERRORS))
def test_config_error_after_validation_failure_stops_without_retry(llm, kind) -> None:
    llm.replies.extend([MISSING_RISK, CONFIG_ERRORS[kind]()])

    job = run_insight()

    assert job["status"] == "FAILED"
    assert job["error"]["code"] == "AI_UNAVAILABLE"
    details = job["error"]["details"]
    assert details["attempts"] == 2
    assert details["failedAttempts"][0]["reasons"] == ["schema: risk missing"]
    assert details["failedAttempts"][1]["reasons"][0].startswith("llm: ")
    assert len(llm.calls) == 2


def test_llm_error_message_is_not_in_details_or_logs(llm, caplog) -> None:
    error = TRANSIENT_ERRORS["timeout"]()
    error.message = "비밀메시지표식"
    llm.replies.extend([error] * MAX_ATTEMPTS)

    job = run_insight()

    assert "비밀메시지표식" not in json.dumps(job, ensure_ascii=False)
    assert "비밀메시지표식" not in caplog.text


def test_numbers_failure_reason_text_is_not_logged(llm, caplog) -> None:
    # numbers 사유에는 LLM이 쓴 지표 이름이 그대로 들어간다. 작업 실패 로그에도 남기지 않는다.
    caplog.set_level(logging.DEBUG)
    reply = json.dumps(
        {**INSIGHT, "evidence": [{"metric": "응답원문지표", "value": 1}]}
    )
    llm.replies.extend([reply] * MAX_ATTEMPTS)

    job = run_insight()

    assert job["error"]["code"] == "INSIGHT_VALIDATION_FAILED"
    assert "응답원문지표" in json.dumps(job, ensure_ascii=False)
    assert "응답원문지표" not in caplog.text


def test_failed_checks_and_attempt_are_logged(llm, caplog) -> None:
    caplog.set_level(logging.INFO, logger="app.graphs.insight")
    llm.replies.append(MISSING_RISK)

    run_insight()

    assert "인사이트 검사 실패 attempt=1 failedChecks=schema" in caplog.text
    assert "인사이트 검사 통과 attempt=2" in caplog.text


def strict_objects(schema: dict):
    """스키마 안의 모든 object를 돌려준다."""
    if schema.get("type") == "object":
        yield schema
        for child in schema["properties"].values():
            yield from strict_objects(child)
    elif schema.get("type") == "array":
        yield from strict_objects(schema["items"])


def test_response_schema_matches_insight_model_and_strict_rules() -> None:
    # ROC-97: 구조화 출력 스키마가 Insight·Evidence 모델과 어긋나면 실패한다.
    props = RESPONSE_SCHEMA["properties"]
    assert list(props) == list(Insight.model_fields)
    assert list(props["evidence"]["items"]["properties"]) == list(Evidence.model_fields)
    assert props["evidence"]["items"]["properties"]["value"] == {"type": "number"}
    assert props["evidence"]["items"]["properties"]["metric"] == {"type": "string"}
    assert props["next"]["items"] == {"type": "string"}
    charts = props["charts"]
    assert charts["type"] == "object"
    assert list(charts["properties"]) == list(Charts.model_fields)
    assert all(p == {"type": "boolean"} for p in charts["properties"].values())
    for name, field in Insight.model_fields.items():
        if name == "charts":
            continue
        expected = "array" if get_origin(field.annotation) is list else "string"
        assert props[name]["type"] == expected, name
    for obj in strict_objects(RESPONSE_SCHEMA):
        assert obj["additionalProperties"] is False
        assert obj["required"] == list(obj["properties"])


def test_reversed_range_returns_invalid_range(llm) -> None:
    response = client.post(
        "/ai/v1/insights",
        json={**REQUEST, "from": "2026-11-03", "to": "2026-11-02"},
        headers={"X-Request-Id": "req_from_backend"},
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_RANGE"
    assert response.json()["error"]["requestId"] == "req_from_backend"
    assert llm.calls == []


def test_same_day_range_is_accepted(llm) -> None:
    response = client.post(
        "/ai/v1/insights", json={**REQUEST, "from": "2026-11-02", "to": "2026-11-02"}
    )

    assert response.status_code == 202


@pytest.mark.parametrize(
    ("field", "value"),
    [("unit", "month"), ("productId", "not-a-uuid"), ("from", "2026/10/20")],
)
def test_invalid_field_returns_invalid_input(llm, field, value) -> None:
    response = client.post("/ai/v1/insights", json={**REQUEST, field: value})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_INPUT"
    fields = response.json()["error"]["details"]["fields"]
    assert [f["field"] for f in fields] == [field]


def invalid_input_fields(body: dict) -> list[str]:
    response = client.post("/ai/v1/insights", json=body)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_INPUT"
    return [f["field"] for f in response.json()["error"]["details"]["fields"]]


def test_unit_day_is_rejected(llm) -> None:
    assert invalid_input_fields({**REQUEST, "unit": "day"}) == ["unit"]
    assert llm.calls == []


def test_missing_input_is_rejected(llm) -> None:
    body = {k: v for k, v in REQUEST.items() if k != "input"}

    assert invalid_input_fields(body) == ["input"]
    assert llm.calls == []


@pytest.mark.parametrize(
    "field",
    [
        "range",
        "collectionBasis",
        "smallSampleRule",
        "smallSample",
        "metrics",
        "smallSampleGroups",
        "keyTargetGroups",
        "judgements",
    ],
)
def test_missing_input_field_is_rejected(llm, field) -> None:
    body = sample_request()
    del body["input"][field]

    assert invalid_input_fields(body) == [f"input.{field}"]


def test_missing_nested_fields_have_paths(llm) -> None:
    body = sample_request()
    del body["input"]["range"]["timezone"]
    del body["input"]["judgements"][1]["judgement"]["code"]
    del body["input"]["judgements"][2]["basis"]

    assert invalid_input_fields(body) == [
        "input.range.timezone",
        "input.judgements.1.judgement.code",
        "input.judgements.2.basis",
    ]


@pytest.mark.parametrize(
    "value",
    ["15", True, None, [1], {"a": 1}],
    ids=["str", "bool", "null", "list", "dict"],
)
def test_non_number_metric_is_rejected_with_metric_path(llm, value) -> None:
    body = sample_request()
    body["input"]["metrics"]["고유 조회자 수"] = value

    assert invalid_input_fields(body) == ["input.metrics.고유 조회자 수"]
    assert llm.calls == []


def test_small_sample_must_be_boolean(llm) -> None:
    body = sample_request()
    body["input"]["smallSample"] = "false"

    assert invalid_input_fields(body) == ["input.smallSample"]


def test_invalid_input_error_does_not_echo_values(llm) -> None:
    body = sample_request()
    body["input"]["metrics"]["고유 조회자 수"] = "원문표식"

    response = client.post("/ai/v1/insights", json=body)

    assert "원문표식" not in response.text


def test_insight_fields_start_with_conclusion() -> None:
    # ROC-92: 대시보드 시안 순서대로 한 줄 결론(conclusion)이 맨 앞인 8개 항목 뒤에 charts(ADR-061)가 붙는다.
    assert list(Insight.model_fields) == [
        "conclusion",
        "summary",
        "evidence",
        "target",
        "improve",
        "limit",
        "risk",
        "next",
        "charts",
    ]


def test_insight_schema_accepts_nine_fields_with_next_list_and_charts() -> None:
    insight = Insight.model_validate_json(json.dumps(INSIGHT))

    assert insight.model_dump() == INSIGHT


@pytest.mark.parametrize(
    "reply",
    [
        {k: v for k, v in INSIGHT.items() if k != "conclusion"},
        {**INSIGHT, "next": "추가 검증 사항을 문자열 하나로 씀"},
        {**INSIGHT, "next": []},
    ],
    ids=["no-conclusion", "next-not-list", "next-empty"],
)
def test_insight_schema_rejects_missing_conclusion_or_bad_next(reply) -> None:
    # ROC-92: conclusion이 없거나 next가 1개 이상의 목록이 아니면 스키마에 맞지 않는다.
    with pytest.raises(ValidationError):
        Insight.model_validate_json(json.dumps(reply))


def test_huge_int_metric_is_rejected_not_500(llm) -> None:
    # 10**400은 math.isfinite에서 OverflowError가 나던 값이다. JSON 숫자 그대로 보낸다.
    text = json.dumps(sample_request()).replace(
        '"고유 조회자 수": 100', f'"고유 조회자 수": 1{"0" * 400}'
    )
    response = client.post(
        "/ai/v1/insights", content=text, headers={"Content-Type": "application/json"}
    )

    assert response.status_code in (202, 400)
    if response.status_code == 400:
        assert response.json()["error"]["code"] == "INVALID_INPUT"


def test_check_number_accepts_huge_int_and_rejects_non_finite() -> None:
    from app.insight_input import check_number

    assert check_number(10**400) == 10**400
    for bad in (float("inf"), float("nan"), True):
        with pytest.raises(ValueError):
            check_number(bad)


@pytest.mark.parametrize(
    "metrics",
    [
        {"": 1},
        {"가" * 101: 1},
        {f"지표 {i}": i for i in range(501)},
    ],
    ids=["empty-key", "long-key", "too-many"],
)
def test_metrics_key_bounds_are_rejected(llm, metrics) -> None:
    body = sample_request()
    body["input"]["metrics"] = metrics

    assert invalid_input_fields(body) == ["input.metrics"]
    assert llm.calls == []


def test_metrics_key_bounds_allow_the_limits(llm) -> None:
    body = sample_request()
    body["input"]["metrics"] = {"가" * 100: 1, "고유 조회자 수": 100} | {
        f"지표 {i}": i for i in range(498)
    }

    assert client.post("/ai/v1/insights", json=body).status_code == 202
