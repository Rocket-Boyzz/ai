"""ROC-88: 트렌드 해석 검사(app/trends/validate.py). ADR 초안 4절 그래프 6단계의 검사 목록을 하나씩 확인한다."""

import json

import pytest

from app.graphs.trend import known_names
from app.trends.validate import validate_reply
from tests.trend_helpers import analysed, element, fixture, request_body
from tests.trend_reply import REPLY, reply, reply_json

REQUEST, CARDS, ANALYSIS = analysed(fixture("realistic"))
NAMES = known_names(REQUEST)


def validate(content: str):
    return validate_reply(content, ANALYSIS, NAMES)


def failed(**change) -> list[str]:
    result = validate(reply_json(**change))
    return result.failed_checks


def with_insight(index: int = 0, **change):
    insights = reply()["insights"]
    insights[index].update(change)
    return {"insights": insights}


def with_weakness(index: int = 0, **change):
    weaknesses = reply()["weaknesses"]
    weaknesses[index].update(change)
    return {"weaknesses": weaknesses}


def with_action(index: int, **change):
    actions = reply()["actions"]
    actions[index].update(change)
    return {"actions": actions}


def test_valid_reply_passes() -> None:
    result = validate(reply_json())

    assert result.passed
    assert result.failed_checks == []
    assert result.output.verdict == REPLY["verdict"]


def test_fact_numbers_in_test_reply_match_server_facts() -> None:
    # 테스트용 정상 응답이 가리키는 사실 번호가 의도한 사실인지 확인한다(서버 번호 순서가 바뀌면 여기서 먼저 깨진다).
    text = {f.id: f.text for f in ANALYSIS.facts}

    assert "트러플: 식품 분야 최근 4주 클릭 지수 오름" in text["F1"]
    assert "트러플: 식품 안 비중 1위" in text["F4"]
    assert "짜장: 식품 분야 최근 4주 클릭 지수 내림" in text["F6"]
    assert "트러플라면" in text["F14"] and "클릭이 적음" in text["F14"]
    assert "재료 자체는 관심·검색이 위쪽" in text["F16"]
    assert "8주 내내" in text["F17"]
    assert "트러플짜장 조합" in text["F20"]


def test_non_json_or_wrong_shape_fails_schema() -> None:
    for content in ("설명입니다", "[]", json.dumps({"verdict": "x"})):
        result = validate(content)
        assert result.failed_checks == ["schema"]
        assert result.output is None


def test_extra_field_fails_schema() -> None:
    body = reply()
    body["overview"] = "x"

    assert validate(json.dumps(body, ensure_ascii=False)).failed_checks == ["schema"]


@pytest.mark.parametrize(
    "change",
    [
        {"verdict": "가" * 79 + "니다."},
        with_insight(0, title="가" * 31),
        with_insight(0, body="가" * 221 + "니다."),
        with_weakness(0, text="가" * 118 + "니다."),
    ],
    ids=["verdict", "title", "body", "weakness"],
)
def test_length_limits(change) -> None:
    assert "schema" in failed(**change)


def test_insight_count_must_match() -> None:
    assert "schema" in failed(insights=reply()["insights"][:2])


def test_strengths_range() -> None:
    assert "schema" in failed(strengths=[])  # 긍정 사실이 있으면 1개 이상
    one = reply()["strengths"][0]
    assert "schema" in failed(strengths=[one] * 4)


def test_strengths_must_be_empty_without_positive_facts() -> None:
    analysis = analysed(fixture("all-failed"))[2]
    result = validate_reply(reply_json(), analysis, NAMES)

    assert "schema" in result.failed_checks
    assert any("strengths는 0개" in r for r in result.reasons)


def test_weaknesses_range() -> None:
    assert "schema" in failed(weaknesses=reply()["weaknesses"][:1])  # 서버 코드 2개
    extra = [*reply()["weaknesses"], *([reply()["weaknesses"][0]] * 3)]
    assert "schema" in failed(weaknesses=extra)  # 최대 4개


def test_weaknesses_message_states_real_minimum_without_server_codes() -> None:
    # 서버 코드가 0개여도 약점은 1개 이상이다. 문제 문장이 "0개 이상"이면 LLM이 0개를 다시 내 3번 모두 실패한다(2026-11-05).
    # 오르는 상품 종류 하나(쫄깃한 떡볶이 실측과 같은 모양): 유의할 점이 없다.
    body = request_body(
        [element("떡볶이", [60, 62, 65, 63, 70, 74, 78, 80], type="product")]
    )
    request, _cards, analysis = analysed(body)
    assert analysis.codes == []

    result = validate_reply(reply_json(weaknesses=[]), analysis, known_names(request))

    assert "weaknesses는 1개 이상(서버 코드 0개), 최대 4개여야 한다." in result.reasons


