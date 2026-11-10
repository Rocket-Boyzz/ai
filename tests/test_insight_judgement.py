"""ROC-206: judgement 검사의 항목별 규칙(문장 나누기)과 오탐 방지 회귀. TC 수준 동작은 ai-insight.feature TC-AI-021~027에 있다.

회귀 데이터는 2026-11-05 실제 gpt-5-mini 출력이다(fixtures/insight/real-insights-2026-11-05.json). 그때 검사 5종을 통과했으므로
새 규칙도 통과시켜야 한다. 2·3번째 건은 일부 항목만 기록돼 있어 그 항목을 가리키는 사유만 본다.
"""

import json
from pathlib import Path

import pytest

from app.tools.validate_insight import split_sentences, validate_insight
from tests.insight_inputs import (
    CHARTS,
    five_card_input,
    flat_overlap_input,
    key_target_close_input,
    key_target_distinct_input,
    near_tie_input,
    sample_input,
)

REAL_INSIGHTS = json.loads(
    (
        Path(__file__).parent / "fixtures" / "insight" / "real-insights-2026-11-05.json"
    ).read_text(encoding="utf-8")
)["cases"]
# 과거 실제 출력 기록(charts 이전)에는 charts가 없어 테스트에서 붙여 쓴다. 기록 파일은 고치지 않는다.
for _case in REAL_INSIGHTS:
    if "insight" in _case:
        _case["insight"] = _case["insight"] | {"charts": dict(CHARTS)}


@pytest.mark.parametrize(
    ("text", "count"),
    [
        ("전환율은 15%(95% 구간 9.3%~23.3%)입니다. 20대 전환율은 20%입니다.", 2),
        ("한 문장입니다.", 1),
        ("마침표 없이 끝남", 1),
        ("1. 목록 번호는 나누지 않습니다.", 1),
        ("첫째입니다! 둘째인가요? 셋째입니다.", 3),
    ],
)
def test_split_sentences(text, count) -> None:
    assert len(split_sentences(text)) == count


def judgement_reasons(field: str, text: str) -> list[str]:
    reply = REAL_INSIGHTS[0]["insight"] | {field: text}
    result = validate_insight(json.dumps(reply, ensure_ascii=False), sample_input())
    return [r for r in result.reasons if r.startswith(f"judgement: {field}")]


def test_negated_preliminary_is_not_a_preliminary_claim() -> None:
    # sample-input은 judgeable이다. '예비 결과가 아닌'은 예비 결과라고 쓴 것이 아니다.
    assert (
        judgement_reasons("conclusion", "예비 결과가 아닌 판정 가능한 표본입니다.")
        == []
    )
    assert judgement_reasons("conclusion", "예비 결과로는 반응이 좋은 편입니다.")


def test_real_full_insight_passes_all_checks() -> None:
    case = REAL_INSIGHTS[0]
    result = validate_insight(
        json.dumps(case["insight"], ensure_ascii=False), sample_input()
    )
    assert result.passed, result.reasons


@pytest.mark.parametrize("case", REAL_INSIGHTS[1:], ids=["five-card-1", "five-card-2"])
def test_real_partial_insights_pass_their_items(case) -> None:
    # 기록되지 않은 항목은 1번째 건으로 채우고, 기록된 항목을 가리키는 사유만 본다.
    partial = case["partial_insight"]
    reply = REAL_INSIGHTS[0]["insight"] | partial
    result = validate_insight(json.dumps(reply, ensure_ascii=False), five_card_input())
    assert [
        reason
        for reason in result.reasons
        if reason.split(": ", 1)[1].startswith(tuple(partial))
    ] == []


