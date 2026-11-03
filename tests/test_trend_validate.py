"""ROC-88: 트렌드 해석 문장 검사(ADR 초안 4절 4단계). schema → numbers → bannedPhrases."""

import json
from decimal import Decimal

import pytest

from app.trends.validate import extract_numbers, validate_reply

OK_TERMS = ["트러플", "짜장"]
ALLOWED = {Decimal(v) for v in ("74.1", "25.6", "-15.2", "27590", "1", "100.0")}


def reply(
    summaries: dict[str, str], overview: str = "식품 분야 안에서 비교했습니다."
) -> str:
    return json.dumps(
        {
            "interpretations": [
                {"term": term, "summary": text} for term, text in summaries.items()
            ],
            "overview": overview,
        },
        ensure_ascii=False,
    )


VALID = {
    "트러플": "트러플은 최근 4주 지수가 이전 4주보다 25.6% 올랐습니다.",
    "짜장": "짜장은 최근 4주 지수가 15.2% 내렸습니다.",
}


def test_valid_reply_passes_all_checks() -> None:
    result = validate_reply(reply(VALID), OK_TERMS, ALLOWED)

    assert result.checks == {
        "schema": "pass",
        "numbers": "pass",
        "bannedPhrases": "pass",
    }
    assert result.passed
    assert result.output.overview == "식품 분야 안에서 비교했습니다."


@pytest.mark.parametrize(
    "text",
    ["", "{", '{"interpretations": []}', "[]"],
)
def test_unparsable_reply_fails_schema(text) -> None:
    result = validate_reply(text, OK_TERMS, ALLOWED)

    assert result.checks == {"schema": "fail"}
    assert not result.passed


@pytest.mark.parametrize(
    "summaries",
    [
        {"트러플": VALID["트러플"]},  # 짜장 해석이 없음
        {**VALID, "봉지라면": "봉지라면 문장"},  # ok가 아닌 항목
        {"트러플": VALID["트러플"], "짜장": "   "},  # 빈 문장
    ],
)
def test_summary_per_ok_item_is_required(summaries) -> None:
    # ROC-88: ok 항목마다 해석이 1개다.
    result = validate_reply(reply(summaries), OK_TERMS, ALLOWED)

    assert result.checks == {"schema": "fail"}


def test_duplicate_term_fails_schema() -> None:
    text = json.dumps(
        {
            "interpretations": [
                {"term": "트러플", "summary": "a"},
                {"term": "트러플", "summary": "b"},
                {"term": "짜장", "summary": "c"},
            ],
            "overview": "요약",
        },
        ensure_ascii=False,
    )

    assert validate_reply(text, OK_TERMS, ALLOWED).checks["schema"] == "fail"


@pytest.mark.parametrize(
    "summary",
    [
        "트러플은 기간 평균 지수가 75입니다.",
        "트러플은 지수가 26% 올랐습니다.",
        "트러플은 기간 평균 지수가 74.2입니다.",
    ],
)
def test_number_not_in_facts_fails_numbers(summary) -> None:
    result = validate_reply(reply({**VALID, "트러플": summary}), OK_TERMS, ALLOWED)

    assert result.checks["numbers"] == "fail"
    assert not result.passed


def test_number_in_overview_is_checked() -> None:
    result = validate_reply(
        reply(VALID, overview="두 요소의 차이는 63.6입니다."), OK_TERMS, ALLOWED
    )

    assert result.checks["numbers"] == "fail"


def test_100_passes_only_when_it_is_a_facts_value() -> None:
    summary = "트러플은 2026-10-05 주에 지수 100으로 가장 높았습니다."

    with_peak = validate_reply(reply({**VALID, "트러플": summary}), OK_TERMS, ALLOWED)
    without_peak = validate_reply(
        reply({**VALID, "트러플": summary}), OK_TERMS, ALLOWED - {Decimal("100.0")}
    )

    assert with_peak.checks["numbers"] == "pass"
    assert without_peak.checks["numbers"] == "fail"


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("최근 4주 지수가 이전 4주보다 25.6% 올랐습니다.", ["25.6"]),
        ("30대·40대 비중이 높고 60대 이상은 낮습니다.", []),
        ("10~20대 관심이 적습니다.", []),
        ("월 검색 수는 27,590회입니다.", ["27590"]),
        ("2026-10-05 주와 2026년 10월 5일이 가장 높았습니다.", []),
        ("최근 3개월 동안 −15.2% 변했습니다.", ["15.2"]),
        ("8주 중 6주에 값이 있습니다.", []),
        ("식품 분야 1위입니다.", ["1"]),
    ],
)
def test_extract_numbers_skips_periods_ages_and_dates(text, numbers) -> None:
    assert extract_numbers(text) == [Decimal(n) for n in numbers]


@pytest.mark.parametrize(
    "phrase",
    [
        "판매량이 늘 것입니다.",
        "구매자가 많습니다.",
        "구매력이 높습니다.",
        "수요가 없습니다.",
        "수요가없습니다.",
        "성공을 보장합니다.",
        "반드시 관심을 받습니다.",
        "확실히 오릅니다.",
    ],
)
def test_banned_phrase_fails(phrase) -> None:
    result = validate_reply(
        reply({**VALID, "짜장": f"짜장은 {phrase}"}), OK_TERMS, ALLOWED
    )

    assert result.checks["bannedPhrases"] == "fail"
    assert result.checks["numbers"] == "pass"
    assert not result.passed


def test_reasons_do_not_contain_reply_text() -> None:
    # 실패 사유는 로그·추적에 남으므로 응답 원문을 넣지 않는다.
    result = validate_reply(
        reply({**VALID, "짜장": "짜장은 판매량이 99입니다."}), OK_TERMS, ALLOWED
    )

    assert result.failed_checks == ["numbers", "bannedPhrases"]
    assert all("판매량이 99" not in reason for reason in result.reasons)
