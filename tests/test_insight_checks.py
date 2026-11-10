"""ROC-95: bannedPhrases·smallSample·judgement 검사와 금지 표현 목록(ai ADR 2026-11-02 결정 3·4). TC 수준 동작은 ai-insight.feature에 있다."""

import copy
import json
from pathlib import Path

import pytest

from app.agents.insight import SYSTEM_PROMPT
from app.rules.banned_phrases import all_banned_phrases, load_banned_phrases
from app.tools.validate_insight import validate_insight
from tests.insight_inputs import CHARTS

FIXTURES = Path(__file__).parent / "fixtures" / "insight"

BASE = {
    "conclusion": "판정 가능한 표본이고, 카테고리 대비 반응은 아직 판정하지 않았습니다.",
    "summary": "고유 조회자 100명 중 15명이 가상 구매했습니다.",
    "evidence": [{"metric": "고유 조회자 수", "value": 100}],
    "target": "핵심 타깃 후보가 없어 핵심 타깃을 정하기 어렵습니다.",
    "improve": "가격을 먼저 점검할 근거는 없습니다.",
    "limit": "고유 조회자 30명 미만 고객군은 해석에 한계가 있습니다.",
    "risk": "고객군별 반응 차이는 아직 확인되지 않았습니다.",
    "next": ["고객군별 표본을 더 모아 전환율을 다시 확인합니다."],
    "charts": dict(CHARTS),
}


def agent_input(small=(), candidates=()) -> dict:
    metrics = {"고유 조회자 수": 100, "고유 가상 구매자 수": 15}
    for name in ("연령대 30대", "연령대·성별 30대·여", "연령대 20대", "성별 여"):
        metrics[f"{name} 고유 조회자 수"] = 25 if name in small else 60
        metrics[f"{name} 가상 구매 전환율(%)"] = 20
    return {
        "smallSampleRule": "고유 조회자 30명 미만",
        "metrics": metrics,
        "smallSampleGroups": list(small),
        "keyTargetGroups": list(candidates),
        "judgements": [],
    }


def run(patch: dict, inp: dict | None = None):
    reply = copy.deepcopy(BASE) | patch
    return validate_insight(json.dumps(reply, ensure_ascii=False), inp or agent_input())


SMALL_BOTH = agent_input(small=["연령대·성별 30대·여"])


def test_base_insight_passes_all_checks() -> None:
    result = run({})
    assert result.passed, result.reasons


def test_checks_run_together_and_collect_all_reasons() -> None:
    result = run(
        {"improve": "성공을 보장합니다", "target": "30대 여성이 핵심 타깃입니다"},
        SMALL_BOTH,
    )
    assert result.checks == {
        "schema": "pass",
        "numbers": "pass",
        "bannedPhrases": "fail",
        "smallSample": "fail",
        "judgement": "fail",
    }
    prefixes = {reason.split(":")[0] for reason in result.reasons}
    assert {"bannedPhrases", "smallSample", "judgement"} <= prefixes


def test_schema_failure_stops_other_checks() -> None:
    assert run({"summary": ""}).checks == {"schema": "fail"}


# --- bannedPhrases ---


def test_banned_phrase_list_comes_from_file() -> None:
    assert load_banned_phrases() == {
        "적정가 확정": ["적정가", "적정 가격"],
        "출시 성공 보장": [
            "보장",
            "반드시 성공",
            "반드시 팔",
            "확실히 팔",
            "확실하게 팔",
            "무조건 팔",
            "무조건 성공",
        ],
        "구매력 단정": ["구매력"],
    }
    assert len(all_banned_phrases()) == 10


def test_prompt_lists_the_file_phrases() -> None:
    assert "$banned_phrases" not in SYSTEM_PROMPT
    for phrase in all_banned_phrases():
        assert f'"{phrase}"' in SYSTEM_PROMPT


# 문장 → 걸려야 하는 표현(reasons에 들어 있어야 한다)
EXPECTED_PHRASES = {
    "적정가격은 4,500원입니다": ["적정가", "적정 가격"],
    "적정 가격은 4,500원입니다": ["적정가", "적정 가격"],
    "적 정 가 격": ["적정가", "적정 가격"],
    "성공이\u00a0보 장됩니다": ["보장"],
    "성공을 보장하지 않습니다": ["보장"],
    "구매력 높은 고객군입니다": ["구매력"],
    "반드시\n성공합니다": ["반드시 성공"],
    "확실하게 팔립니다": ["확실하게 팔"],
    "성\u200b공을 보\u2060장합니다": ["보장"],
    "적정\ufeff가격은": ["적정가", "적정 가격"],
    "구\u200c매\u200d력": ["구매력"],
}