# reviewer가 찾은 오탐(정상 문장인데 실패하던 것). (항목, sample 코드, 문장)
NORMAL_SENTENCES = [
    # 판정 보류 결론의 표본 부족·추가 수집 표현
    ("conclusion", "insufficient", "표본이 충분하지 않아 추가 수집이 필요합니다."),
    ("conclusion", "insufficient", "소표본이라 아직 결론을 내리지 않습니다."),
    ("conclusion", "insufficient", "고유 조회자가 30명 미만이라 판정하기 이릅니다."),
    ("conclusion", "insufficient", "더 많은 조회자를 모은 뒤 판단해야 합니다."),
    ("conclusion", "insufficient", "조회자 수가 적고 결론을 내리기 어렵습니다."),
    ("conclusion", "insufficient", "표본이 충분하지 않아 판정을 미룹니다."),
    # 판정 가능일 때 하위 집단·주별 표본 언급과 부정 표현
    ("limit", "judgeable", "연령대·성별 교차군은 표본이 적어 해석에 한계가 있습니다."),
    (
        "limit",
        "judgeable",
        "연령·성별로 나눠 보면 표본이 적어 해석에 주의가 필요합니다.",
    ),
    ("limit", "judgeable", "주별로 나누면 표본이 적어 주간 비교는 조심해야 합니다."),
    ("risk", "judgeable", "주별 표본이 적어 추이 해석이 불확실합니다."),
    (
        "limit",
        "judgeable",
        "전체 표본이 부족한 수준은 아니지만 일부 고객군은 30명 미만입니다.",
    ),
    (
        "limit",
        "judgeable",
        "전체 표본이 적은 편은 아니지만 일부 고객군은 30명 미만입니다.",
    ),
    # 가격에 붙지 않은 조정 말
    (
        "improve",
        "judgeable",
        "전환율을 올리려면 가격보다 상세 이미지와 문구를 먼저 점검하세요.",
    ),
    (
        "next",
        "judgeable",
        "관찰 기간을 조정해 가격 위치와 무관하게 전환율이 유지되는지 확인하세요.",
    ),
    (
        "next",
        "judgeable",
        "가격 표시와 상세 이미지의 첫인상이 전환에 미치는 영향을 확인하세요.",
    ),
    # 판정 가능 결론의 부정한 '예비'와 '예비 구매자'
    ("conclusion", "judgeable", "이번 결과는 예비 결과가 아닙니다."),
    ("conclusion", "judgeable", "예비 단계의 결과가 아니며 판정 가능한 표본입니다."),
    ("conclusion", "judgeable", "예비 구매자의 반응이 좋은 편입니다."),
    # 카테고리 판정 전이라 단정하지 않는 문장
    (
        "conclusion",
        "judgeable",
        "카테고리 대비 반응은 판정 전이라 전환율이 높다고 단정하기 이릅니다.",
    ),
    (
        "risk",
        "judgeable",
        "카테고리 대비 반응이 확인되기 전이므로 전환율 15%를 높게 해석하는 것은 위험합니다.",
    ),
    # 검증 문장 속 판촉 낱말
    (
        "next",
        "judgeable",
        "상세 페이지의 마케팅 문구를 바꾼 두 버전의 가상 구매 전환율을 비교하세요.",
    ),
    (
        "next",
        "judgeable",
        "쿠폰·광고 같은 판촉 없이 가상 쇼핑몰 조회만으로 전환율을 다시 확인하세요.",
    ),
    ("next", "judgeable", "프로모션 문구 없이 노출했을 때 반응을 확인하세요."),
]


def reasons_for(field: str, text: str, inp: dict) -> list[str]:
    """1번째 실제 출력의 field만 바꿔 검사하고 그 항목을 가리키는 사유를 돌려준다."""
    reply = REAL_INSIGHTS[0]["insight"] | {field: [text] if field == "next" else text}
    result = validate_insight(json.dumps(reply, ensure_ascii=False), inp)
    return [r for r in result.reasons if r.split(": ", 1)[1].startswith(field)]


def with_sample(code: str) -> dict:
    data = sample_input()
    for card in data["judgements"]:
        if card["key"] == "sample":
            card["judgement"]["code"] = code
    return data


@pytest.mark.parametrize(("field", "sample", "text"), NORMAL_SENTENCES)
def test_normal_sentences_are_not_judgement_failures(field, sample, text) -> None:
    assert reasons_for(field, text, with_sample(sample)) == []


