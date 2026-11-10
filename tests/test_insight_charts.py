"""ROC-210(공통 ADR-061): result.insight의 charts·강조. schema 검사가 charts를 보고, 강조가 있어도 기존 검사가 그대로 동작한다.

강조 규칙(항목당 2곳 이하, evidence 금지 등)과 차트 표시 기준은 프롬프트 규칙이라 검사하지 않는다. mock만 표시 기준을 코드로 적용한다.
TC 시나리오 없음: ROC-210 — charts 스키마 검사와 강조가 있어도 기존 검사가 동작하는지(ai-insight.feature에 해당 시나리오 없음).
"""

import json

import pytest

from app.agents.insight import Charts, mock_insight
from app.tools.validate_insight import validate_insight
from tests.insight_inputs import CHARTS, key_target_distinct_input, sample_input
from tests.test_insight_peer_average import BASE_REPLY
from tests.test_insights import INSIGHT, REQUEST, client, llm  # noqa: F401

INPUT = key_target_distinct_input()
OFF_CHARTS = {
    "summary": True,
    "target": False,
    "improve": False,
    "risk": False,
    "limit": True,
}


def run(reply: dict, agent_input: dict | None = None):
    return validate_insight(json.dumps(reply, ensure_ascii=False), agent_input or INPUT)


def with_charts(charts) -> dict:
    return BASE_REPLY | {"charts": charts}


def test_base_reply_with_all_boolean_charts_passes() -> None:
    result = run(BASE_REPLY)
    assert result.passed, result.reasons
    assert BASE_REPLY["charts"] == CHARTS


@pytest.mark.parametrize(
    "flags", [(True,) * 5, (False,) * 5, (True, False, True, False, True)]
)
def test_any_boolean_combination_passes_schema(flags) -> None:
    charts = dict(zip(Charts.model_fields, flags, strict=True))
    assert run(with_charts(charts)).checks["schema"] == "pass"


def test_charts_fields_are_the_five_keys_in_order() -> None:
    assert list(Charts.model_fields) == [
        "summary",
        "target",
        "improve",
        "risk",
        "limit",
    ]


def test_missing_charts_fails_schema_with_charts_reason() -> None:
    reply = {k: v for k, v in BASE_REPLY.items() if k != "charts"}
    result = run(reply)
    assert result.checks == {"schema": "fail"}
    assert result.reasons == ["schema: charts missing"]


def test_charts_missing_a_key_fails_schema() -> None:
    charts = {k: v for k, v in CHARTS.items() if k != "limit"}
    result = run(with_charts(charts))
    assert result.checks == {"schema": "fail"}
    assert result.reasons == ["schema: charts.limit missing"]


def test_charts_extra_key_fails_schema() -> None:
    result = run(with_charts({**CHARTS, "next": True}))
    assert result.checks == {"schema": "fail"}
    assert result.reasons == ["schema: charts.next extra_forbidden"]


@pytest.mark.parametrize("value", ["true", "false", 1, 0, None])
def test_non_boolean_chart_value_fails_schema(value) -> None:
    result = run(with_charts({**CHARTS, "target": value}))
    assert result.checks == {"schema": "fail"}
    assert len(result.reasons) == 1
    assert result.reasons[0].startswith("schema: charts.target ")


@pytest.mark.parametrize("charts", [None, [], "true", True])
def test_charts_not_object_fails_schema(charts) -> None:
    result = run(with_charts(charts))
    assert result.checks == {"schema": "fail"}
    assert result.reasons[0].startswith("schema: charts ")


# ── 강조(**…**): 검사하지 않지만 기존 검사는 그대로 동작한다 ──


def test_emphasized_correct_number_passes_numbers() -> None:
    reply = BASE_REPLY | {
        "summary": "조회 380건, 가상 구매 60건이 관찰됐고 가상 구매 전환율은 **17.7%**입니다."
    }
    result = run(reply)
    assert result.passed, result.reasons


def test_emphasized_unknown_number_fails_numbers() -> None:
    reply = BASE_REPLY | {"summary": "가상 구매 전환율은 **99.9%**입니다."}
    result = run(reply)
    assert result.checks["schema"] == "pass"
    assert result.checks["numbers"] == "fail"


def test_emphasized_banned_phrase_fails_banned_phrases() -> None:
    reply = BASE_REPLY | {"improve": "가격 점검 신호가 없고 **성공을 보장합니다**."}
    result = run(reply)
    assert result.checks["bannedPhrases"] == "fail"


def test_emphasized_judgement_names_do_not_break_judgement_check() -> None:
    reply = BASE_REPLY | {
        "conclusion": "표본은 **판정 가능**하며, 기간 추이는 **변화 판정 없음**입니다.",
        "risk": "기간 추이는 **변화 판정 없음**으로, 반응이 이어지는지는 아직 확인되지 않았습니다.",
    }
    result = run(reply)
    assert result.passed, result.reasons


def test_emphasis_in_next_item_passes() -> None:
    reply = BASE_REPLY | {
        "next": [
            "가상 쇼핑몰에서 **20대 여성** 후보의 반응이 이어지는지 더 확인합니다."
        ]
    }
    result = run(reply)
    assert result.passed, result.reasons