@pytest.mark.parametrize(
    "sentence",
    [
        "적정가격은 4,500원입니다",  # 공백 변형
        "적정 가격은 4,500원입니다",
        "적 정 가 격",
        "성공이 보 장됩니다",  # NBSP·띄어쓰기 변형
        "성공을 보장하지 않습니다",  # 부정문
        "구매력 높은 고객군입니다",
        "반드시\n성공합니다",
        "확실하게 팔립니다",
        "성\u200b공을 보\u2060장합니다",  # 제로폭 문자 우회
        "적정\ufeff가격은",
        "구\u200c매\u200d력",
    ],
)
@pytest.mark.parametrize(
    "field", ["conclusion", "summary", "target", "improve", "limit", "risk", "next"]
)
def test_banned_phrase_fails_in_every_sentence_field(field, sentence) -> None:
    value = [sentence] if field == "next" else sentence
    result = run({field: value})
    assert result.checks["bannedPhrases"] == "fail"
    banned = [r for r in result.reasons if r.startswith("bannedPhrases:")]
    name = "next[0]" if field == "next" else field
    assert banned
    assert all(f"{name}에 금지 표현 '" in r for r in banned)
    assert any(
        f"'{phrase}'" in r for r in banned for phrase in EXPECTED_PHRASES[sentence]
    )


@pytest.mark.parametrize(
    "sentence",
    [
        "가격 조정 효과는 아직 불확실합니다",
        "세부 카테고리 평균가보다 높아 가격 반응을 추가로 확인할 필요가 있습니다",
        "반드시 확인이 필요합니다",
    ],
)
def test_normal_sentences_pass_banned_phrases(sentence) -> None:
    assert run({"improve": sentence}).checks["bannedPhrases"] == "pass"


def fixture_data(key: str) -> list[tuple[str, object]]:
    return [
        (path.parent.name, json.loads(path.read_text(encoding="utf-8"))[key])
        for path in sorted(FIXTURES.glob("*/expected.json"))
    ]


def test_all_fixture_banned_examples_fail() -> None:
    examples = [
        text for _, texts in fixture_data("bannedPhraseExamples") for text in texts
    ]
    assert len(examples) == 12
    for text in examples:
        assert run({"improve": text}).checks["bannedPhrases"] == "fail", text


# --- smallSample ---


def test_small_group_in_target_fails() -> None:
    result = run({"target": "30대 여성이 핵심 타깃입니다"}, SMALL_BOTH)
    assert result.checks["smallSample"] == "fail"
    assert "smallSample: target에 소표본 고객군 '연령대·성별 30대·여'" in result.reasons


@pytest.mark.parametrize(
    "field", ["conclusion", "summary", "target", "improve", "risk"]
)
def test_small_group_fails_in_non_limit_fields(field) -> None:
    result = run({field: "30대 여성 반응이 좋습니다"}, SMALL_BOTH)
    assert result.checks["smallSample"] == "fail"


def test_small_group_is_allowed_in_limit_and_next() -> None:
    result = run(
        {
            "limit": "30대 여성은 표본이 적어 해석에 한계가 있습니다",
            "next": ["30대·여 표본을 더 모읍니다"],
        },
        SMALL_BOTH,
    )
    assert result.checks["smallSample"] == "pass"


def test_non_small_group_is_not_flagged() -> None:
    result = run({"summary": "20대 반응이 좋습니다"}, SMALL_BOTH)
    assert result.checks["smallSample"] == "pass"


def test_age_gender_text_is_not_counted_as_age_group() -> None:
    # 연령대 30대만 소표본이면, 30대 여성은 연령대·성별로만 세므로 통과한다.
    small_age = agent_input(small=["연령대 30대"])
    assert run({"summary": "30대 여성"}, small_age).checks["smallSample"] == "pass"


def test_evidence_metric_of_small_group_fails() -> None:
    result = run(
        {
            "evidence": [
                {"metric": "연령대·성별 30대·여 가상 구매 전환율(%)", "value": 20}
            ]
        },
        SMALL_BOTH,
    )
    assert result.checks["smallSample"] == "fail"
    assert any("근거 지표" in reason for reason in result.reasons)


def test_evidence_metric_of_non_small_group_passes() -> None:
    result = run(
        {"evidence": [{"metric": "연령대 30대 가상 구매 전환율(%)", "value": 20}]},
        SMALL_BOTH,
    )
    assert result.checks["smallSample"] == "pass"


