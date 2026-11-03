"""ROC-88: 트렌드 해석 문장 검사(ADR 초안 2026-11-03 4절 "검증").

schema → numbers → direction → comparison → category → style → overviewJudgement → nextChecks → bannedPhrases.
고정 틀(headline·signals·cautions·nextChecks·notes)의 모든 LLM 문장에 같은 검사를 한다.
overviewJudgement는 note를 뺀 칸에만 적용한다.
"""

import json
from decimal import Decimal

import pytest

from app.trends.validate import ItemRule, ReplyRules, extract_numbers, validate_reply


def decimals(*values: str) -> frozenset[Decimal]:
    return frozenset(Decimal(v) for v in values)


ITEMS = (
    ItemRule("e1", "트러플", "up", decimals("74.1", "25.6", "1", "100.0", "27590")),
    ItemRule("e2", "짜장", "down", decimals("10.5", "-15.2", "2", "5950")),
)
DIRECTIONS = {"트러플": "up", "짜장": "down", "피자": "flat"}
RULES = ReplyRules(
    ITEMS,
    cautions=("DOWN",),
    # 종합 칸은 종합 근거의 값으로만 대조한다(조합 검색 수 175).
    overview_allowed=frozenset({Decimal(175), Decimal(20)}),
    overview_directions=DIRECTIONS,
)

HEADLINE = "트러플은 관심이 오르고, 짜장은 내려가는 흐름입니다."
SIGNALS = ["트러플짜장 조합의 월 검색 수는 175회 이상입니다."]
CAUTIONS = [{"code": "DOWN", "text": "짜장은 최근 4주 관심이 내려가고 있습니다."}]
NEXT_CHECKS = ["가상 쇼핑몰에서 연령대별 조회·가상 구매 반응을 확인합니다."]
NOTES = [
    {
        "id": "e1",
        "text": "식품 분야에서 짜장보다 관심이 크고, 30·40대 클릭 비중이 높습니다.",
    },
    {
        "id": "e2",
        "text": "식품 분야에서 트러플보다 관심이 작고, 50대 클릭 비중이 높습니다.",
    },
]


def body(**change) -> dict:
    base = {
        "headline": HEADLINE,
        "signals": SIGNALS,
        "cautions": CAUTIONS,
        "nextChecks": NEXT_CHECKS,
        "notes": NOTES,
    }
    return {**base, **change}


def check(rules: ReplyRules = RULES, **change):
    return validate_reply(json.dumps(body(**change), ensure_ascii=False), rules)


def note(item_id: str, text: str) -> list[dict]:
    return [{**n, "text": text} if n["id"] == item_id else n for n in NOTES]


def test_valid_reply_passes_all_checks() -> None:
    result = check()

    assert result.checks == {
        "schema": "pass",
        "numbers": "pass",
        "direction": "pass",
        "comparison": "pass",
        "category": "pass",
        "cautionTarget": "pass",
        "style": "pass",
        "overviewJudgement": "pass",
        "nextChecks": "pass",
        "bannedPhrases": "pass",
    }
    assert result.passed
    assert result.output.headline == HEADLINE
    assert result.notes == {"e1": NOTES[0]["text"], "e2": NOTES[1]["text"]}


@pytest.mark.parametrize("text", ["", "{", "[]", '{"headline": "하나입니다."}'])
def test_unparsable_reply_fails_schema(text) -> None:
    result = validate_reply(text, RULES)

    assert result.checks == {"schema": "fail"}
    assert not result.passed


def test_missing_or_extra_key_fails_schema() -> None:
    missing = body()
    del missing["notes"]

    assert validate_reply(json.dumps(missing), RULES).checks == {"schema": "fail"}
    assert check(summary="추가 칸").checks == {"schema": "fail"}