def test_small_sample_flag_is_read_as_insufficient() -> None:
    # sample 카드가 판정 가능이어도 smallSample이 true면 판정 보류로 본다.
    data = with_sample("judgeable") | {"smallSample": True}
    assert reasons_for("conclusion", "표본이 충분해 판정 가능합니다.", data)
    assert reasons_for("conclusion", "표본이 부족해 더 모아야 합니다.", data) == []


def test_reason_names_matched_word_in_korean() -> None:
    # 재시도 때 LLM이 고칠 곳을 알도록 걸린 낱말을 넣고, 판정 코드 대신 한국어 이름을 쓴다.
    [sample] = reasons_for(
        "conclusion", "예비 결과로는 반응이 좋은 편입니다.", with_sample("judgeable")
    )
    assert "'예비'" in sample and "판정 가능" in sample and "judgeable" not in sample
    # 10%는 numbers 검사에도 걸리므로 judgement 사유만 본다.
    [price] = [
        r
        for r in reasons_for(
            "improve", "가격을 10% 낮추는 것을 권합니다.", with_sample("judgeable")
        )
        if r.startswith("judgement")
    ]
    assert "'가격을 10% 낮추'" in price


# ROC-218: 추이가 하락으로 판정되지 않았으면(변화 판정 없음 등) 내려간 것으로 읽히는 말을 쓰지 않는다.
# TC 시나리오 없음: ROC-218 — 추이 변화 판정 없음일 때 하락 표현이 있으면 judgement 실패
FALLING_SENTENCES = [
    ("summary", "마지막 주 전환율은 첫 주보다 떨어졌습니다.", "떨어졌"),
    ("conclusion", "최근 전환율이 하락하고 있어 주의가 필요합니다.", "하락"),
    ("risk", "주별 전환율이 감소 추세라 반응이 약해질 수 있습니다.", "감소"),
    (
        "risk",
        "마지막 주 반응이 낮아졌지만 구간이 겹쳐 변화를 판정하지 않았습니다.",
        "낮아졌",
    ),
    ("limit", "변화 판정 없음이지만 가상 구매 반응은 줄어드는 흐름입니다.", "줄어드"),
    # -ㅂ니다 활용형
    ("summary", "전환율이 떨어집니다.", "떨어집"),
    ("summary", "전환율이 낮아집니다.", "낮아집"),
    ("summary", "전환율이 줄어듭니다.", "줄어듭"),
    ("summary", "전환율이 첫 주 12.5%에서 마지막 주 16%로 떨어집니다.", "떨어집"),
    ("risk", "전환율이 마지막 주에 내려왔습니다.", "내려왔"),
    ("risk", "전환율 추이가 하향하고 있습니다.", "하향"),
    ("risk", "가상 구매 반응이 꺾였습니다.", "꺾"),
    # 과거형 연결어미(했고·었으며) 뒤의 부정은 다른 서술어에 붙은 것이다.
    ("summary", "전환율이 하락했고 원인은 확인되지 않았습니다.", "하락"),
    ("summary", "반응이 줄었으며 다른 고객군과 차이가 없습니다.", "줄었"),
    ("summary", "전환율이 내려갔고 원인은 확인되지 않았습니다.", "내려갔"),
    # 현재 진행형도 부정이 없으면 단정이다.
    ("risk", "전환율이 떨어지고 있습니다.", "떨어지"),
    # 앞 구는 다른 지표여도 하락 말이 붙은 구에 전환·반응이 있으면 본다.
    ("summary", "조회 수는 그대로이고 전환율은 떨어졌습니다.", "떨어졌"),
    # 재검토 지적(미탐): '…였고·…이며'로 끊긴 구에 % 수치가 있거나, 바로 앞 구에 주어가 있으면 본다.
    ("summary", "첫 주 전환율은 22%였고 마지막 주는 13.8%로 떨어졌습니다.", "떨어졌"),
    ("summary", "첫 주 전환율은 22%이며 마지막 주는 13.8%로 낮아졌습니다.", "낮아졌"),
    ("summary", "전환율은 첫 주 22%이고 마지막 주 13.8%로 하락했습니다.", "하락"),
    ("summary", "반응은 첫 주에 가장 높았으며 이후 감소했습니다.", "감소"),
    ("summary", "전환율은 광고 없이도 마지막 주에 떨어졌습니다.", "떨어졌"),
    (
        "summary",
        "첫 주 전환율은 22%, 마지막 주는 13.8%로 낮아졌으며 두 구간이 겹쳐 변화를 판정하지 않았습니다.",
        "낮아졌",
    ),
]
# 판정을 부정하거나, 확인할 일로 묻거나, 전환·반응이 아닌 지표를 말한 문장은 넘긴다.
NOT_FALLING_SENTENCES = [
    ("conclusion", "첫 주와 마지막 주 구간이 겹쳐 하락으로 판정하지 않았습니다."),
    ("summary", "주별 전환율의 하락 여부는 판정되지 않았습니다."),
    ("risk", "전환율 감소 추세는 확인되지 않았습니다."),
    ("next", "주별 전환율이 낮아지는지 계속 확인하세요."),
    ("summary", "마지막 주 조회 수는 첫 주보다 줄었습니다."),
    ("improve", "같은 카테고리 대비 반응이 낮아 우선 가격을 점검해 볼 수 있습니다."),
    # 판단을 미루는 말(이릅·모릅)
    ("conclusion", "전환율이 하락했다고 보기는 이릅니다."),
    ("conclusion", "전환율 하락으로 판단하기 이릅니다."),
    ("conclusion", "전환율이 하락했다고 말하기는 아직 이릅니다."),
    ("risk", "전환율이 하락할지는 아직 모릅니다."),
    # 가능성 표현(~ㄹ 수 있습니다)은 하락 판정 단정이 아니다.
    ("risk", "앞으로 반응이 줄어들 수 있습니다."),
    ("risk", "가상 구매 반응이 감소할 수 있습니다."),
    ("limit", "가상 구매라 실제 구매에서는 전환율이 낮아질 수 있습니다."),
    # 가격·부담에 붙은 하락 말, 전환·반응이 아닌 구매 지표
    ("next", "가격 하락 시 가상 구매 반응이 달라지는지 확인합니다."),
    ("next", "가격 하락이 구매 전환에 주는 영향을 가상 쇼핑몰에서 확인합니다."),
    ("next", "재구매 의향 감소 요인을 상세 페이지 문구 비교로 확인합니다."),
    ("next", "가격 부담 감소로 구매 전환이 오를지 확인합니다."),
    ("summary", "마지막 주 조회 수와 가상 구매 수는 첫 주보다 줄었습니다."),
    # 하락 말에서 떨어진 자리의 부정·유보
    ("risk", "반응이 감소할 가능성은 아직 확인되지 않았습니다."),
    ("limit", "구간이 겹쳐 전환율 하락으로 판정할 근거는 아직 없습니다."),
    ("summary", "전환율 추이는 하락, 상승 어느 쪽으로도 판정하지 않았습니다."),
    # reviewer 지적(오탐): 하락 말이 붙은 구에 전환·반응이 없으면 다른 지표 이야기다.
    (
        "summary",
        "마지막 주 조회 수는 첫 주보다 줄었지만 전환율 추이는 판정하지 않았습니다.",
    ),
    ("summary", "조회 수는 줄었고 전환율은 두 구간이 겹쳐 변화를 판정하지 않았습니다."),
    # 현재형 '-지고 있'·'-들고 있'은 끊지 않는다(과거형 연결어미에서만 끊음).
    ("next", "주별 전환율이 낮아지고 있는지 계속 확인하세요."),
    ("next", "가상 구매 반응이 줄어들고 있는지 확인합니다."),
    ("conclusion", "전환율이 떨어지고 있다고 단정하기 어렵습니다."),
    # 가능성 표현(가능성·여지·우려)
    ("limit", "실제 구매에서는 전환율이 낮아질 가능성이 있습니다."),
    ("limit", "실제 전환율은 이보다 떨어질 여지가 있습니다."),
    # 조사가 붙은 가격
    ("next", "가격이 내려갈 때 가상 구매 전환율 변화를 확인합니다."),
]


