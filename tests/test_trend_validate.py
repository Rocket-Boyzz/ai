"""ROC-88: 트렌드 해석 문장 검사(ADR 초안 4절 4단계). schema → numbers → direction → style → bannedPhrases."""

import json
from decimal import Decimal

import pytest

from app.trends.validate import ItemRule, extract_numbers, validate_reply


def decimals(*values: str) -> frozenset[Decimal]:
    return frozenset(Decimal(v) for v in values)


RULES = [
    ItemRule(
        "elements", "트러플", "up", decimals("74.1", "25.6", "1", "100.0", "27590")
    ),
    ItemRule("elements", "짜장", "down", decimals("10.5", "-15.2", "2", "5950")),
]
# 전체 요약은 요청 전체 값으로 대조한다(조합 검색 수 175 포함).
OVERVIEW_ALLOWED = set().union(*(r.allowed for r in RULES)) | {Decimal(175)}


def reply(
    summaries: dict[str, str],
    overview: str = "식품 분야 안에서 비교했습니다.",
    scope: str = "elements",
) -> str:
    return json.dumps(
        {
            "interpretations": [
                {"groupScope": scope, "term": term, "summary": text}
                for term, text in summaries.items()
            ],
            "overview": overview,
        },
        ensure_ascii=False,
    )


def check(summaries: dict[str, str], **kwargs):
    return validate_reply(reply(summaries, **kwargs), RULES, OVERVIEW_ALLOWED)


VALID = {
    "트러플": "트러플은 최근 4주 지수가 이전 4주보다 25.6% 올랐습니다.",
    "짜장": "짜장은 최근 4주 지수가 15.2% 내렸습니다.",
}


def test_valid_reply_passes_all_checks() -> None:
    result = check(VALID)

    assert result.checks == {
        "schema": "pass",
        "numbers": "pass",
        "direction": "pass",
        "style": "pass",
        "bannedPhrases": "pass",
    }
    assert result.passed
    assert result.output.overview == "식품 분야 안에서 비교했습니다."


@pytest.mark.parametrize(
    "text",
    ["", "{", '{"interpretations": []}', "[]"],
)
def test_unparsable_reply_fails_schema(text) -> None:
    result = validate_reply(text, RULES, OVERVIEW_ALLOWED)

    assert result.checks == {"schema": "fail"}
    assert not result.passed


@pytest.mark.parametrize(
    "summaries",
    [
        {"트러플": VALID["트러플"]},  # 짜장 해석이 없음
        {**VALID, "봉지라면": "봉지라면 문장"},  # ok가 아닌 항목
        {"트러플": VALID["트러플"], "짜장": "   "},  # 빈 문장
        # 3문장 이상
        {**VALID, "짜장": "짜장은 내렸습니다. 관심이 작습니다. 50대가 많습니다."},
    ],
)
def test_summary_per_ok_item_is_required(summaries) -> None:
    # ROC-88: ok 항목마다 1~2문장 해석이 1개다.
    assert check(summaries).checks == {"schema": "fail"}


def test_two_sentences_with_decimals_pass_schema() -> None:
    summary = "트러플은 25.6% 올랐습니다. 식품 분야 1위입니다."

    assert check({**VALID, "트러플": summary}).checks["schema"] == "pass"


def test_group_scope_must_match() -> None:
    assert check(VALID, scope="product").checks["schema"] == "fail"


def test_same_term_in_two_groups_is_keyed_by_group_scope() -> None:
    # ROC-88: 같은 term이 두 그룹에 있으면 (groupScope, term)으로 구분한다.
    rules = [
        ItemRule("elements", "라면", "up", decimals("10")),
        ItemRule("product", "라면", "down", decimals("20")),
    ]
    text = json.dumps(
        {
            "interpretations": [
                {
                    "groupScope": "product",
                    "term": "라면",
                    "summary": "지수 20, 내렸습니다.",
                },
                {
                    "groupScope": "elements",
                    "term": "라면",
                    "summary": "지수 10, 올랐습니다.",
                },
            ],
            "overview": "분야별로 봤습니다.",
        },
        ensure_ascii=False,
    )

    result = validate_reply(text, rules, {Decimal(10), Decimal(20)})

    assert result.passed
    assert result.summaries == {
        ("product", "라면"): "지수 20, 내렸습니다.",
        ("elements", "라면"): "지수 10, 올랐습니다.",
    }


def test_duplicate_term_fails_schema() -> None:
    text = json.dumps(
        {
            "interpretations": [
                {"groupScope": "elements", "term": "트러플", "summary": "a"},
                {"groupScope": "elements", "term": "트러플", "summary": "b"},
                {"groupScope": "elements", "term": "짜장", "summary": "c"},
            ],
            "overview": "요약",
        },
        ensure_ascii=False,
    )

    assert validate_reply(text, RULES, OVERVIEW_ALLOWED).checks["schema"] == "fail"


@pytest.mark.parametrize(
    "summary",
    [
        "트러플은 기간 평균 지수가 75입니다.",
        "트러플은 지수가 26% 올랐습니다.",
        "트러플은 기간 평균 지수가 74.2입니다.",
        # 다른 항목(짜장)의 값은 트러플 해석에 쓸 수 없다
        "트러플은 짜장의 평균 10.5보다 높고 25.6% 올랐습니다.",
        # 배수는 서버가 계산하지 않은 값이다
        "트러플은 짜장보다 7배 높고 25.6% 올랐습니다.",
        "트러플 관심은 1.5 배 커졌고 25.6% 올랐습니다.",
        # 소수 주는 기간 표기가 아니다
        "트러플은 4.5주 동안 25.6% 올랐습니다.",
    ],
)
def test_number_not_in_item_facts_fails_numbers(summary) -> None:
    result = check({**VALID, "트러플": summary})

    assert result.checks["numbers"] == "fail"
    assert not result.passed