@pytest.mark.parametrize(
    "change",
    [
        {"signals": []},
        {"signals": ["하나입니다.", "둘입니다.", "셋입니다.", "넷입니다."]},
        {"nextChecks": []},
        {"nextChecks": NEXT_CHECKS * 3},
        # 칸마다 1문장이다
        {"headline": "첫째입니다. 둘째입니다."},
        {"signals": ["첫째입니다. 둘째입니다."]},
        {"nextChecks": ["가상 쇼핑몰에서 확인합니다. 한 번 더 확인합니다."]},
        {"notes": note("e1", "첫째입니다. 둘째입니다.")},
        # 빈 문장
        {"headline": "   "},
        {"notes": note("e1", "")},
    ],
)
def test_cell_counts_and_one_sentence_per_cell(change) -> None:
    assert check(**change).checks == {"schema": "fail"}


def test_decimal_point_is_not_a_sentence_end() -> None:
    result = check(notes=note("e1", "지수가 25.6% 올랐습니다."))

    assert result.checks["schema"] == "pass"


@pytest.mark.parametrize(
    "cautions",
    [
        [],  # 서버 코드 DOWN이 빠짐
        [{"code": "DOWN", "text": "하나입니다."}] * 2,  # 같은 코드 두 번
        [{"code": "LOW_INTEREST", "text": "이번에 고르지 않은 코드입니다."}],
        [{"code": "DOWN", "text": "하나입니다."}, {"code": "WHATEVER", "text": "둘"}],
        [{"code": "DOWN", "text": "하나입니다."}]
        + [{"code": "EXTRA", "text": "가"}] * 2,
        [{"code": "DOWN", "text": ""}],
        [{"code": "DOWN", "text": "첫째입니다. 둘째입니다."}],
    ],
)
def test_cautions_need_each_server_code_once_and_at_most_one_extra(cautions) -> None:
    assert check(cautions=cautions).checks == {"schema": "fail"}


def test_extra_is_optional_with_server_code_and_required_without() -> None:
    extra = {
        "code": "EXTRA",
        "text": "트러플은 30·40대, 짜장은 50대 비중이 커서 연령이 다릅니다.",
    }

    assert check(cautions=[*CAUTIONS, extra]).checks["schema"] == "pass"

    no_code = ReplyRules(ITEMS, cautions=(), overview_directions=DIRECTIONS)
    assert check(no_code, cautions=[]).checks == {"schema": "fail"}
    assert check(no_code, cautions=[extra]).checks["schema"] == "pass"


@pytest.mark.parametrize(
    "notes",
    [
        NOTES[:1],  # e2 note가 없음
        [*NOTES, {"id": "p1", "text": "ok 항목이 아닌 id입니다."}],
        [*NOTES, NOTES[0]],  # 같은 id 두 번
    ],
)
def test_note_per_ok_item_is_required(notes) -> None:
    assert check(notes=notes).checks == {"schema": "fail"}


@pytest.mark.parametrize(
    "text",
    [
        "트러플은 기간 평균 지수가 75입니다.",
        "트러플은 지수가 26% 올랐습니다.",
        "트러플은 기간 평균 지수가 74.2입니다.",
        # 다른 항목(짜장)의 값은 트러플 note에 쓸 수 없다
        "트러플은 짜장의 평균 10.5보다 높고 25.6% 올랐습니다.",
        # 배수는 서버가 계산하지 않은 값이다
        "트러플은 짜장보다 7배 높습니다.",
        "트러플 관심은 1.5 배 큽니다.",
        # 소수 주는 기간 표기가 아니다
        "트러플은 4.5주 동안 관심이 컸습니다.",
    ],
)
def test_note_number_not_in_item_facts_fails_numbers(text) -> None:
    result = check(notes=note("e1", text))

    assert result.checks["numbers"] == "fail"
    assert not result.passed


def test_note_may_cite_its_own_facts() -> None:
    text = "2026-10-05 주에 지수 100으로 가장 높았고 25.6% 올랐습니다."

    assert check(notes=note("e1", text)).checks["numbers"] == "pass"