def with_trend(code: str | None) -> dict:
    data = sample_input()
    data["judgements"] = [c for c in data["judgements"] if c["key"] != "trend"]
    if code:
        data["judgements"].append(
            {"key": "trend", "label": "기간 추이", "judgement": {"code": code}}
        )
    return data


@pytest.mark.parametrize("code", ["flat", "insufficient", "not_comparable", None])
@pytest.mark.parametrize(("field", "text", "word"), FALLING_SENTENCES)
def test_falling_words_fail_when_trend_is_not_falling(code, field, text, word) -> None:
    found = reasons_for(field, text, with_trend(code))
    assert any(r.startswith("judgement") and f"'{word}" in r for r in found), found


@pytest.mark.parametrize(("field", "text"), NOT_FALLING_SENTENCES)
def test_not_falling_sentences_pass_when_trend_is_flat(field, text) -> None:
    assert reasons_for(field, text, with_trend("flat")) == []


# 뒤쪽 구를 소수점(13.8%)의 마침표에서 끊지 않는다. 수치가 있는 flat-overlap 입력(추이 flat)으로 본다.
@pytest.mark.parametrize(
    ("field", "text"),
    [
        (
            "conclusion",
            "전환율이 떨어졌다고 보기에는 13.8%와 22%의 구간이 겹쳐 이릅니다.",
        ),
        (
            "summary",
            "전환율이 낮아진 것처럼 보이는 13.8%도 구간이 겹쳐 하락으로 판정하지 않았습니다.",
        ),
    ],
)
def test_negation_after_decimal_is_in_same_clause(field, text) -> None:
    assert reasons_for(field, text, flat_overlap_input()) == []


