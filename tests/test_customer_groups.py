"""ROC-95: 문장에서 고객군 찾기(find_groups)와 입력에서 고객군 목록 읽기."""

import copy
import unicodedata

import pytest

from app.tools.customer_groups import find_groups, known_groups
from app.tools.metrics import to_agent_input, to_key_target_candidates
from app.tools.sample_metrics import SAMPLE_METRICS

BOTH = "연령대·성별 30대·여"
AGE = "연령대 30대"
FEMALE = "성별 여"
MALE = "성별 남"
ALL = [AGE, "연령대 40대", FEMALE, MALE, BOTH, "연령대·성별 30대·남", "연령대 50대+"]


@pytest.mark.parametrize(
    "sentence",
    [
        "30대 여성",
        "30대·여",
        "30대 여",
        "30대 여자",
        "30대 여성이",
        "30대, 여성",
        "30대여성",
    ],
)
def test_attached_age_and_gender_is_the_age_gender_group(sentence) -> None:
    assert find_groups(f"{sentence} 고객군입니다", ALL) == [BOTH]


def test_reversed_order_is_found() -> None:
    assert find_groups("여성 30대가 많습니다", ALL) == [BOTH]


def test_age_only_and_gender_only() -> None:
    assert find_groups("40대는 표본이 적습니다", ALL) == ["연령대 40대"]
    assert find_groups("여성 고객군과 남자 고객군", ALL) == [FEMALE, MALE]
    assert find_groups("성별 여 고객군", ALL) == [FEMALE]


def test_age_label_with_plus_is_found_as_age_token() -> None:
    assert find_groups("50대 이상", ALL) == ["연령대 50대+"]


def test_found_text_is_masked_so_it_is_not_counted_twice() -> None:
    # 30대 여성은 연령대·성별 하나로만 센다. 연령대 30대·성별 여로 다시 세지 않는다.
    assert find_groups("30대 여성은 표본이 적습니다", ALL) == [BOTH]
    # 따로 나온 30대와 여성은 각각 센다.
    assert find_groups("30대 전체와 여성 전체를 비교합니다", ALL) == [AGE, FEMALE]


@pytest.mark.parametrize(
    "sentence",
    ["여러 고객군", "130대", "230대 여", "남은 기간", "3대 기업"],
)
def test_no_false_positives(sentence) -> None:
    assert find_groups(sentence, ALL) == []


def test_age_followed_by_hangul_gender_prefix_is_age_only() -> None:
    # 30대 여러분의 여는 성별 표현이 아니다. 30대만 찾는다.
    assert find_groups("30대 여러분", ALL) == [AGE]


def test_range_first_age_is_a_known_limit() -> None:
    # 20~30대의 20은 못 찾고 30대만 찾는다(문서에 적은 한계).
    names = ["연령대 20대", AGE]
    assert find_groups("20~30대", names) == [AGE]


def test_sentence_is_nfc_normalized() -> None:
    assert find_groups(unicodedata.normalize("NFD", "30대 여성"), ALL) == [BOTH]


def test_known_groups_come_from_metric_names_and_lists() -> None:
    groups = known_groups(to_agent_input(SAMPLE_METRICS))
    assert "연령대 20대" in groups
    assert "성별 여" in groups
    assert "연령대·성별 20대·여" in groups
    # 기간 지표와 비교 지표는 고객군이 아니다.
    assert not any(g.startswith(("2026", "같은 카테고리")) for g in groups)


def test_key_target_candidates_get_prefix_from_segment_dimension() -> None:
    raw = copy.deepcopy(SAMPLE_METRICS)
    raw["keyTargetGroups"] = ["20대", "여", "20대·여", "없는그룹"]
    assert to_key_target_candidates(raw) == [
        "연령대 20대",
        "성별 여",
        "연령대·성별 20대·여",
    ]
    assert to_agent_input(raw)["핵심 타깃 후보"] == to_key_target_candidates(raw)


def test_sample_metrics_have_no_key_target_candidates() -> None:
    assert to_agent_input(SAMPLE_METRICS)["핵심 타깃 후보"] == []