def test_100_passes_only_when_it_is_a_facts_value() -> None:
    text = "지수 100으로 가장 높았습니다."
    without_peak = ReplyRules(
        (
            ItemRule("e1", "트러플", "up", ITEMS[0].allowed - {Decimal("100.0")}),
            ITEMS[1],
        ),
        cautions=("DOWN",),
        overview_directions=DIRECTIONS,
    )

    assert check(notes=note("e1", text)).checks["numbers"] == "pass"
    assert check(without_peak, notes=note("e1", text)).checks["numbers"] == "fail"


@pytest.mark.parametrize(
    "change",
    [
        {"headline": "트러플 지수는 74.1이고 짜장은 오르지 않았습니다."},
        {"signals": ["트러플은 25.6% 올랐습니다."]},  # 항목 변화율은 종합 근거에 없다
        {"cautions": [{"code": "DOWN", "text": "짜장은 15.2% 내려가고 있습니다."}]},
        {"nextChecks": ["가상 쇼핑몰에서 63.6 차이를 확인합니다."]},
    ],
)
def test_overview_cells_are_checked_against_overview_numbers(change) -> None:
    assert check(**change).checks["numbers"] == "fail"


def test_under_ten_search_count_is_not_a_number() -> None:
    # 검색광고의 "< 10" 표기를 인용해도 수치 검사가 실패하지 않는다.
    signals = ["조합 트러플짜장의 월 검색 수는 PC < 10, 모바일 175입니다."]

    assert check(signals=signals).checks["numbers"] == "pass"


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
    ("item_id", "text"),
    [
        ("e2", "식품 분야에서 지수가 15.2% 올랐습니다."),
        ("e2", "관심이 상승세입니다."),
        ("e1", "식품 분야에서 지수가 25.6% 내렸습니다."),
        ("e1", "관심이 하락했습니다."),
        ("e2", "관심이 오르는 중입니다."),
        ("e2", "지수가 15.2% 증가했습니다."),
        ("e2", "클릭이 늘었습니다."),
        ("e2", "관심이 높아졌습니다."),
        ("e1", "관심이 내리는 중입니다."),
        ("e1", "클릭이 25.6% 감소했습니다."),
        ("e1", "클릭이 줄었습니다."),
        ("e1", "관심이 낮아지고 있습니다."),
    ],
)
def test_note_trend_word_must_match_direction(item_id, text) -> None:
    # 하락(down)인 항목의 note에 "올랐"처럼 반대 방향 표현이 있으면 실패다.
    result = check(notes=note(item_id, text))

    assert result.checks["direction"] == "fail"
    assert not result.passed


@pytest.mark.parametrize(
    ("item_id", "text"),
    [
        # 항목 안 비중·최고 주, "줄여", "늘 같은" 같은 다른 뜻은 방향 표현이 아니다
        ("e2", "50대 비중이 높습니다."),
        ("e2", "2026-09-21 주에 지수가 가장 높았습니다."),
        ("e2", "값 나열을 줄여 핵심만 봅니다."),
        ("e1", "늘 같은 30대 비중이 큽니다."),
    ],
)
def test_other_meanings_are_not_direction_words(item_id, text) -> None:
    assert check(notes=note(item_id, text)).checks["direction"] == "pass"


def test_flat_item_note_must_not_be_described_as_rising() -> None:
    rules = ReplyRules(
        (ItemRule("e1", "피자", "flat", decimals("0.8")),), cautions=("DOWN",)
    )

    result = check(rules, notes=[{"id": "e1", "text": "피자는 0.8% 올랐습니다."}])

    assert result.checks["direction"] == "fail"


@pytest.mark.parametrize(
    "change",
    [
        {"headline": "짜장은 관심이 크게 올랐고 트러플은 내렸습니다."},
        {"headline": "트러플은 관심이 줄고 있고 짜장은 내려가는 중입니다."},
        {"headline": "피자는 관심이 오르는 중이고 트러플도 오릅니다."},
        {"signals": ["짜장은 관심이 올랐습니다."]},
        {"cautions": [{"code": "DOWN", "text": "짜장은 최근 4주 관심이 올랐습니다."}]},
    ],
)
def test_overview_cells_direction_must_match_evidence(change) -> None:
    # 요소 이름 + 반대 방향 낱말이 같은 구절에 있으면 실패다.
    assert check(**change).checks["direction"] == "fail"