@pytest.mark.parametrize("code", ["falling", "rising"])
@pytest.mark.parametrize(("field", "text", "word"), FALLING_SENTENCES)
def test_falling_words_are_not_checked_when_trend_is_judged(
    code, field, text, word
) -> None:
    # 상승일 때 하락 말은 판정과 반대지만 다른 카드처럼 반대 문장은 아직 검사하지 않는다(ADR 2026-11-06 결정 1-3).
    found = reasons_for(field, text, with_trend(code))
    assert [r for r in found if r.startswith("judgement")] == []


# ROC-218: 후보가 여럿이면 함께 쓴다. 연령대를 하나씩 붙여 써야 target 검사(후보 밖 고객군)를 통과한다.
# '20대 여성·남성'은 find_groups가 '남성'을 연령대 없는 '성별 남'으로 읽어 후보 밖으로 실패시킨다(프롬프트가 이 꼴을 막는다).
@pytest.mark.parametrize(
    "text",
    [
        "핵심 타깃 후보는 20대 여성과 20대 남성입니다.",
        "핵심 타깃 후보는 20대 전체입니다.",
    ],
)
def test_candidates_with_age_on_each_group_pass_target(text) -> None:
    assert reasons_for("target", text, near_tie_input()) == []


def test_candidates_sharing_one_age_fail_target() -> None:
    found = reasons_for(
        "target", "핵심 타깃 후보는 20대 여성·남성입니다.", near_tie_input()
    )
    assert found == ["judgement: target에 핵심 타깃 후보가 아닌 고객군 '성별 남'"], (
        found
    )


