"""ROC-93: validate_insight의 수치 뽑기·허용 값 규칙(ai ADR 2026-11-02 결정 1·2). TC 수준 동작은 ai-insight.feature에 있다."""

import json
from decimal import Decimal

import pytest

from app.tools.metrics import to_agent_input
from app.tools.sample_metrics import SAMPLE_METRICS
from app.tools.validate_insight import (
    allowed_numbers,
    extract_numbers,
    metric_unit,
    validate_insight,
)


def numbers(text: str) -> list[tuple[str, str | None]]:
    return [(str(n.value), n.unit) for n in extract_numbers(text)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("전환율은 14.6%입니다", [("14.6", "%")]),
        ("조회 수 1,000건", [("1000", "건")]),
        ("조회자 30 명", [("30", "명")]),  # 단위 앞 공백 한 칸까지
        ("구매 3회", [("3", "건")]),  # 회는 건과 같은 단위
        ("평균보다 5%p 높습니다", [("5", "%")]),
        ("+5%와 -3명", [("5", "%"), ("3", "명")]),  # 부호는 떼고 값만
        ("9~23%", [("9", None), ("23", "%")]),  # 범위는 숫자마다 따로
        ("15/100", [("15", None), ("100", None)]),
        ("두 배, 첫 주", []),  # 한글 수사는 수치가 아님
        ("2주 더", [("2", None)]),
    ],
)
def test_extract_numbers(text, expected) -> None:
    assert numbers(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "2026-10-19 주부터",  # ISO 날짜
        "20대 여성",
        "20~30대",
        "50대 이상",
    ],
)
def test_dates_and_age_groups_are_not_numbers(text) -> None:
    assert extract_numbers(text) == []


def test_text_is_nfc_normalized() -> None:
    # 자모가 나뉜(NFD) '명'도 단위로 읽는다.
    import unicodedata

    assert numbers(unicodedata.normalize("NFD", "30명")) == [("30", "명")]


@pytest.mark.parametrize(
    ("name", "unit"),
    [
        ("가상 구매 전환율(%)", "%"),
        ("연령대 20대 가상 구매 전환율(%)", "%"),
        ("고유 조회자 수", "명"),
        ("성별 여 고유 가상 구매자 수", "명"),
        ("조회 수", "건"),
        ("2026-10-19 주 가상 구매 수", "건"),
    ],
)
def test_metric_unit(name, unit) -> None:
    assert metric_unit(name) == unit


def test_allowed_numbers_come_from_metrics_basis_and_small_sample_rule() -> None:
    agent_input = {
        "지표": {"고유 조회자 수": 100, "가상 구매 전환율(%)": 14.6, "조회 수": None},
        "서버 판정": {"기간 추이": {"level": "변화", "basis": "조회자가 20명 늘었다"}},
        "소표본 기준": "고유 조회자 30명 미만",
    }

    assert allowed_numbers(agent_input) == {
        "명": {Decimal(100), Decimal(20), Decimal(30)},
        "%": {Decimal("14.6")},
    }


def test_sample_insight_numbers_pass_against_sample_metrics() -> None:
    # 고정 예시 집계의 판정 근거(95% 구간, 30명 이상)를 인용한 문장은 통과한다.
    agent_input = to_agent_input(SAMPLE_METRICS)
    reply = {
        "conclusion": "가상 구매 전환율 15%의 95% 구간 안에 기존 상품 평균 20%가 있습니다.",
        "summary": "고유 조회자 100명 중 15명이 가상 구매했습니다.",
        "evidence": [{"metric": "가상 구매 전환율(%)", "value": 15.0}],
        "target": "고유 조회자 30명 이상인 고객군 중 뚜렷한 후보가 없습니다.",
        "improve": "가격을 먼저 점검할 근거가 없습니다.",
        "limit": "연령대 40대는 표본이 적습니다.",
        "risk": "고객군별 반응 차이는 아직 확인되지 않았습니다.",
        "next": ["1. 2026-11-02 주 이후 반응을 다시 봅니다."],
    }

    result = validate_insight(json.dumps(reply, ensure_ascii=False), agent_input)

    assert result.passed, result.reasons
    assert list(result.checks) == [
        "schema",
        "numbers",
        "bannedPhrases",
        "smallSample",
        "judgement",
    ]


def test_null_metric_cannot_be_cited() -> None:
    # 조회자 0명 고객군의 전환율(null)은 인용할 수 없다(ADR 확인 필요 항목).
    agent_input = {"지표": {"성별 남 가상 구매 전환율(%)": None}}
    reply = {
        "conclusion": "결론",
        "summary": "요약",
        "evidence": [{"metric": "성별 남 가상 구매 전환율(%)", "value": 0}],
        "target": "타깃",
        "improve": "개선",
        "limit": "한계",
        "risk": "위험",
        "next": ["다음"],
    }

    result = validate_insight(json.dumps(reply, ensure_ascii=False), agent_input)

    assert result.checks["numbers"] == "fail"


@pytest.mark.parametrize(
    "patch",
    [{"summary": "   "}, {"next": ["확인합니다.", ""]}, {"evidence": []}],
    ids=["blank-text", "blank-next-item", "empty-evidence"],
)
def test_blank_items_fail_schema_without_running_numbers(patch) -> None:
    reply = {
        "conclusion": "결론",
        "summary": "요약",
        "evidence": [{"metric": "고유 조회자 수", "value": 100}],
        "target": "타깃",
        "improve": "개선",
        "limit": "한계",
        "risk": "위험",
        "next": ["다음"],
        **patch,
    }

    result = validate_insight(json.dumps(reply, ensure_ascii=False), {"지표": {}})

    assert result.checks == {"schema": "fail"}
    assert not result.passed


def test_schema_reasons_do_not_contain_reply_text() -> None:
    result = validate_insight(
        '{"summary": "응답원문표식", "evidence": "응답원문표식"}', {}
    )

    assert result.reasons
    assert all("응답원문표식" not in reason for reason in result.reasons)