@pytest.mark.parametrize(
    "headline",
    [
        "트러플과 봉지라면은 관심이 오르고 있고 짜장은 관심이 내리고 있습니다.",
        "관심이 오른 요소는 트러플이고, 내린 요소는 짜장입니다.",
        "트러플은 오르는 중이고 짜장은 내려가는 중입니다.",
    ],
)
def test_overview_direction_passes_when_each_term_has_its_own_word(headline) -> None:
    assert check(headline=headline).checks["direction"] == "pass"


@pytest.mark.parametrize(
    "text",
    [
        "봉지라면은 봉지라면 분야에서 관심이 가장 큽니다.",
        "봉지라면은 분야 1위입니다.",
        "그룹 안 순위가 높습니다.",
        "관심이 제일 큽니다.",
    ],
)
def test_single_item_group_note_must_not_compare(text) -> None:
    # 그룹에 ok 항목이 하나뿐이면(순위 없음) 다른 요소와 비교하는 문장을 쓰지 않는다.
    rules = ReplyRules(
        (ItemRule("p1", "봉지라면", "up", decimals("21.73", "1"), comparable=False),),
        cautions=("DOWN",),
    )

    result = check(rules, notes=[{"id": "p1", "text": text}])

    assert result.checks["comparison"] == "fail"


def test_single_item_group_note_may_describe_its_own_age() -> None:
    rules = ReplyRules(
        (ItemRule("p1", "봉지라면", "up", decimals("21.73"), comparable=False),),
        cautions=("DOWN",),
    )

    result = check(rules, notes=[{"id": "p1", "text": "50대 비중이 가장 큽니다."}])

    assert result.checks["comparison"] == "pass"


def test_comparison_allowed_when_group_has_rank() -> None:
    result = check(notes=note("e1", "식품 분야에서 관심이 가장 큽니다."))

    assert result.checks["comparison"] == "pass"


UPPER_RULES = ReplyRules(
    (
        ItemRule(
            "p1",
            "봉지라면",
            "up",
            decimals("21.73"),
            comparable=False,
            requested_category="봉지라면",
        ),
    ),
    cautions=("UPPER_CATEGORY",),
    overview_allowed=frozenset({Decimal(175)}),
    overview_directions={"봉지라면": "up"},
)
UPPER_CAUTION = [
    {
        "code": "UPPER_CATEGORY",
        "text": "봉지라면 분야 데이터가 부족해 라면 분야 기준으로 보았으며, 흐름이 다를 수 있습니다.",
    }
]


def test_upper_category_caution_may_name_the_requested_category() -> None:
    # 상위 분야로 봤다는 유의할 점은 원래 세부 카테고리 이름을 말해야 한다.
    result = check(
        UPPER_RULES,
        headline="봉지라면은 라면 분야에서 관심이 오르는 흐름입니다.",
        cautions=UPPER_CAUTION,
        notes=[{"id": "p1", "text": "라면 분야에서 50대 비중이 큽니다."}],
    )

    assert result.passed


@pytest.mark.parametrize(
    "change",
    [
        {"notes": [{"id": "p1", "text": "봉지라면 분야에서 21.73% 올랐습니다."}]},
        {"notes": [{"id": "p1", "text": "봉지라면분야에서 21.73% 올랐습니다."}]},
        {"headline": "봉지라면 분야 관심이 오르는 흐름입니다."},
        {"signals": ["봉지라면 분야에서 관심이 오릅니다."]},
    ],
)
def test_requested_category_must_not_be_used_as_queried_field(change) -> None:
    # 상위 카테고리(라면)로 조회한 수치를 원래 세부 카테고리(봉지라면) 분야로 말하지 않는다.
    base = {
        "headline": "봉지라면은 라면 분야에서 관심이 오르는 흐름입니다.",
        "cautions": UPPER_CAUTION,
        "notes": [{"id": "p1", "text": "라면 분야에서 50대 비중이 큽니다."}],
    }

    assert check(UPPER_RULES, **{**base, **change}).checks["category"] == "fail"


