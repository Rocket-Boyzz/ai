"""고객군 이름 찾기와 에이전트 입력에서 고객군 목록 읽기. 소표본(smallSample)·판정 일치(judgement) 검사가 함께 쓴다.

입력 필드 이름은 이 모듈 맨 위 상수에만 적는다. ROC-94에서 입력이 smallSampleGroups·keyTargetGroups·metrics로 바뀌면 여기만 고친다.

문장에서 고객군을 찾는 규칙(find_groups)
- 고객군 이름은 '연령대 40대', '성별 여', '연령대·성별 20대·여'처럼 차원 이름과 그룹 라벨로 이뤄진다. NFC로 정규화한 문장에서 찾는다.
- 연령대·성별 고객군: 나이 토큰(30대)과 성별 표현(여성·여자·여)이 붙어 있을 때. 사이에는 공백·'·'·','만 허용하고 순서가 반대(여성 30대)여도 찾는다.
- 연령대 고객군: 나이 토큰. 앞이 숫자면(130대) 아니다. 라벨의 '50대+'는 '50대'로 본다.
- 성별 고객군: 여성·여자(남성·남자), 또는 '성별 여' 표기.
- 긴 이름(연령대·성별)부터 찾고, 찾은 글자는 가린 뒤 다음 이름을 찾는다. '20대 여성'은 연령대·성별 20대·여 하나로만 센다.
- 한계: '20~30대'의 20은 나이 토큰으로 못 찾는다(30대만 찾는다).
"""

import re
import unicodedata

from app.tools.metrics import SEGMENT_DIMENSIONS, UNIQUE_VIEWERS

# 에이전트 입력 필드 이름
METRICS_KEY = "지표"
SMALL_SAMPLE_GROUPS_KEY = "소표본 고객군"
KEY_TARGET_CANDIDATES_KEY = "핵심 타깃 후보"

# 긴 차원 이름부터 맞춘다('연령대·성별'이 '연령대'로 먼저 읽히지 않게).
DIMENSION_NAMES = sorted(SEGMENT_DIMENSIONS.values(), key=len, reverse=True)
AGE_TOKEN = re.compile(r"\d+대")
# 가린 글자. 숫자도 한글도 공백도 아니라 앞뒤 규칙에 걸리지 않는다.
MASK = "\x00"
SEPARATORS = r"[\s·,]*"


def small_sample_groups(agent_input: dict) -> list[str]:
    return list(agent_input.get(SMALL_SAMPLE_GROUPS_KEY, []))


def key_target_candidates(agent_input: dict) -> list[str]:
    return list(agent_input.get(KEY_TARGET_CANDIDATES_KEY, []))


def known_groups(agent_input: dict) -> list[str]:
    """입력에 나온 모든 고객군 이름. 지표 이름('연령대 20대 고유 조회자 수')에서 뽑고, 소표본·후보 목록을 더한다."""
    names: list[str] = []
    suffix = f" {UNIQUE_VIEWERS}"
    for metric in agent_input.get(METRICS_KEY, {}):
        if metric.endswith(suffix) and split_group(metric.removesuffix(suffix)):
            names.append(metric.removesuffix(suffix))
    names += small_sample_groups(agent_input) + key_target_candidates(agent_input)
    return list(dict.fromkeys(names))


def metric_group(metric: str, groups: list[str]) -> str | None:
    """지표 이름이 어느 고객군의 지표인지. 이름이 '{고객군 이름} '으로 시작하면 그 고객군이다."""
    return next((g for g in groups if metric.startswith(f"{g} ")), None)


def split_group(name: str) -> tuple[str, str] | None:
    """'연령대·성별 20대·여' → ('연령대·성별', '20대·여'). 차원 이름이 없으면 None."""
    for dimension in DIMENSION_NAMES:
        if name.startswith(f"{dimension} "):
            return dimension, name[len(dimension) + 1 :]
    return None


def gender_pattern(gender: str, with_notation: bool) -> str:
    """성별 표현. 여(남)는 뒤에 한글이 오면(여러·남은) 아니다. 성별 고객군은 여성·여자와 '성별 여' 표기만 본다."""
    if with_notation:
        return rf"(?:{gender}성|{gender}자|성별\s*{gender}(?![가-힣]))"
    return rf"(?:{gender}성|{gender}자|{gender}(?![가-힣]))"


def group_pattern(name: str) -> tuple[int, re.Pattern[str]] | None:
    """(찾는 순서, 패턴). 연령대·성별(0) → 연령대(1) → 성별(2)."""
    parts = split_group(name)
    if parts is None:
        return None
    label = parts[1]
    age = AGE_TOKEN.search(label)
    gender = "여" if "여" in label else "남" if "남" in label else None
    if age and gender:
        a, g = rf"(?<!\d){age.group()}", gender_pattern(gender, False)
        return 0, re.compile(rf"{a}{SEPARATORS}{g}|{g}{SEPARATORS}{a}")
    if age:
        return 1, re.compile(rf"(?<!\d){age.group()}")
    if gender:
        return 2, re.compile(gender_pattern(gender, True))
    return None


def find_groups(text: str, names: list[str]) -> list[str]:
    """문장에 나온 고객군 이름을 names 순서로 돌려준다. 규칙은 모듈 설명 참고."""
    masked = unicodedata.normalize("NFC", text)
    ordered = sorted(names, key=lambda n: (group_pattern(n) or (9, None))[0])
    hits: set[str] = set()
    for name in ordered:
        found = group_pattern(name)
        if found is None:
            continue
        spans = [m.span() for m in found[1].finditer(masked)]
        if spans:
            hits.add(name)
            for start, end in spans:
                masked = masked[:start] + MASK * (end - start) + masked[end:]
    return [name for name in names if name in hits]
