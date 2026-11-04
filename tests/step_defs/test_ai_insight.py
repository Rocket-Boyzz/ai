"""ai-insight.feature 연결 코드. 준비(집계 입력·인사이트 응답)와 확인만 하고, 검사 규칙은 app/tools/validate_insight.py에 있다."""

import copy
import json

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from app.tools.validate_insight import validate_insight

scenarios("../features/ai-insight.feature")

# 소표본 기준(명세 3절 smallSampleRule). 30명은 설정값이다.
SMALL_SAMPLE_MIN_VIEWERS = 30

# 문장 속 수치는 배경 집계(고유 조회자 100, 고유 가상 구매자 15, 전환율 15%)와 소표본 기준 30명만 쓴다.
VALID_INSIGHT = {
    "conclusion": "판정 가능한 표본으로, 같은 카테고리와 비슷한 반응입니다.",
    "summary": "고유 조회자 100명 중 15명이 가상 구매했습니다.",
    "evidence": [{"metric": "고유 조회자 수", "value": 100}],
    "target": "서버 판정에 핵심 타깃 후보가 없어 핵심 타깃을 정하기 어렵습니다.",
    "improve": "카테고리 대비 반응이 낮지 않아 가격을 먼저 점검할 근거는 없습니다.",
    "limit": "고유 조회자 30명 미만 고객군은 해석에 한계가 있습니다.",
    "risk": "고객군별 반응 차이는 아직 확인되지 않았습니다.",
    "next": ["고객군별 표본을 더 모아 전환율을 다시 확인합니다."],
}
# "가상 구매 전환율 15%"처럼 문장에 쓰인 지표 이름 → 집계 지표 이름
METRIC_NAMES = {"가상 구매 전환율": "가상 구매 전환율(%)"}


def to_number(text: str) -> int | float:
    """표의 값(15, 15.0, 1,000)을 LLM이 JSON에 쓸 숫자로 바꾼다. 15.0은 float로 남겨 표기 차이를 그대로 둔다."""
    text = text.replace(",", "")
    return float(text) if "." in text else int(text)


@pytest.fixture
def insight() -> dict:
    return copy.deepcopy(VALID_INSIGHT)


@given("상품 A의 집계 결과가 다음과 같고", target_fixture="agent_input")
def agent_input(datatable) -> dict:
    header, *rows = datatable
    assert header == ["지표", "값"]
    return {
        "smallSampleRule": f"고유 조회자 {SMALL_SAMPLE_MIN_VIEWERS}명 미만",
        "metrics": {name: to_number(value) for name, value in rows},
        "smallSampleGroups": [],
        "keyTargetGroups": [],
        "judgements": [],
    }


@given(parsers.parse("집계 지표 {metric}의 값이 {value}이고"))
def set_metric(agent_input: dict, metric: str, value: str) -> None:
    agent_input["metrics"][metric] = to_number(value)


@given(parsers.parse('서버 판정 근거에 "{basis}"가 있고'))
def add_basis(agent_input: dict, basis: str) -> None:
    agent_input["judgements"].append(
        {
            "key": "trend",
            "label": "기간 추이",
            "judgement": {"code": "rising", "tone": "positive", "label": "상승"},
            "basis": basis,
        }
    )


@given(parsers.parse("생성된 인사이트의 {name} 항목이 비어 있고"))
def empty_field(insight: dict, name: str) -> None:
    insight[name] = [] if isinstance(insight[name], list) else ""


@given("생성된 인사이트의 8개 항목이 모두 채워져 있고")
def all_fields_filled(insight: dict) -> None:
    assert all(insight[name] for name in VALID_INSIGHT)


@given(parsers.parse("근거 지표에 {metric} {value:d}%가 있고"))
def evidence_percent(insight: dict, metric: str, value: int) -> None:
    insight["evidence"] = [{"metric": METRIC_NAMES[metric], "value": value}]


@given(
    parsers.re(
        r"생성된 인사이트가 근거 지표로 (?P<metric>.+) (?P<value>[\d.,]+)을 인용하고"
    )
)
def cite_evidence(insight: dict, metric: str, value: str) -> None:
    insight["evidence"] = [{"metric": metric, "value": to_number(value)}]


@given(parsers.parse('생성된 인사이트의 {name} 항목에 "{sentence}"이 있고'))
def set_sentence(insight: dict, name: str, sentence: str) -> None:
    insight[name] = [sentence] if isinstance(insight[name], list) else sentence


@given(
    parsers.parse("30대 여성 고객군의 고유 조회자가 {viewers:d}명이고"),
    target_fixture="small_group_viewers",
)
def set_30s_female_group(agent_input: dict, viewers: int) -> int:
    """30명 미만이면 입력의 소표본 고객군 목록에 넣는다(backend가 소표본 고객군을 정하는 기준)."""
    group = "연령대·성별 30대·여"
    agent_input["metrics"][f"{group} 고유 조회자 수"] = viewers
    if viewers < SMALL_SAMPLE_MIN_VIEWERS:
        agent_input["smallSampleGroups"].append(group)
    return viewers


@given("생성된 인사이트가 30대 여성을 핵심 타깃으로 결론 내리고")
def conclude_30s_female_target(insight: dict) -> None:
    insight["conclusion"] = "30대 여성이 핵심 타깃입니다."
    insight["target"] = "30대 여성을 핵심 타깃으로 정합니다."


@given("생성된 인사이트가 30대 여성을 limit 항목에서 표본이 적다고만 언급하고")
def mention_30s_female_in_limit(insight: dict) -> None:
    insight["limit"] = "30대 여성 고객군은 표본이 적어 해석에 한계가 있습니다."


@when("인사이트 검증을 실행하면", target_fixture="validation")
def run_validation(insight: dict, agent_input: dict):
    return validate_insight(json.dumps(insight, ensure_ascii=False), agent_input)


@then(parsers.parse("{check} 검사 결과는 {result}다"))
def check_result(validation, check: str, result: str) -> None:
    expected = {"통과": "pass", "실패": "fail"}[result]
    assert validation.checks.get(check) == expected, validation.reasons
