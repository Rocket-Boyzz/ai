"""고객군 이름 찾기와 에이전트 입력에서 고객군 목록 읽기. 소표본(smallSample)·판정 일치(judgement) 검사가 함께 쓴다.

입력 필드 이름(명세 docs/api/insight-input.md 3절)은 이 모듈 맨 위 상수에만 적는다.

문장에서 고객군을 찾는 규칙(find_groups)
- 고객군 이름은 '연령대 40대', '성별 여', '연령대·성별 20대·여'처럼 차원 이름과 그룹 라벨로 이뤄진다. NFC로 정규화한 문장에서 찾는다.
- 입력에 없는 고객군도 찾는다(판정에 없는 타깃을 잡으려고). 이름은 입력의 고객군 라벨과 맞으면 그 이름
  (예: '50대' → '연령대 50대+'), 없으면 같은 앞말 규칙으로 만든다('연령대 40대').
- 연령대·성별 고객군: 나이 토큰(30대)과 성별 표현(여성·여자·여)이 붙어 있을 때. 사이에는 공백·'·'·','·괄호만 허용하고
  순서가 반대(여성 30대)여도 찾는다. 예: '30대 여성', '30대·여', '20대(여성)'.
- 연령대 고객군: 10 단위 나이 토큰(10대·20대…). 앞이 숫자면(130대) 아니다. 입력에 위가 열린 구간('50대+')이 있으면
  그보다 높은 나이(60대·70대)는 그 구간으로 본다. '60대 여성'은 '연령대·성별 50대+·여'다.
- 성별 고객군: 여성·여자(남성·남자), 또는 '성별 여' 표기. '여성용', '여자친구'는 아니다.
- 연령대·성별, 연령대, 성별 순서로 찾고, 찾은 글자는 가린 뒤 다음을 찾는다. '20대 여성'은 연령대·성별 20대·여 하나로만 센다.
- 한계
  - '20~30대'의 20은 나이 토큰으로 못 찾는다(30대만 찾는다).
  - '20 대 여성'처럼 숫자와 '대' 사이가 떨어진 표기는 나이 토큰으로 못 찾는다.
  - '20대와 30대 여성'처럼 나열하면 '30대 여성'만 연령대·성별로 묶고 20대는 연령대로 따로 센다. 어느 쪽이 묶였는지는 판단하지 않는다.
  - 입력에 없는 고객군은 소표본 목록에 없으므로 소표본 검사에서는 소표본으로 치지 않는다.
"""

import re
import unicodedata

# 에이전트 입력 필드 이름
METRICS_KEY = "metrics"
SMALL_SAMPLE_GROUPS_KEY = "smallSampleGroups"
KEY_TARGET_CANDIDATES_KEY = "keyTargetGroups"

# 고객군 이름 앞말(명세 4절 이름 규칙). 지표 이름 {앞말} {지표}의 앞말 차원이다.
SEGMENT_DIMENSIONS = {
    "ageGroup": "연령대",
    "gender": "성별",
    "ageGroupGender": "연령대·성별",
}
UNIQUE_VIEWERS = "고유 조회자 수"

# 긴 차원 이름부터 맞춘다('연령대·성별'이 '연령대'로 먼저 읽히지 않게).
DIMENSION_NAMES = sorted(SEGMENT_DIMENSIONS.values(), key=len, reverse=True)
AGE_TOKEN = re.compile(r"\d+대")
# 나이 표기 패턴. 실제 연령대 구간은 10대·20대·30대·40대·50대+ 5개다(ADR-027).
# 60대~90대는 입력에 위가 열린 구간(50대+)이 있으면 그 구간으로 본다(find_groups).
# 10 단위만 보는 것은 '3대 기업' 같은 말을 거르기 위해서다. 앞이 숫자면(130대) 나이 토큰이 아니다.
AGE = r"(?<!\d)[1-9]0대"
# 위가 열린 구간 라벨: '50대+', '50대 이상'
OPEN_AGE = re.compile(r"(\d+)대\s*(?:\+|이상)")
SEPARATORS = r"[\s·,()]*"
# 가린 글자. 숫자도 한글도 공백도 아니라 앞뒤 규칙에 걸리지 않는다.
MASK = "\x00"
AGE_RE = re.compile(AGE)
GENDERS = ("여", "남")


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


def group_key(name: str) -> tuple[str | None, str | None] | None:
    """고객군 이름의 (나이 토큰, 성별). '연령대 50대+' → ('50대', None)."""
    parts = split_group(name)
    if parts is None:
        return None
    age = AGE_TOKEN.search(parts[1])
    gender = "여" if "여" in parts[1] else "남" if "남" in parts[1] else None
    return (age.group() if age else None, gender) if age or gender else None


def gender_pattern(gender: str, with_notation: bool) -> str:
    """성별 표현. 여(남)는 뒤에 한글이 오면(여러·남은) 아니다. 여성용·여자친구도 아니다.

    성별 고객군은 여성·여자와 '성별 여' 표기만 본다.
    """
    words = rf"{gender}성(?!용|친구)|{gender}자(?!용|친구)"
    if with_notation:
        return rf"(?:{words}|성별\s*{gender}(?![가-힣]))"
    return rf"(?:{words}|{gender}(?![가-힣]))"


def open_age(name: str) -> int | None:
    """'연령대 50대+'·'연령대·성별 50대+·여'처럼 위가 열린 구간이면 아래 끝 나이(50). 아니면 None."""
    parts = split_group(name)
    match = OPEN_AGE.search(parts[1]) if parts else None
    return int(match.group(1)) if match else None


def find_groups(text: str, names: list[str]) -> list[str]:
    """문장에 나온 고객군 이름을 나온 순서로 돌려준다. names는 입력의 고객군 이름이고, 규칙은 모듈 설명 참고."""
    known = {}
    # (아래 끝 나이, 성별) → 위가 열린 구간 이름. 60대는 '50대+'에 들어간다.
    open_ranges: dict[tuple[int, str | None], str] = {}
    for name in names:
        if (key := group_key(name)) is not None:
            known.setdefault(key, name)
            if (lower := open_age(name)) is not None:
                open_ranges.setdefault((lower, key[1]), name)

    def resolve(key: tuple[str | None, str | None]) -> str | None:
        if key in known:
            return known[key]
        age, gender = key
        if age is None:
            return None
        years = int(age.removesuffix("대"))
        covering = [
            (lower, name)
            for (lower, g), name in open_ranges.items()
            if g == gender and lower <= years
        ]
        return max(covering)[1] if covering else None

    masked = unicodedata.normalize("NFC", text)
    found: list[tuple[int, str]] = []

    def scan(pattern: str, key_of, make_name) -> None:
        nonlocal masked
        for match in list(re.finditer(pattern, masked)):
            key = key_of(match.group())
            found.append((match.start(), resolve(key) or make_name(key)))
            start, end = match.span()
            masked = masked[:start] + MASK * (end - start) + masked[end:]

    for gender in GENDERS:
        word = gender_pattern(gender, False)
        scan(
            rf"{AGE}{SEPARATORS}{word}|{word}{SEPARATORS}{AGE}",
            lambda s, g=gender: (AGE_RE.search(s).group(), g),
            lambda k: f"연령대·성별 {k[0]}·{k[1]}",
        )
    scan(
        AGE,
        lambda s: (s, None),
        lambda k: f"연령대 {k[0]}",
    )
    for gender in GENDERS:
        scan(
            gender_pattern(gender, True),
            lambda s, g=gender: (None, g),
            lambda k: f"성별 {k[1]}",
        )
    return list(dict.fromkeys(name for _, name in sorted(found)))