def test_overview_is_checked_against_whole_request() -> None:
    passed = check(VALID, overview="트러플 74.1, 짜장 10.5로 트러플이 큽니다.")
    failed = check(VALID, overview="두 요소의 차이는 63.6입니다.")

    assert passed.checks["numbers"] == "pass"
    assert failed.checks["numbers"] == "fail"


def test_under_ten_search_count_is_not_a_number() -> None:
    # ROC-88: 검색광고의 "< 10" 표기를 인용해도 수치 검사가 실패하지 않는다.
    overview = "조합 트러플짜장의 월 검색 수는 PC < 10, 모바일 175입니다."

    assert check(VALID, overview=overview).checks["numbers"] == "pass"


def test_100_passes_only_when_it_is_a_facts_value() -> None:
    summary = "트러플은 2026-10-05 주에 지수 100으로 가장 높았고 25.6% 올랐습니다."
    without_peak = [
        ItemRule("elements", "트러플", "up", RULES[0].allowed - {Decimal("100.0")}),
        RULES[1],
    ]

    with_peak = check({**VALID, "트러플": summary})
    no_peak = validate_reply(
        reply({**VALID, "트러플": summary}), without_peak, OVERVIEW_ALLOWED
    )

    assert with_peak.checks["numbers"] == "pass"
    assert no_peak.checks["numbers"] == "fail"


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("최근 4주 지수가 이전 4주보다 25.6% 올랐습니다.", ["25.6"]),
        ("30대·40대 비중이 높고 60대 이상은 낮습니다.", []),
        ("30·40대 비중이 높습니다.", []),
        ("10~20대 관심이 적습니다.", []),
        ("월 검색 수는 27,590회입니다.", ["27590"]),
        ("2026-10-05 주와 2026년 10월 5일이 가장 높았습니다.", []),
        ("최근 3개월 동안 −15.2% 변했습니다.", ["15.2"]),
        ("8주 중 6주에 값이 있습니다.", []),
        ("식품 분야 1위입니다.", ["1"]),
        # 연령 구간이 아닌 "대"와 소수 "주"는 수치로 본다
        ("35대 비중입니다.", ["35"]),
        ("4.5주 동안입니다.", ["4.5"]),
        ("PC < 10, 모바일 175입니다.", ["175"]),
    ],
)
def test_extract_numbers_skips_periods_ages_and_dates(text, numbers) -> None:
    assert extract_numbers(text) == [Decimal(n) for n in numbers]


@pytest.mark.parametrize(
    ("term", "summary"),
    [
        ("짜장", "짜장은 최근 4주 지수가 15.2% 올랐습니다."),
        ("짜장", "짜장은 상승세입니다."),
        ("트러플", "트러플은 최근 4주 지수가 25.6% 내렸습니다."),
        ("트러플", "트러플은 하락했습니다."),
    ],
)
def test_trend_word_must_match_direction(term, summary) -> None:
    # ROC-88: 하락(down)인데 "올랐"이라고 쓰면 실패다.
    result = check({**VALID, term: summary})

    assert result.checks["direction"] == "fail"
    assert not result.passed


def test_flat_item_must_not_be_described_as_rising() -> None:
    rules = [ItemRule("elements", "피자", "flat", decimals("0.8"))]
    text = reply({"피자": "피자는 0.8% 올랐습니다."})

    assert validate_reply(text, rules, set()).checks["direction"] == "fail"


@pytest.mark.parametrize(
    ("term", "summary", "overview"),
    [
        ("트러플", "트러플은 rankInGroup 1이고 25.6% 올랐습니다.", "요약입니다."),
        ("짜장", "짜장은 direction이 down이고 15.2% 내렸습니다.", "요약입니다."),
        ("트러플", VALID["트러플"], "식품 그룹에서 lastAvg가 가장 큽니다."),
    ],
)
def test_field_names_or_english_words_fail_style(term, summary, overview) -> None:
    # ROC-88: 실제 LLM이 필드 이름(rankInGroup, direction, lastAvg)을 문장에 그대로 썼다.
    result = check({**VALID, term: summary}, overview=overview)

    assert result.checks["style"] == "fail"
    assert not result.passed


def test_short_latin_abbreviation_passes_style() -> None:
    # PC처럼 두 글자 약어는 허용한다.
    overview = "트러플 월 검색 수는 PC보다 모바일이 많습니다."

    assert check(VALID, overview=overview).checks["style"] == "pass"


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
        "확실히 관심을 받습니다.",
    ],
)
def test_banned_phrase_fails(phrase) -> None:
    result = check({**VALID, "짜장": f"짜장은 15.2% 내렸고 {phrase}"})

    assert result.checks["bannedPhrases"] == "fail"
    assert result.checks["numbers"] == "pass"
    assert not result.passed


def test_reasons_do_not_contain_reply_text() -> None:
    # 실패 사유는 로그·추적에 남으므로 응답 원문을 넣지 않는다.
    result = check({**VALID, "짜장": "짜장은 판매량이 99로 내렸습니다."})

    assert result.failed_checks == ["numbers", "bannedPhrases"]
    assert all("판매량이 99" not in reason for reason in result.reasons)