@pytest.mark.parametrize(
    "change",
    [
        {"notes": note("e1", "rankInGroup 1이고 25.6% 올랐습니다.")},
        {"notes": note("e2", "direction이 down입니다.")},
        {"headline": "식품 그룹에서 lastAvg가 가장 큽니다."},
        {"signals": ["groupScope가 같습니다."]},
    ],
)
def test_field_names_or_english_words_fail_style(change) -> None:
    # 실제 LLM이 필드 이름(rankInGroup, direction, lastAvg)을 문장에 그대로 썼다.
    result = check(**change)

    assert result.checks["style"] == "fail"
    assert not result.passed


def test_short_latin_abbreviation_passes_style() -> None:
    signals = ["트러플 월 검색 수는 PC보다 모바일이 많습니다."]

    assert check(signals=signals).checks["style"] == "pass"


@pytest.mark.parametrize(
    "text",
    [
        "트러플짜장은 유망합니다.",
        "출시를 추천합니다.",
        "두 요소의 종합 점수는 높습니다.",
        "트러플이 요소 순위 1위입니다.",
        "세 요소의 평균 관심이 큽니다.",
    ],
)
def test_overview_judgement_applies_to_overview_cells_not_note(text) -> None:
    # 종합 칸은 유망·추천·점수·순위·평균을 쓰지 않는다(판단·합산 금지). note에는 적용하지 않는다.
    for cell in (
        {"headline": text},
        {"signals": [text]},
        {"cautions": [{"code": "DOWN", "text": text}]},
        {"nextChecks": [f"가상 쇼핑몰에서 확인합니다, {text}"]},
    ):
        result = check(**cell)
        assert result.checks["overviewJudgement"] == "fail", cell
        assert any("overviewJudgement" in reason for reason in result.reasons)

    in_note = check(notes=note("e1", text))
    assert in_note.checks["overviewJudgement"] == "pass"


def test_note_may_say_average_index() -> None:
    # 항목 note의 "평균 지수"는 서버 계산값 설명이라 허용한다.
    text = "기간 평균 지수가 74.1입니다."

    assert check(notes=note("e1", text)).passed


@pytest.mark.parametrize(
    "next_checks",
    [
        ["연령대별 조회·가상 구매 반응을 확인합니다."],
        [NEXT_CHECKS[0], "30대 소비자 반응을 확인합니다."],
        ["가상쇼핑몰에서 확인합니다."],  # 공백까지 같아야 한다
    ],
)
def test_every_next_check_must_name_the_virtual_mall(next_checks) -> None:
    result = check(nextChecks=next_checks)

    assert result.checks["nextChecks"] == "fail"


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
        "매출이 큽니다.",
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
def test_banned_phrase_fails_in_every_cell(phrase) -> None:
    # 금지 표현은 note와 종합 칸 모두 검사한다. 공백을 지우고 어간으로 찾는다.
    in_note = check(notes=note("e2", f"50대 비중이 높고 {phrase}"))
    in_headline = check(headline=phrase)
    in_next = check(nextChecks=[f"가상 쇼핑몰에서 확인합니다, {phrase}"])

    for result in (in_note, in_headline, in_next):
        assert result.checks["bannedPhrases"] == "fail"
        assert not result.passed


def test_banned_phrase_list_is_not_extended() -> None:
    from app.trends.validate import BANNED_PHRASES

    assert BANNED_PHRASES == (
        "판매",
        "팔리",
        "팔릴",
        "팔린",
        "팔려",
        "팔렸",
        "매출",
        "시장 규모",
        "수요",
        "구매자",
        "구매력",
        "출시하면",
        "성공을 보장",
        "보장",
        "반드시",
        "확실히",
        "무조건",
    )