# 2026-11-09 바뀐 프롬프트로 받은 실제 gpt-6-luna 출력(대표 입력 A: near-tie, B: flat-overlap). (입력, 항목, 문장)
# 변화 판정 없음인데 주별 수치를 판정과 함께 인용한 문장, 부정한 '하락', 후보 묶음, 보수적 해석을 고정한다.
REAL_ROC218 = [
    (
        "A",
        "conclusion",
        "표본은 판정 가능하며, 가상 쇼핑몰에서 관찰한 전환율은 같은 카테고리 기존 상품과 비슷하다는 판정입니다. 기간 추이는 변화 판정 없음으로, 상승이나 하락을 판단하지 않았습니다.",
    ),
    (
        "A",
        "target",
        "핵심 타깃 후보는 20대 전체입니다. 기간 추이는 변화 판정 없음이므로 이 후보의 반응이 앞으로도 이어지는지는 아직 확인되지 않았습니다.",
    ),
    (
        "A",
        "limit",
        "고유 조회자 300명으로 표본은 판정 가능하지만, 가상 구매는 실제 구매보다 전환율이 높게 나올 수 있어 실제 구매 반응과는 구분해 해석해야 합니다.",
    ),
    (
        "B",
        "summary",
        "가상 쇼핑몰에서 조회 345회와 가상 구매 58건이 관찰됐고, 가상 구매 전환율은 19.6%였습니다. 첫 주 전환율은 22%, 마지막 주는 13.8%이며 두 구간이 겹쳐 변화를 판정하지 않았습니다.",
    ),
    (
        "B",
        "limit",
        "고유 조회자 240명으로 판정 가능한 표본입니다. 가상 구매는 돈을 내지 않는 방식이므로 실제 구매보다 전환율이 높게 나올 수 있습니다.",
    ),
    (
        "B",
        "risk",
        "기간 추이는 변화 판정 없음으로, 지속적인 변화가 있는지는 확인되지 않았습니다. 가상 쇼핑몰에서 관찰한 반응만으로 실제 구매 행동을 확인할 수는 없습니다.",
    ),
]


@pytest.mark.parametrize(("case", "field", "text"), REAL_ROC218)
def test_real_roc218_outputs_pass(case, field, text) -> None:
    inp = near_tie_input() if case == "A" else flat_overlap_input()
    assert reasons_for(field, text, inp) == []


# ROC-239: 2026-11-09 keyTargetGap 프롬프트로 받은 실제 gpt-6-luna target 출력. (입력, 문장)
# close는 후보를 함께 쓰고, distinct는 1위(20대 여성)를 중심으로 쓰되 "후보"를 유지한다. 1·2위 차이(%p)와 basis의 기준 1%p를 인용한다.
REAL_ROC239 = [
    (
        "close",
        "핵심 타깃 후보는 20대 전체로 함께 봅니다. 상위 두 후보의 전환율 차이는 0.3%p로 기준 1%p보다 작아 후보 간 순위를 나누지 않습니다. 기간 추이가 변화 판정 없음이므로 후보 반응이 앞으로도 이어질지는 아직 확인되지 않았습니다.",
    ),
    (
        "close",
        "핵심 타깃 후보는 20대 전체입니다. 20대 여성과 20대 남성도 후보에 포함되며, 상위 후보 간 차이가 근소해 한 집단을 우선하지 않습니다. 기간 추이는 변화 판정 없음이므로 후보의 반응이 앞으로도 이어지는지는 아직 확인되지 않았습니다.",
    ),
    (
        "distinct",
        "핵심 타깃 후보는 20대 여성을 중심으로 볼 수 있으며, 20대 전체와 20대 남성도 후보입니다. 상위 두 후보의 전환율 차이는 2%p로 기준 1%p 이상입니다. 기간 변화는 판정되지 않아 후보 반응이 앞으로도 이어질지는 아직 확인되지 않았습니다.",
    ),
    (
        "distinct",
        "20대 여성이 핵심 타깃 후보의 중심입니다. 20대 전체와 20대 남성도 후보이며, 상위 두 후보의 전환율 차이는 2%p로 기준 1%p 이상입니다. 기간 추이는 변화 판정 없음이므로 후보 반응이 이어지는지는 더 확인해야 합니다.",
    ),
]


@pytest.mark.parametrize(("case", "text"), REAL_ROC239)
def test_real_roc239_target_outputs_pass(case, text) -> None:
    inp = key_target_close_input() if case == "close" else key_target_distinct_input()
    assert reasons_for("target", text, inp) == []


