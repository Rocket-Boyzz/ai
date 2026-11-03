"""ROC-88: 트렌드 해석 문장 검사(ADR 초안 4절 4단계).

schema → numbers → direction → comparison → lowInterest → style → bannedPhrases.
"""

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


OVERVIEW = "트러플은 관심이 오르는 중이고 짜장은 내려가는 중입니다. 두 요소를 합친 검색은 아직 적습니다."


def reply(
    summaries: dict[str, str],
    overview: str = OVERVIEW,
    scope: str = "elements",
    category: str = "",
) -> str:
    return json.dumps(
        {
            "interpretations": [
                {
                    "groupScope": scope,
                    "categoryName": category,
                    "term": term,
                    "summary": text,
                }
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
        "comparison": "pass",
        "category": "pass",
        "lowInterest": "pass",
        "style": "pass",
        "bannedPhrases": "pass",
    }
    assert result.passed
    assert result.output.overview == OVERVIEW


@pytest.mark.parametrize(
    "overview",
    [
        "트러플은 관심이 오르는 중입니다.",
        "하나입니다. 둘입니다. 셋입니다. 넷입니다. 다섯입니다.",
    ],
)
def test_overview_must_be_two_to_four_sentences(overview) -> None:
    # ROC-88: 종합 문단(overview)은 2~4문장이다.
    assert check(VALID, overview=overview).checks == {"schema": "fail"}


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


def interpretation(scope: str, category: str, term: str, summary: str) -> dict:
    return {
        "groupScope": scope,
        "categoryName": category,
        "term": term,
        "summary": summary,
    }


def test_same_term_in_groups_is_keyed_by_scope_category_and_term() -> None:
    # ROC-88: 해석은 (groupScope, categoryName, term)으로 항목에 붙인다.
    # product 그룹이 분야별로 나뉘면 같은 scope 안에서도 분야로 구분해야 한다.
    rules = [
        ItemRule("elements", "라면", "up", decimals("10"), category_name="식품"),
        ItemRule("product", "라면", "down", decimals("20"), category_name="라면"),
        ItemRule("product", "라면", "flat", decimals("30"), category_name="면류"),
    ]
    text = json.dumps(
        {
            "interpretations": [
                interpretation("product", "라면", "라면", "지수 20, 내렸습니다."),
                interpretation("elements", "식품", "라면", "지수 10, 올랐습니다."),
                interpretation("product", "면류", "라면", "지수 30, 비슷합니다."),
            ],
            "overview": "분야별로 봤습니다. 그룹끼리 비교하지 않았습니다.",
        },
        ensure_ascii=False,
    )

    result = validate_reply(text, rules, {Decimal(10), Decimal(20), Decimal(30)})

    assert result.passed
    assert result.summaries == {
        ("product", "라면", "라면"): "지수 20, 내렸습니다.",
        ("elements", "식품", "라면"): "지수 10, 올랐습니다.",
        ("product", "면류", "라면"): "지수 30, 비슷합니다.",
    }


def test_direction_is_checked_with_item_of_same_category() -> None:
    # 분야만 다른 같은 term의 해석을 서로 바꿔 쓰면 방향 검사에 걸린다.
    rules = [
        ItemRule("product", "라면", "down", decimals("20"), category_name="라면"),
        ItemRule("product", "라면", "up", decimals("30"), category_name="면류"),
    ]
    text = json.dumps(
        {
            "interpretations": [
                interpretation("product", "라면", "라면", "지수 30, 올랐습니다."),
                interpretation("product", "면류", "라면", "지수 20, 내렸습니다."),
            ],
            "overview": "분야별로 봤습니다. 그룹끼리 비교하지 않았습니다.",
        },
        ensure_ascii=False,
    )

    result = validate_reply(text, rules, set())

    assert result.checks["direction"] == "fail"
    assert result.checks["numbers"] == "fail"


def test_missing_category_name_fails_schema() -> None:
    text = json.dumps(
        {
            "interpretations": [
                {"groupScope": "elements", "term": t, "summary": s}
                for t, s in VALID.items()
            ],
            "overview": OVERVIEW,
        },
        ensure_ascii=False,
    )

    assert validate_reply(text, RULES, OVERVIEW_ALLOWED).checks == {"schema": "fail"}


def test_duplicate_term_fails_schema() -> None:
    text = json.dumps(
        {
            "interpretations": [
                interpretation("elements", "", "트러플", "a"),
                interpretation("elements", "", "트러플", "b"),
                interpretation("elements", "", "짜장", "c"),
            ],
            "overview": "요약입니다. 둘째 문장입니다.",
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


def test_overview_is_checked_against_its_allowed_numbers() -> None:
    passed = check(VALID, overview="트러플 74.1, 짜장 10.5입니다. 트러플이 큽니다.")
    failed = check(VALID, overview="두 요소의 차이는 63.6입니다. 차이가 큽니다.")

    assert passed.checks["numbers"] == "pass"
    assert failed.checks["numbers"] == "fail"


def test_under_ten_search_count_is_not_a_number() -> None:
    # ROC-88: 검색광고의 "< 10" 표기를 인용해도 수치 검사가 실패하지 않는다.
    overview = (
        "조합 트러플짜장의 월 검색 수는 PC < 10, 모바일 175입니다. 아직 적습니다."
    )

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
        ("트러플", "트러플은 rankInGroup 1이고 25.6% 올랐습니다.", OVERVIEW),
        ("짜장", "짜장은 direction이 down이고 15.2% 내렸습니다.", OVERVIEW),
        ("트러플", VALID["트러플"], "식품 그룹에서 lastAvg가 가장 큽니다. 끝입니다."),
    ],
)
def test_field_names_or_english_words_fail_style(term, summary, overview) -> None:
    # ROC-88: 실제 LLM이 필드 이름(rankInGroup, direction, lastAvg)을 문장에 그대로 썼다.
    result = check({**VALID, term: summary}, overview=overview)

    assert result.checks["style"] == "fail"
    assert not result.passed


def test_short_latin_abbreviation_passes_style() -> None:
    # PC처럼 두 글자 약어는 허용한다.
    overview = "트러플 월 검색 수는 PC보다 모바일이 많습니다. 끝입니다."

    assert check(VALID, overview=overview).checks["style"] == "pass"


@pytest.mark.parametrize(
    "phrase",
    [
        "판매량이 늘 것입니다.",
        "판매가 기대됩니다.",
        "잘 팔리는 재료입니다.",
        "잘 팔릴 것입니다.",
        "잘 팔린다고 봅니다.",
        "팔려요.",
        "많이 팔렸습니다.",
        "매출이 오를 것입니다.",
        "시장 규모가 큽니다.",
        "시장규모가 큽니다.",
        "수요가 있습니다.",
        "수요가없습니다.",
        "구매자가 많습니다.",
        "구매력이 높습니다.",
        "출시하면 관심을 받습니다.",
        "성공을 보장합니다.",
        "관심이 보장됩니다.",
        "반드시 관심을 받습니다.",
        "확실히 관심을 받습니다.",
        "무조건 관심을 받습니다.",
    ],
)
def test_banned_phrase_fails(phrase) -> None:
    # ROC-88: 금지 표현은 항목 해석과 종합 문단 모두 검사한다. 공백을 지우고 어간으로 찾는다.
    in_summary = check({**VALID, "짜장": f"짜장은 15.2% 내렸고 {phrase}"})
    in_overview = check(VALID, overview=f"트러플은 오르는 중입니다. {phrase}")

    for result in (in_summary, in_overview):
        assert result.checks["bannedPhrases"] == "fail"
        assert result.checks["numbers"] == "pass"
        assert not result.passed


def test_reasons_do_not_contain_reply_text() -> None:
    # 실패 사유는 로그·추적에 남으므로 응답 원문을 넣지 않는다.
    result = check({**VALID, "짜장": "짜장은 판매량이 99로 내렸습니다."})

    assert result.failed_checks == ["numbers", "bannedPhrases"]
    assert all("판매량이 99" not in reason for reason in result.reasons)


def test_numbers_are_checked_to_two_decimals() -> None:
    # ROC-88: 서버 계산값은 소수 둘째 자리다. 첫째 자리로 줄여 인용하면 다른 값이다.
    rules = [ItemRule("elements", "트러플", "up", decimals("25.62", "74.14", "100.0"))]

    def numbers(summary: str) -> str:
        return validate_reply(reply({"트러플": summary}), rules, set()).checks[
            "numbers"
        ]

    assert numbers("트러플은 25.62% 올랐고 평균 지수는 74.14입니다.") == "pass"
    assert numbers("트러플은 지수 100으로 가장 높았고 25.62% 올랐습니다.") == "pass"
    assert numbers("트러플은 25.6% 올랐습니다.") == "fail"
    assert numbers("트러플은 25.620% 올랐습니다.") == "pass"


@pytest.mark.parametrize(
    "summary",
    [
        "봉지라면은 봉지라면 분야에서 관심이 가장 큽니다.",
        "봉지라면은 분야 1위입니다.",
        "봉지라면은 그룹 안 순위가 높습니다.",
        "봉지라면은 관심이 제일 큽니다.",
    ],
)
def test_single_item_group_must_not_compare(summary) -> None:
    # ROC-88: 그룹에 ok 항목이 하나뿐이면(순위 없음) 다른 요소와 비교하는 문장을 쓰지 않는다.
    rules = [ItemRule("product", "봉지라면", "up", decimals("21.73"), comparable=False)]

    result = validate_reply(reply({"봉지라면": summary}, scope="product"), rules, set())

    assert result.checks["comparison"] == "fail"
    assert not result.passed


def test_single_item_group_may_describe_its_own_peak_and_age() -> None:
    rules = [ItemRule("product", "봉지라면", "up", decimals("21.73"), comparable=False)]
    summary = "봉지라면은 최근 4주 지수가 21.73% 올랐고, 50대 비중이 가장 큽니다."

    result = validate_reply(reply({"봉지라면": summary}, scope="product"), rules, set())

    assert result.checks["comparison"] == "pass"


def test_comparison_allowed_when_group_has_rank() -> None:
    summary = "트러플은 식품 분야에서 관심이 가장 크고 25.6% 올랐습니다."

    assert check({**VALID, "트러플": summary}).checks["comparison"] == "pass"


@pytest.mark.parametrize(
    ("summary", "expected"),
    [
        ("냉동은 최근 4주 지수가 46.98% 올랐습니다.", "fail"),
        (
            "냉동은 최근 4주 지수가 46.98% 올랐지만, 관심이 적어 변화 폭이 크게 보일 수 있습니다.",
            "pass",
        ),
        ("냉동은 관심이 적어 변화폭이 크게 보일 수 있습니다.", "pass"),
    ],
)
def test_low_interest_summary_must_warn_about_change_size(summary, expected) -> None:
    # ROC-88: lowInterest 항목의 해석에는 관심이 적어 변화 폭이 크게 보일 수 있다는 점을 덧붙인다.
    rules = [ItemRule("elements", "냉동", "up", decimals("46.98"), low_interest=True)]

    result = validate_reply(reply({"냉동": summary}), rules, set())

    assert result.checks["lowInterest"] == expected


@pytest.mark.parametrize(
    ("summary", "overview", "expected"),
    [
        ("봉지라면은 라면 분야에서 21.73% 올랐습니다.", OVERVIEW, "pass"),
        ("봉지라면은 봉지라면 분야에서 21.73% 올랐습니다.", OVERVIEW, "fail"),
        ("봉지라면은 봉지라면분야에서 21.73% 올랐습니다.", OVERVIEW, "fail"),
        (
            "봉지라면은 라면 분야에서 21.73% 올랐습니다.",
            "봉지라면 분야 관심이 오릅니다. 끝입니다.",
            "fail",
        ),
    ],
)
def test_requested_category_must_not_be_used_as_queried_field(
    summary, overview, expected
) -> None:
    # ROC-88: 상위 카테고리(라면)로 조회한 그룹의 수치를 원래 세부 카테고리(봉지라면) 분야로 말하지 않는다.
    rules = [
        ItemRule(
            "product",
            "봉지라면",
            "up",
            decimals("21.73"),
            comparable=False,
            requested_category="봉지라면",
        )
    ]

    result = validate_reply(
        reply({"봉지라면": summary}, overview=overview, scope="product"), rules, set()
    )

    assert result.checks["category"] == expected


@pytest.mark.parametrize(
    ("term", "summary"),
    [
        ("짜장", "짜장은 관심이 오르는 중입니다."),
        ("짜장", "짜장은 최근 4주 지수가 15.2% 증가했습니다."),
        ("짜장", "짜장은 클릭이 늘었습니다."),
        ("짜장", "짜장은 관심이 높아졌습니다."),
        ("트러플", "트러플은 관심이 내리는 중입니다."),
        ("트러플", "트러플은 25.6% 감소했습니다."),
        ("트러플", "트러플은 클릭이 줄었습니다."),
        ("트러플", "트러플은 관심이 낮아지고 있습니다."),
    ],
)
def test_trend_word_variants_must_match_direction(term, summary) -> None:
    # ROC-88 리뷰: 오르·증가·늘·높아지 / 내리·감소·줄·낮아지 같은 다른 형태로 방향 검사를 피하지 못한다.
    result = check({**VALID, term: summary})

    assert result.checks["direction"] == "fail"


@pytest.mark.parametrize(
    ("term", "summary"),
    [
        # 항목 안 비중·최고 주, "줄여", "늘 같은" 같은 다른 뜻은 방향 표현이 아니다
        ("짜장", "짜장은 15.2% 내렸고 50대 비중이 높습니다."),
        ("짜장", "짜장은 2026-09-21 주에 지수가 가장 높았고 15.2% 내렸습니다."),
        ("짜장", "짜장은 15.2% 내렸습니다. 값 나열을 줄여 핵심만 봅니다."),
        ("트러플", "트러플은 늘 같은 30대 비중이 크고 25.6% 올랐습니다."),
        (
            "트러플",
            "트러플은 25.6% 올랐고 관심이 적어 변화 폭이 크게 보일 수 있습니다.",
        ),
    ],
)
def test_other_meanings_are_not_direction_words(term, summary) -> None:
    assert check({**VALID, term: summary}).checks["direction"] == "pass"


DIRECTIONS = {"트러플": "up", "짜장": "down", "피자": "flat"}


def overview_direction(overview: str) -> str:
    return validate_reply(
        reply(VALID, overview=overview), RULES, OVERVIEW_ALLOWED, DIRECTIONS
    ).checks["direction"]


@pytest.mark.parametrize(
    "overview",
    [
        "짜장은 관심이 크게 올랐습니다. 트러플은 내렸습니다.",
        "트러플은 관심이 줄고 있습니다. 짜장은 내려가는 중입니다.",
        "피자는 관심이 오르는 중입니다. 트러플도 오릅니다.",
    ],
)
def test_overview_direction_must_match_evidence(overview) -> None:
    # ROC-88 리뷰: 종합 문단도 요소 이름 + 반대 방향 낱말이 같은 문장(구절)에 있으면 실패다.
    assert overview_direction(overview) == "fail"


@pytest.mark.parametrize(
    "overview",
    [
        "트러플과 봉지라면은 관심이 오르고 있고 짜장은 관심이 내리고 있습니다. 끝입니다.",
        "관심이 오른 요소는 트러플이고, 내린 요소는 짜장입니다. 피자는 비슷합니다.",
        "트러플은 오르는 중이고 짜장은 내려가는 중입니다. 두 요소를 합친 검색은 적습니다.",
    ],
)
def test_overview_direction_passes_when_each_term_has_its_own_word(overview) -> None:
    assert overview_direction(overview) == "pass"


@pytest.mark.parametrize(
    "overview",
    [
        "트러플짜장은 유망합니다. 출시를 추천합니다.",
        "두 요소의 종합 점수는 높습니다. 끝입니다.",
        "트러플이 요소 순위 1위입니다. 끝입니다.",
        "세 요소의 평균 관심이 큽니다. 끝입니다.",
    ],
)
def test_overview_only_banned_phrases_fail(overview) -> None:
    # ROC-88 사용자 결정: 종합 문단은 유망·추천·점수·순위·평균을 쓰지 않는다(판단·합산 금지).
    result = check(VALID, overview=overview)

    assert result.checks["bannedPhrases"] == "fail"
    assert any("overview" in reason for reason in result.reasons)


def test_overview_only_banned_phrases_do_not_apply_to_summaries() -> None:
    # 항목 해석의 "최근 4주 평균 지수"는 서버 계산값 설명이라 허용한다.
    summary = "트러플은 최근 4주 평균 지수가 이전 4주보다 25.6% 올랐습니다."

    assert check({**VALID, "트러플": summary}).checks["bannedPhrases"] == "pass"