def test_reasons_do_not_contain_reply_text() -> None:
    # 실패 사유는 로그·추적에 남으므로 응답 원문을 넣지 않는다.
    result = check(notes=note("e2", "판매량이 99로 내렸습니다."))

    assert result.failed_checks == ["numbers", "bannedPhrases"]
    assert all("판매량이 99" not in reason for reason in result.reasons)


def test_numbers_are_checked_to_two_decimals() -> None:
    # 서버 계산값은 소수 둘째 자리다. 첫째 자리로 줄여 인용하면 다른 값이다.
    rules = ReplyRules(
        (ItemRule("e1", "트러플", "up", decimals("25.62", "74.14", "100.0")),),
        cautions=("DOWN",),
        overview_allowed=frozenset({Decimal(175)}),
    )

    def numbers(text: str) -> str:
        return check(rules, notes=[{"id": "e1", "text": text}]).checks["numbers"]

    assert numbers("25.62% 올랐고 평균 지수는 74.14입니다.") == "pass"
    assert numbers("지수 100으로 가장 높았고 25.62% 올랐습니다.") == "pass"
    assert numbers("25.6% 올랐습니다.") == "fail"
    assert numbers("25.620% 올랐습니다.") == "pass"


def test_neutral_up_and_down_word_is_not_a_trend_word() -> None:
    # 서버 틀 문장 "오르내림을 판단하지 않았습니다"는 방향을 말하는 표현이 아니다.
    rules = ReplyRules(
        (ItemRule("e1", "피자", "undetermined", decimals("1")),),
        cautions=("FEW_WEEKS",),
        overview_directions={},
    )
    caution = [
        {
            "code": "FEW_WEEKS",
            "text": "피자는 값이 있는 주가 적어 오르내림을 판단하지 않았습니다.",
        }
    ]

    result = check(
        rules,
        cautions=caution,
        headline="피자는 값이 적은 흐름입니다.",
        notes=[{"id": "e1", "text": "오르내림을 말하지 않고 40대 비중이 높습니다."}],
    )

    assert result.checks["direction"] == "pass"


def test_longer_untracked_term_is_not_split_by_a_shorter_tracked_term() -> None:
    # 추이를 판정한 요소(피자)가 판정하지 않은 요소(닭가슴살피자) 이름 안에서 다시 잡히지 않는다.
    rules = ReplyRules(
        ITEMS,
        cautions=("DOWN",),
        overview_directions={**DIRECTIONS},
        other_terms=frozenset({"닭가슴살피자", "닭가슴살"}),
    )
    headline = (
        "닭가슴살피자는 값이 적어 오르내림을 판단하지 않았고, 트러플은 오르고 있습니다."
    )

    assert check(rules, headline=headline).checks["direction"] == "pass"


LATIN_RULES = ReplyRules(
    (ItemRule("e1", "HMR", "up", decimals("74.1")),),
    cautions=(),
    overview_allowed=frozenset({Decimal(175)}),
    overview_directions={"HMR": "up"},
    other_terms=frozenset({"HMR", "BBQ"}),
    # 이번 요청에서 쓰는 이름(조합·분야 포함). 영문이어도 문장에 써도 된다.
    known_names=frozenset({"HMR", "BBQ", "HMR감자", "HMR 감자 그라탕"}),
)


def test_latin_names_in_this_request_pass_style() -> None:
    # 요소·조합·분야 이름이 영문(HMR, BBQ)이면 LLM이 그 이름을 쓰기만 해도 실패하던 문제.
    result = validate_reply(
        json.dumps(
            body(
                headline="HMR은 최근 4주 관심이 오르는 흐름입니다.",
                signals=["HMR감자 조합의 월 검색 수는 175회 이상입니다."],
                cautions=[{"code": "EXTRA", "text": "BBQ 맛은 근거가 적습니다."}],
                notes=[{"id": "e1", "text": "HMR은 30·40대 클릭 비중이 높습니다."}],
            ),
            ensure_ascii=False,
        ),
        LATIN_RULES,
    )

    assert result.checks["style"] == "pass"