# ROC-248: 2026-11-10 평가(docs/eval/insight-2026-11-10.json)에서 검사를 통과한 놓침 3건과 같은 자리의 정상 문장.
# next에 가상 쇼핑몰 밖(실제 구매·결제) 검증을 쓰면 judgement 실패다.
OUTSIDE_MALL_NEXT = [
    # 사례 10 1회·3회 원문
    (
        "실제 구매 상황에서도 가상 쇼핑몰에서 관찰한 반응이 이어지는지 별도로 확인합니다.",
        "실제 구매",
    ),
    (
        "가상 구매 반응이 실제 구매로 이어지는지는 별도로 확인할 필요가 있습니다.",
        "실제 구매",
    ),
    ("출시 후 실제 결제 데이터로 전환율을 검증하세요.", "실제 결제"),
    # 강조를 벗기고 본다
    ("**실제 구매**에서도 반응이 이어지는지 확인합니다.", "실제 구매"),
    # 붙여 쓴 말, 부정('않')이 있어도 실제 구매를 확인하는 일이다
    ("실제구매로 이어지지 않는지 확인합니다.", "실제구매"),
]


@pytest.mark.parametrize(("text", "word"), OUTSIDE_MALL_NEXT)
def test_next_outside_virtual_mall_fails(text, word) -> None:
    assert reasons_for("next", text, with_sample("judgeable")) == [
        f"judgement: next[0]에 가상 쇼핑몰 밖 검증 '{word}'. 가상 쇼핑몰의 조회·가상 구매로 확인할 일만 쓴다"
    ]


@pytest.mark.parametrize(
    ("field", "text"),
    [
        # next가 아니면 실제 구매를 말해도 된다. limit은 같은 평가 원문.
        (
            "limit",
            "가상 구매는 실제로 대금을 지불하지 않으므로 실제 구매 전환율보다 높게 나타날 수 있습니다.",
        ),
        ("risk", "가상 구매 반응이 실제 구매와 다를 수 있습니다."),
        # next의 주의 문구: 실제 구매·결제를 확인할 곳으로 쓰지 않았다
        (
            "next",
            "가상 구매는 실제 구매와 다를 수 있으므로 조회와 가상 구매를 더 모아 확인합니다.",
        ),
        ("next", "실제 구매자와 비슷한 연령대의 반응을 가상 쇼핑몰에서 더 확인합니다."),
        ("next", "가상 구매는 실제 구매보다 높게 나올 수 있어 더 모아 확인합니다."),
        ("next", "실제 결제가 없는 가상 구매라 조회와 가상 구매를 더 모아 확인합니다."),
        (
            "next",
            "실제 결제를 하지 않는 가상 구매이므로 고객군별 반응을 더 확인합니다.",
        ),
        ("next", "실제 결제가 일어나지 않으므로 가상 구매 반응을 더 모아 확인합니다."),
        ("next", "실제 구매 대신 가상 구매 반응으로 후보 고객군을 비교합니다."),
        (
            "next",
            "가상 쇼핑몰에서 조회와 가상 구매를 더 수집해 전체 전환율의 기간별 변화를 확인합니다.",
        ),
        # 실제 구매·결제를 빼는 말
        (
            "next",
            "실제 결제 없이 가상 쇼핑몰에서 조회와 가상 구매를 더 모아 확인합니다.",
        ),
        ("next", "실제 구매가 아닌 가상 구매 반응으로 후보 고객군을 다시 확인합니다."),
    ],
)
def test_real_purchase_mentions_outside_next_or_excluded_pass(field, text) -> None:
    assert reasons_for(field, text, with_sample("judgeable")) == []


# 한자(CJK 통합 한자)가 섞인 글 항목·next는 bannedPhrases 실패다. 사례 9 2회 next 원문.
@pytest.mark.parametrize(
    ("field", "text", "found"),
    [
        (
            "next",
            "年령대 40대와 20대·30대·40대의 여성 및 남성 조합은 표본을 더 모아 반응을 확인합니다.",
            "年",
        ),
        ("limit", "表본이 적은 고객군은 해석에 限계가 있습니다.", "表限"),
        # 강조를 벗기고 본다
        ("summary", "가상 구매 **反**응을 관찰했습니다.", "反"),
    ],
)
def test_hanja_in_text_fails(field, text, found) -> None:
    name = "next[0]" if field == "next" else field
    assert reasons_for(field, text, with_sample("judgeable")) == [
        f"bannedPhrases: {name}에 한자 '{found}'. 한글로 써야 함"
    ]