def test_actions_count_and_kinds() -> None:
    assert "schema" in failed(actions=reply()["actions"][:2])
    only_hypothesis = [with_action(0, kind="가설 확인")["actions"][0]] * 3
    assert "schema" in failed(actions=only_hypothesis)
    six = reply()["actions"] * 2
    assert "schema" in failed(actions=six)
    assert "schema" in failed(**with_action(0, kind="기타"))


def test_hypothesis_actions_are_at_most_two() -> None:
    actions = reply()["actions"]
    actions += [{**actions[2]}, {**actions[2]}]

    assert "schema" in failed(actions=actions)


def test_hypothesis_action_is_checked_in_virtual_mall() -> None:
    # 가설 확인도 서비스 안(가상 쇼핑몰)에서 확인한다. 설문·시식 같은 서비스 밖 방법은 받지 않는다.
    outside = with_action(
        2, text="트러플 향이 구매 이유인지는 가설이며 소비자 설문으로 확인합니다."
    )
    assert "schema" in failed(**outside)


def test_basis_must_exist_and_be_nonempty() -> None:
    assert "schema" in failed(**with_insight(0, basis=[]))
    assert "schema" in failed(**with_insight(0, basis=["F99"]))
    assert "schema" in failed(**with_weakness(0, basis=[]))
    # 가설 확인은 근거를 비워도 된다.
    assert validate(reply_json()).passed


def test_weakness_code_must_be_this_requests_code_or_llm() -> None:
    assert "schema" in failed(**with_weakness(1, code="LOW_INTEREST"))
    assert validate(
        reply_json(**with_weakness(1, code="LLM", basis=["F16"]))
    ).failed_checks == ["codes"]


@pytest.mark.parametrize(
    "text",
    [
        "트러플은 식품에서 관심이 오릅니다",
        "트러플은 식품에서 관심이 오른다.",
        "트러플은 오릅니다. 짜장은 내려요.",
    ],
)
def test_sentences_must_end_with_nida(text) -> None:
    assert "style" in failed(verdict=text)
    assert "style" in failed(strengths=[{"text": text, "basis": ["F1", "F4"]}])


def test_title_may_omit_nida_but_other_slots_may_not() -> None:
    assert validate(reply_json(**with_insight(0, title="트러플 상승"))).passed
    assert "style" in failed(verdict="트러플은 끄는 힘이 있습니다")


def test_english_and_fact_numbers_are_exposed() -> None:
    assert "style" in failed(verdict="트러플은 F1처럼 오릅니다.")
    assert "style" in failed(verdict="트러플은 trend가 오릅니다.")


def test_english_in_request_names_is_allowed() -> None:
    body = fixture("realistic")
    body["groups"][0]["items"][0]["term"] = "HMR"
    body["groups"][0]["items"][0]["queriedTerm"] = "HMR"
    body["groups"][1]["items"][0]["term"] = "HMR"
    request, _, analysis = analysed(body)

    result = validate_reply(
        reply_json(verdict="HMR은 끄는 힘이 있으나 봉지라면과 붙은 검색은 약합니다."),
        analysis,
        known_names(request),
    )

    assert "style" not in result.failed_checks


@pytest.mark.parametrize(
    "word",
    [
        "가격",
        "할인",
        "저가",
        "고가",
        "용량",
        "한정판",
        "출시",
        "판매",
        "매출",
        "구매 확률",
        "구매자 비율",
        "구매력",
        "보장",
        "무조건",
        "반드시",
        "확실히",
    ],
)
def test_banned_words(word) -> None:
    assert "banned" in failed(verdict=f"트러플은 {word} 없이 끄는 힘이 있습니다.")


@pytest.mark.parametrize(
    "sentence",
    [
        "가상 쇼핑몰에서 30대의 조회·가상 구매 반응을 확인합니다.",
        "트러플은 최근 4주 클릭 지수가 올랐습니다.",
    ],
)
def test_banned_does_not_block_virtual_purchase(sentence) -> None:
    # ROC-253: "구매" 한 낱말을 넣지 않아 서비스 안 "가상 구매"는 막히지 않는다
    assert "banned" not in failed(verdict=sentence)