def test_emphasis_inside_next_banned_phrase_still_fails() -> None:
    reply = BASE_REPLY | {"next": ["**적정** 가격인지 가상 쇼핑몰에서 확인합니다."]}
    result = run(reply)
    assert result.checks["bannedPhrases"] == "fail"


@pytest.mark.parametrize("text", ["****", "**  **"])
def test_item_with_only_emphasis_marks_fails_schema(text) -> None:
    for reply in (BASE_REPLY | {"summary": text}, BASE_REPLY | {"next": [text]}):
        result = run(reply)
        assert result.checks["schema"] == "fail"


# ── mock의 charts 표시 기준 ──


def cards_input(**codes: str) -> dict:
    return {
        "metrics": {"고유 조회자 수": 100},
        "judgements": [
            {"key": key, "judgement": {"code": code}} for key, code in codes.items()
        ],
    }


def mock_charts(agent_input: dict) -> dict:
    return json.loads(mock_insight(agent_input))["charts"]


def test_mock_charts_all_true_for_normal_input() -> None:
    charts = mock_charts(
        cards_input(
            sample="judgeable", trend="rising", target="candidates", price="check_price"
        )
    )
    assert charts == CHARTS


@pytest.mark.parametrize(
    ("codes", "name", "expected"),
    [
        ({"target": "insufficient"}, "target", False),
        ({"target": "none"}, "target", False),
        ({"target": "candidates"}, "target", True),
        ({"price": "insufficient"}, "improve", False),
        ({"price": "no_signal"}, "improve", True),
        ({"price": "check_price"}, "improve", True),
        ({"trend": "insufficient"}, "risk", False),
        ({"trend": "not_comparable"}, "risk", False),
        ({"trend": "flat"}, "risk", True),
        ({"trend": "rising"}, "risk", True),
        ({"trend": "falling"}, "risk", True),
    ],
)
def test_mock_charts_follow_each_card_code(codes, name, expected) -> None:
    charts = mock_charts(cards_input(**codes))
    assert charts[name] is expected
    assert charts["summary"] is True
    assert charts["limit"] is True


def test_mock_charts_for_small_sample_without_price_card() -> None:
    # 공통 ADR-061 예시: 24명, sample·trend·target 판정 보류, price 없음
    charts = mock_charts(
        cards_input(sample="insufficient", trend="insufficient", target="insufficient")
    )
    assert charts == OFF_CHARTS


def test_mock_charts_without_cards_are_false_except_summary_and_limit() -> None:
    assert mock_charts({"metrics": {"고유 조회자 수": 100}}) == OFF_CHARTS


def test_mock_insight_with_charts_passes_all_checks() -> None:
    agent_input = sample_input()
    result = validate_insight(mock_insight(agent_input), agent_input)
    assert result.passed, result.reasons


# ── 강조가 검사를 빠져나가지 못한다(검사 전에 `**`를 벗긴다) ──


@pytest.mark.parametrize(
    "improve",
    [
        "가격 점검 신호가 없고 **적정** 가격입니다.",
        "가격 점검 신호가 없고 반드**시 성공합니다.",
        "가격 점검 신호가 없고 확실**히 팔립니다.",
    ],
    ids=["appropriate-price", "surely-success", "surely-sell"],
)
def test_emphasis_inside_banned_phrase_still_fails(improve) -> None:
    assert run(BASE_REPLY | {"improve": improve}).checks["bannedPhrases"] == "fail"


def test_emphasis_inside_judgement_pattern_still_fails_judgement() -> None:
    plain = BASE_REPLY | {"risk": "주별 전환율이 떨어지고 있습니다."}
    assert run(plain).checks["judgement"] == "fail"
    split = BASE_REPLY | {"risk": "주별 전환율이 떨**어지고 있습니다."}
    assert run(split).checks["judgement"] == "fail"


def test_single_asterisk_is_not_stripped() -> None:
    reply = BASE_REPLY | {"improve": "가격 점검 신호가 없고 적정* 가격입니다."}
    assert run(reply).checks["bannedPhrases"] == "pass"


def test_result_insight_keeps_emphasis_in_job_result(llm) -> None:  # noqa: F811
    emphasized = INSIGHT | {
        "summary": "고유 조회자 **100명** 중 15명이 가상 구매했습니다."
    }
    llm.replies.append(json.dumps(emphasized, ensure_ascii=False))

    job_id = client.post("/ai/v1/insights", json=REQUEST).json()["jobId"]
    job = client.get(f"/ai/v1/jobs/{job_id}").json()

    assert job["status"] == "COMPLETED"
    assert job["result"]["insight"]["summary"] == emphasized["summary"]
    assert job["result"]["attempts"] == 1


def test_sentence_count_after_emphasized_number() -> None:
    reply = BASE_REPLY | {
        "summary": "전환율은 **17.7%**. 조회 380건입니다. 가상 구매 60건입니다. 관찰 범위 안의 값입니다."
    }
    result = run(reply)
    assert result.checks["judgement"] == "fail"
    assert any("summary" in r for r in result.reasons)


def test_sentence_count_allows_three_sentences_with_emphasized_number() -> None:
    reply = BASE_REPLY | {
        "summary": "전환율은 **17.7%**. 조회 380건입니다. 가상 구매 60건입니다."
    }
    assert run(reply).passed