@pytest.mark.parametrize(
    "change",
    [
        {"headline": "HMR의 rankInGroup 이 큽니다."},
        {"signals": ["HMR과 direction이 같습니다."]},
        {"notes": [{"id": "e1", "text": "HMR의 lastAvg는 높습니다."}]},
    ],
)
def test_field_names_still_fail_style_next_to_latin_names(change) -> None:
    base = {
        "cautions": [{"code": "EXTRA", "text": "근거가 적습니다."}],
        "notes": [{"id": "e1", "text": "30·40대 클릭 비중이 높습니다."}],
    }
    result = validate_reply(
        json.dumps(body(**{**base, **change}), ensure_ascii=False), LATIN_RULES
    )

    assert result.checks["style"] == "fail"


# 유의할 점 문장은 대상 요소·분야·조합을 말해야 한다(cautionTarget).
TARGET_RULES = ReplyRules(
    ITEMS,
    cautions=("DOWN", "UPPER_CATEGORY", "FEW_COMBINATION_SEARCHES"),
    overview_allowed=frozenset({Decimal(175), Decimal(20)}),
    overview_directions=DIRECTIONS,
    caution_targets={
        "DOWN": ("짜장",),
        "UPPER_CATEGORY": ("봉지라면", "라면"),
        "FEW_COMBINATION_SEARCHES": ("트러플짜장",),
    },
)


def target_cautions(down: str, upper: str, few: str) -> list[dict]:
    return [
        {"code": "DOWN", "text": down},
        {"code": "UPPER_CATEGORY", "text": upper},
        {"code": "FEW_COMBINATION_SEARCHES", "text": few},
    ]


GOOD_TARGETS = target_cautions(
    "짜장은 최근 4주 관심이 내려가고 있습니다.",
    "봉지라면 분야 데이터가 부족해 라면 분야 기준으로 보았습니다.",
    "트러플짜장 조합의 월 검색 수는 20회 미만입니다.",
)


def test_caution_naming_its_targets_passes() -> None:
    result = check(TARGET_RULES, cautions=GOOD_TARGETS)

    assert result.checks["cautionTarget"] == "pass"


@pytest.mark.parametrize(
    "code, text",
    [
        ("DOWN", "관심이 내려가고 있어 흐름을 더 지켜봐야 합니다."),
        ("DOWN", "트러플은 최근 4주 관심이 내려가고 있습니다."),
        ("UPPER_CATEGORY", "데이터가 부족해 상위 분야 기준으로 보았습니다."),
        ("FEW_COMBINATION_SEARCHES", "함께 찾는 소비자는 아직 적습니다."),
    ],
)
def test_caution_without_its_target_fails(code, text) -> None:
    cautions = [{**c, "text": text} if c["code"] == code else c for c in GOOD_TARGETS]

    result = check(TARGET_RULES, cautions=cautions)

    assert result.checks["cautionTarget"] == "fail"
    assert any(r.startswith(f"cautionTarget: cautions[{code}]") for r in result.reasons)


def test_caution_target_matching_ignores_spaces() -> None:
    cautions = [
        {**c, "text": "트러플 짜장 조합의 월 검색 수는 20회 미만입니다."}
        if c["code"] == "FEW_COMBINATION_SEARCHES"
        else c
        for c in GOOD_TARGETS
    ]

    assert check(TARGET_RULES, cautions=cautions).checks["cautionTarget"] == "pass"


def test_extra_caution_and_rules_without_targets_are_not_checked() -> None:
    # EXTRA는 대상이 없다. 대상을 모르는 규칙(caution_targets 없음)이면 검사하지 않는다.
    assert check().checks["cautionTarget"] == "pass"