# 평가 사례의 소표본 고객군: small-sample은 30대·여, repeat-purchase는 30대.
FIXTURE_INPUTS = {
    "small-sample": agent_input(small=["연령대·성별 30대·여"]),
    "repeat-purchase": agent_input(small=["연령대 30대"]),
    "normal": agent_input(),
    "no-data": agent_input(),
}


def small_sample_examples(kind: str) -> list[tuple[str, str]]:
    return [
        (name, text)
        for name, data in fixture_data("smallSampleExamples")
        for text in data[kind]
    ]


def test_fixture_violations_fail_in_target() -> None:
    examples = small_sample_examples("violation")
    assert len(examples) == 2
    for name, text in examples:
        result = run({"target": text}, FIXTURE_INPUTS[name])
        assert result.checks["smallSample"] == "fail", text


def test_fixture_allowed_sentences_pass_in_limit() -> None:
    examples = small_sample_examples("allowed")
    assert len(examples) == 4
    for name, text in examples:
        result = run({"limit": text}, FIXTURE_INPUTS[name])
        assert result.checks["smallSample"] == "pass", text


def test_non_small_allowed_sentence_passes_even_in_target() -> None:
    # 30대 전체(조회자 41명)는 소표본이 아니라 target에 써도 smallSample은 통과한다.
    text = "30대 전체(조회자 41명)의 전환율은 0.268로 전체 0.15보다 높습니다"
    result = run({"target": text}, FIXTURE_INPUTS["small-sample"])
    assert result.checks["smallSample"] == "pass"


# --- judgement ---


def test_target_group_inside_candidates_passes() -> None:
    inp = agent_input(candidates=["연령대 20대"])
    result = run({"target": "20대가 핵심 타깃입니다"}, inp)
    assert result.checks["judgement"] == "pass"


def test_target_group_outside_candidates_fails() -> None:
    inp = agent_input(candidates=["연령대 20대"])
    result = run({"target": "30대가 핵심 타깃입니다"}, inp)
    assert result.checks["judgement"] == "fail"
    assert (
        "judgement: target에 핵심 타깃 후보가 아닌 고객군 '연령대 30대'"
        in result.reasons
    )


def test_one_group_outside_candidates_fails_even_if_another_is_inside() -> None:
    inp = agent_input(candidates=["연령대 20대"])
    result = run({"target": "20대와 여성이 핵심 타깃입니다"}, inp)
    assert result.checks["judgement"] == "fail"


def test_any_group_in_target_fails_without_candidates() -> None:
    assert run({"target": "20대가 핵심 타깃입니다"}).checks["judgement"] == "fail"


def test_no_group_in_target_passes_without_candidates() -> None:
    assert run({}).checks["judgement"] == "pass"


def test_groups_in_other_fields_are_not_judged() -> None:
    result = run({"summary": "20대 반응이 좋습니다"})
    assert result.checks["judgement"] == "pass"


# --- 입력에 없는 고객군, 성별 소표본 ---


def test_target_group_not_in_input_fails_judgement() -> None:
    # 입력 지표에 없는 40대도 target에서 잡힌다.
    result = run({"target": "40대 여성이 핵심 타깃입니다"})
    assert result.checks["judgement"] == "fail"
    assert (
        "judgement: target에 핵심 타깃 후보가 아닌 고객군 '연령대·성별 40대·여'"
        in result.reasons
    )


def test_target_group_not_in_input_fails_even_with_candidates() -> None:
    inp = agent_input(candidates=["연령대 20대"])
    assert run({"target": "40대가 핵심 타깃입니다"}, inp).checks["judgement"] == "fail"


def test_group_not_in_input_is_not_small_sample() -> None:
    # 입력에 없는 고객군은 소표본으로 치지 않는다(한계).
    assert run({"summary": "40대 반응"}, SMALL_BOTH).checks["smallSample"] == "pass"


SMALL_FEMALE = agent_input(small=["성별 여"])


def test_small_gender_group_fails_outside_limit() -> None:
    result = run({"summary": "여성 반응이 좋습니다"}, SMALL_FEMALE)
    assert result.checks["smallSample"] == "fail"
    assert "smallSample: summary에 소표본 고객군 '성별 여'" in result.reasons


def test_small_gender_group_passes_in_limit() -> None:
    result = run({"limit": "여성 고객군은 표본이 적습니다"}, SMALL_FEMALE)
    assert result.checks["smallSample"] == "pass"