@pytest.mark.parametrize(
    "word",
    [
        "칼로리",
        "단백질",
        "고단백",
        "프로틴",
        "다이어트",
        "건강",
        "영양",
        "저당",
        "무설탕",
    ],
)
def test_health_words_outside_hypothesis(word) -> None:
    assert "health" in failed(verdict=f"트러플은 {word} 면에서 끄는 힘이 있습니다.")
    suggestion = with_action(0, text=f'상품명에 "{word}"를 넣어 30·40대를 겨냥합니다.')
    assert "health" in failed(**suggestion)


def test_health_words_are_allowed_in_hypothesis_action() -> None:
    change = with_action(
        2,
        text="건강 이미지가 구매 이유인지는 가설이며 가상 쇼핑몰 반응으로 확인합니다.",
    )

    assert validate(reply_json(**change)).passed


def test_number_must_be_in_facts() -> None:
    # 해석 문장(verdict)의 만든 값은 TC-AIREG-008 시나리오가 본다. 여기서는 다른 칸(강점)을 본다.
    assert "numbers" in failed(
        strengths=[{"text": "트러플 월 검색이 999회입니다.", "basis": ["F1"]}]
    )


@pytest.mark.parametrize("pct", ["30", "40", "4", "8"])
def test_age_week_notation_in_facts_is_not_an_allowed_number(pct: str) -> None:
    # ROC-266: 사실의 '30대·40대'(F2)·'최근 4주'(F1)·'8주 내내'(F17)·'값 있는 주 6/8'(F14)의 숫자가 허용 수치가 되면 안 된다.
    verdict = f"트러플은 최근 4주 클릭 지수가 이전 4주보다 {pct}% 올랐습니다."

    assert "numbers" in failed(verdict=verdict)


@pytest.mark.parametrize(
    "verdict",
    [
        "트러플은 최근 4주 클릭 지수가 이전 4주보다 25.62% 올랐습니다.",
        "트러플은 30대·40대 여성이 많이 찾았습니다.",
        "트러플은 30·40대, 짜장은 50대·60대 이상이 많이 찾았습니다.",
        "짜장라면은 8주 동안 클릭이 있었습니다.",
    ],
)
def test_fact_numbers_and_age_week_notation_pass(verdict: str) -> None:
    # ROC-266: 사실 쪽 표기를 지워도 서버 값(F1 25.62%)과 연령·주 표기 문장은 통과한다.
    assert "numbers" not in failed(verdict=verdict)


def test_numbers_from_facts_and_age_week_notation_are_allowed() -> None:
    change = with_insight(
        0,
        body="트러플은 최근 25.62% 올랐고 30대 이상 최근 4주 8주 내내 관심입니다. 식품 안 비중은 1위입니다.",
    )

    assert "numbers" not in failed(**change)


def test_strength_basis_polarity() -> None:
    negative = {"strengths": [{"text": "트러플은 오릅니다.", "basis": ["F1", "F6"]}]}
    neutral_only = {
        "strengths": [{"text": "트러플은 연령이 있습니다.", "basis": ["F2"]}]
    }

    assert "polarity" in failed(**negative)
    assert "polarity" in failed(**neutral_only)


def test_weakness_basis_cannot_be_positive_only() -> None:
    assert "polarity" in failed(**with_weakness(1, basis=["F1"]))
    # 서버 코드의 근거 사실을 함께 넣고 부정 사실이 있으면 통과한다.
    assert validate(reply_json(**with_weakness(1, basis=["F16", "F1"]))).passed


def test_server_code_weakness_needs_its_basis_fact() -> None:
    assert "codes" in failed(**with_weakness(0, basis=["F7"]))
    assert "codes" in failed(**with_weakness(0, code="LLM"))
    weaknesses = reply()["weaknesses"]
    weaknesses[1]["code"] = "DOWN"
    assert "codes" in failed(weaknesses=weaknesses)


def test_trend_direction_in_clause() -> None:
    assert "clauses" in failed(
        strengths=[{"text": "짜장은 최근 4주 관심이 올랐습니다.", "basis": ["F1"]}]
    )
    assert "clauses" in failed(verdict="트러플은 관심이 내렸습니다.")
    # 오르내림이라는 낱말은 방향이 아니다.
    assert "clauses" not in failed(verdict="트러플은 오르내림이 큽니다.")


def test_element_name_used_for_compound_is_not_checked_by_element_trend() -> None:
    # "트러플을 붙인 검색"은 합성어 이야기라 요소 트러플의 추이(오름)로 판정하지 않는다.
    assert "clauses" not in failed(verdict="트러플을 붙인 봉지라면 클릭은 내렸습니다.")
    assert "clauses" not in failed(verdict="트러플 합성어 클릭은 내렸습니다.")
    assert "clauses" in failed(verdict="트러플은 최근 4주 클릭이 내렸습니다.")


def test_clause_with_two_elements_is_not_checked() -> None:
    assert "clauses" not in failed(verdict="트러플은 오르지만 짜장은 내립니다.")
    assert "clauses" not in failed(verdict="트러플과 짜장은 오르고 내립니다.")


def test_rank_in_clause() -> None:
    assert "clauses" in failed(verdict="짜장은 식품에서 관심이 가장 큽니다.")
    assert "clauses" in failed(verdict="짜장은 식품 안 비중 1위입니다.")
    assert "clauses" in failed(verdict="트러플은 식품에서 관심이 가장 작습니다.")
    assert "clauses" not in failed(verdict="트러플은 식품에서 관심이 가장 큽니다.")
    # 검색이 있는 절은 검색 수 순위로 본다(트러플 검색 1위, 봉지라면 꼴찌).
    assert "clauses" not in failed(verdict="트러플은 검색이 가장 많습니다.")
    assert "clauses" in failed(verdict="짜장은 검색이 가장 많습니다.")
    assert "clauses" not in failed(verdict="봉지라면은 검색이 가장 적습니다.")


def test_age_clause_is_not_a_rank_claim() -> None:
    assert "clauses" not in failed(verdict="짜장은 50대 비중이 가장 큽니다.")


def test_compound_rank_in_clause() -> None:
    # 합성어 순위: 짜장라면 1위, 트러플라면 2위
    assert "clauses" in failed(verdict="트러플라면은 합성어 중 클릭이 가장 큽니다.")
    assert "clauses" not in failed(verdict="짜장라면은 합성어 중 클릭이 가장 큽니다.")
    # 합성어가 둘 나오는 절은 어느 쪽 순위인지 가를 수 없어 보지 않는다.
    assert "clauses" not in failed(
        verdict="트러플라면과 짜장라면 중 짜장라면이 합성어 1위입니다."
    )


def test_combination_judgement_in_clause() -> None:
    # 트러플짜장은 월 검색 180회(적지 않음)
    assert "clauses" in failed(verdict="트러플짜장은 함께 찾는 검색이 적습니다.")
    assert "clauses" not in failed(
        verdict="트러플짜장은 함께 찾는 검색이 적지 않습니다."
    )


def test_combination_judgement_with_mixed_combinations_is_not_checked() -> None:
    # ranked: 단호박고구마·단호박찰떡은 적지 않음, 단호박밤은 적음
    request, _, analysis = analysed(fixture("ranked"))
    names = known_names(request)

    def combo_reasons(text: str) -> list[str]:
        content = reply_json(verdict=text)
        return [
            r
            for r in validate_reply(content, analysis, names).reasons
            if "조합 판정" in r
        ]

    assert not combo_reasons(
        "단호박고구마와 단호박찰떡 조합은 검색이 적지 않아 여지가 있으나 단호박밤 조합은 검색이 적습니다."
    )
    # 판정이 다른 조합을 한 절에 섞으면 어느 조합의 말인지 가를 수 없어 보지 않는다.
    assert not combo_reasons("단호박고구마와 단호박밤 조합은 검색이 적습니다.")
    assert combo_reasons("단호박고구마 조합은 검색이 적습니다.")


def sparse_reasons(verdict: str) -> list[str]:
    body = fixture("realistic")
    items = body["groups"][0]["items"]
    items[1]["weekly"] = items[1]["weekly"][:5]  # 짜장은 5주뿐이라 클릭 적음
    request, _, analysis = analysed(body)
    content = reply_json(verdict=verdict)

    return validate_reply(content, analysis, known_names(request)).reasons


def test_sparse_element_swings_are_not_allowed() -> None:
    assert any(
        "클릭이 적은 요소의 오르내림" in r
        for r in sparse_reasons("짜장은 최근 관심이 올랐습니다.")
    )
    reasons = sparse_reasons("짜장은 클릭이 적어 오르내림을 말하기 어렵습니다.")
    assert not any("말하기 어렵" in r for r in reasons)


def test_all_failed_checks_are_collected_with_reasons() -> None:
    result = validate(reply_json(verdict="트러플은 가격이 F1처럼 올랐습니다"))

    assert {"style", "banned"} <= set(result.failed_checks)
    assert len(result.reasons) >= 2
    assert not result.passed
