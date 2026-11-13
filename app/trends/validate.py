"""트렌드 해석 검사(ADR 초안 2026-11-03 4절 그래프 6단계). LLM이 채운 칸(verdict·insights·strengths·weaknesses·actions)을 검사한다.

하나라도 실패하면 문제 목록을 붙여 LLM 칸만 다시 만든다. 검사는 다음 순서로 모두 본다(앞에서 실패해도 문제 목록을 모으려고 계속 본다).
- schema: JSON 형식과 칸 구조, 칸별 개수·글자 수, 근거 번호가 이번 사실 목록에 있는지, 근거가 비어 있지 않은지
- style: 모든 문장 "~니다."로 끝맺음(제목 제외), 영어 낱말·사실 번호 노출 금지(이번 요청의 요소·합성어·분야 이름에 든 영문은 허용)
- banned: 금지 낱말. 가격은 다음 단계에서 기업이 정하고 에이전트에는 가격 권한이 없다. 외부 관심도를 구매 지표로 단정하는
  "구매 확률"·"구매자 비율"·"구매력"도 막는다(ROC-253, 2026-11-10. "구매" 한 낱말은 "가상 구매"까지 막아 넣지 않는다)
- health: 건강·영양 표현은 `가설 확인` 칸 밖에서 금지(자료에 없고 식품 광고에서 문제가 될 수 있다)
- numbers: 문장 속 수치가 사실 목록에 있다(연령·주 표기 숫자는 제외)
- polarity: 강점 근거에 부정 사실 금지·긍정 사실 1개 이상, 약점 근거가 긍정 사실뿐이면 실패
- codes: 서버 코드마다 그 코드의 약점이 있고 그 코드의 근거 사실을 포함한다
- clauses: 절 단위 의미. 요소 하나만 있는 절의 추이 방향·클릭 적음·순위, 합성어 순위, 조합 판정과 반대인 표현
  (판정이 다른 조합이 한 절에 섞이거나, 요소 이름으로 합성어를 말하는 절은 해당 판정을 보지 않는다)
- 가설 확인도 '가상 쇼핑몰' 안에서 확인한다(schema)
검사로 못 잡는 것(자료에 없는 개념, 서비스 밖 방법, 상품명 상표 겹침, 한글 외래어)은 프롬프트와 사람 검토로 다룬다(미정).
한계: 월 검색 수와 클릭 지수 추이를 "노출 대비 클릭이 약하다"처럼 전환으로 엮는 해석은 검사하지 않고 프롬프트 규칙(14번)으로만
막는다("가상 구매 전환" 같은 정상 문장과 가르기 어려워 낱말 검사를 넣지 않았다). 2026-11-04 gpt-5-mini low 실험에서 요소 1개 입력
3번 중 2번 남았고, 모델 기본 생각 정도에서는 0/3이었다. 2026-11-05부터 기본은 gpt-6-luna 기본 생각 정도다(settings.py).
"""

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, ValidationError

from app.trends.factlist import LLM, NEGATIVE, POSITIVE, Analysis

# 금지 낱말(ADR 초안 4절 "검증"). 목록을 더 늘려 판단을 막지 않는다. 좋은 말만 나가는 문제는 유의할 점과 한계를
# 반드시 함께 쓰게 하는 것으로 푼다. 프롬프트도 이 목록을 그대로 넣어 쓴다(app/agents/trend.py).
# 예외로 "구매 확률"·"구매자 비율"·"구매력"을 더했다(ROC-253, 2026-11-10, TC-AIREG-007). 외부 관심도를 실제 구매 지표로
# 단정하는 표현이다. "구매" 한 낱말은 넣지 않는다. 서비스 안 "가상 구매" 반응까지 막힌다. 바꿔 쓴 표현은 이 목록이 못 잡는다.
BANNED_PHRASES = (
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
)
HEALTH_PHRASES = (
    "칼로리",
    "단백질",
    "고단백",
    "프로틴",
    "다이어트",
    "건강",
    "영양",
    "저당",
    "무설탕",
)
UP_WORDS = ("오르", "올랐", "올라", "상승", "증가", "늘", "오름")
DOWN_WORDS = ("내리", "내렸", "내려", "하락", "감소", "줄어", "줄었", "내림")
ACTION_KINDS = ("제안", "가상 쇼핑몰 확인", "가설 확인")
HYPOTHESIS = "가설 확인"
VIRTUAL_MALL = "가상 쇼핑몰"

# 칸별 개수·글자 수(ADR 초안 4절 표)
VERDICT_MAX = 80
TITLE_MAX = 30
BODY_MAX = 220
LINE_MAX = 120
STRENGTHS_MAX = 3
WEAKNESSES_MAX = 4
ACTIONS_COUNT = (3, 5)

BASIS_ID = re.compile(r"^F\d+$")
# 한글이 바로 붙어도("F1처럼") 잡도록 \b 대신 앞뒤 문자를 본다.
LEAK = re.compile(r"(?<![A-Za-z0-9])F\d+(?!\d)|[A-Za-z]{2,}")
# "값 있는 주 6/8"은 한 값으로 읽는다. 따로 읽으면 6·8이 허용 수치가 된다(ROC-266).
NUMBER = re.compile(r"\d+/\d+|\d[\d,]*(?:\.\d+)?")
# 수치로 보지 않는 표기: 연령(30대, 30·40대, 60대 이상), 최근 N주, N주(값 있는 주), 8주 내내.
# 사실 쪽에도 지운다. 안 지우면 사실의 '30대·40대'·'최근 4주'가 30·40·4를 허용 수치로 만든다(ROC-266).
NOT_NUMBER = re.compile(r"\d+(?:·\d+)*대(?: 이상)?|최근 \d+주|\d+주")
SUPERLATIVE_HIGH = re.compile(r"가장 (?:[크큰큽]|높|많|강)|1위")
SUPERLATIVE_LOW = re.compile(r"가장 (?:작|낮|적|약)")
# 연령·성별 이야기("30대 비중이 가장 큽니다")는 요소 순위가 아니다.
DEMOGRAPHIC = re.compile(r"\d+대|연령|성별|여성|남성")
SPLIT_CLAUSES = re.compile(r"[.,]|지만|반면|면서|고,|으나|는데")
# 요소 이름만 쓰고 합성어("고구마를 붙인 검색", "고구마 합성어")를 말하는 절. 요소 추이로 판정하지 않는다.
COMPOUND_TALK = re.compile(r"합성어|붙인|붙여|붙은")


class Insight(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    body: str
    basis: list[str]


class Strength(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str
    basis: list[str]


class Weakness(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str
    code: str
    basis: list[str]


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    text: str
    basis: list[str]


class Reply(BaseModel):
    """LLM이 채우는 칸. 구조화 출력(strict)이 구조를 막아 주지만 서버가 다시 읽는다."""

    model_config = ConfigDict(extra="forbid")
    verdict: str
    insights: list[Insight]
    strengths: list[Strength]
    weaknesses: list[Weakness]
    actions: list[Action]


@dataclass
class Validation:
    output: Reply | None
    reasons: list[str] = field(default_factory=list)
    failed_checks: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.reasons


def validate_reply(
    content: str, analysis: Analysis, known_names: frozenset[str]
) -> Validation:
    """응답 본문(JSON 문자열)을 검사한다. 통과하면 reasons가 비어 있고 output이 읽은 값이다."""
    try:
        reply = Reply.model_validate(json.loads(content))
    except (ValueError, ValidationError):
        # 오류 문장에 응답 원문이 섞일 수 있어 종류만 남긴다.
        return Validation(
            None,
            [
                "응답이 정해진 JSON 구조(verdict·insights·strengths·weaknesses·actions)가 아니다."
            ],
            ["schema"],
        )
    result = Validation(reply)
    checks = (
        ("schema", check_schema),
        ("style", check_style),
        ("banned", check_banned),
        ("health", check_health),
        ("numbers", check_numbers),
        ("polarity", check_polarity),
        ("codes", check_codes),
        ("clauses", check_clauses),
    )
    for name, check in checks:
        reasons = check(reply, analysis, known_names)
        if reasons:
            result.reasons.extend(reasons)
            result.failed_checks.append(name)
    return result


def slots(reply: Reply) -> list[tuple[str, str, int | None, str]]:
    """검사할 문장 칸 (이름, 문장, 글자 수 상한, 종류). 종류는 action의 kind 또는 칸 이름이다."""
    rows = [("verdict", reply.verdict, VERDICT_MAX, "")]
    for x in reply.insights:
        rows.append(("insight 제목", x.title, TITLE_MAX, ""))
        rows.append(("insight 본문", x.body, BODY_MAX, ""))
    rows += [("strength", x.text, LINE_MAX, "") for x in reply.strengths]
    rows += [("weakness", x.text, LINE_MAX, "") for x in reply.weaknesses]
    rows += [("action", x.text, LINE_MAX, x.kind) for x in reply.actions]
    return rows


def check_schema(reply: Reply, analysis: Analysis, _names: frozenset[str]) -> list[str]:
    reasons = []
    ids = {f.id for f in analysis.facts}
    has_positive = any(f.polarity == POSITIVE for f in analysis.facts)
    if len(reply.insights) != analysis.insight_count:
        reasons.append(f"insights가 {analysis.insight_count}개가 아니다.")
    if not has_positive and reply.strengths:
        reasons.append("긍정 사실이 없으므로 strengths는 0개여야 한다.")
    if has_positive and not 1 <= len(reply.strengths) <= STRENGTHS_MAX:
        reasons.append(f"strengths는 1~{STRENGTHS_MAX}개여야 한다.")
    codes = len(analysis.cautions)
    if not (max(codes, 1) <= len(reply.weaknesses) <= max(WEAKNESSES_MAX, codes)):
        # 코드가 0개여도 약점은 1개 이상이다. 문제 문장에 실제 하한을 적어야 LLM이 0개를 다시 내지 않는다
        # (2026-11-05: "0개 이상"으로 적어 요소 1개 사례가 3번 모두 실패하고 틀 문장으로 떨어졌다).
        reasons.append(
            f"weaknesses는 {max(codes, 1)}개 이상(서버 코드 {codes}개), 최대 {max(WEAKNESSES_MAX, codes)}개여야 한다."
        )
    low, high = ACTIONS_COUNT
    kinds = [a.kind for a in reply.actions]
    if not low <= len(kinds) <= high:
        reasons.append(f"actions는 {low}~{high}개여야 한다.")
    for required in ("제안", "가상 쇼핑몰 확인"):
        if required not in kinds:
            reasons.append(
                f"actions에 kind가 '{required}'인 항목이 1개 이상 있어야 한다."
            )
    for a in reply.actions:
        if a.kind not in ACTION_KINDS:
            reasons.append(
                f"actions의 kind는 {', '.join(ACTION_KINDS)} 중 하나여야 한다."
            )
        # 가설 확인도 서비스 안(가상 쇼핑몰)에서 확인한다(2026-11-04 결정).
        if a.kind in ("가상 쇼핑몰 확인", HYPOTHESIS) and VIRTUAL_MALL not in a.text:
            reasons.append(f"'{a.kind}' 문장에 '{VIRTUAL_MALL}'이 없다: {a.text}")
    if sum(a.kind == HYPOTHESIS for a in reply.actions) > 2:
        reasons.append("'가설 확인'은 2개까지다.")
    allowed_codes = {*analysis.codes, LLM}
    for w in reply.weaknesses:
        if w.code not in allowed_codes:
            reasons.append(f"weaknesses의 code '{w.code}'는 이번에 쓸 수 없다.")
    for name, text, limit, _ in slots(reply):
        if limit is not None and len(text) > limit:
            reasons.append(
                f"{name} 글자 수가 {len(text)}자로 {limit}자를 넘는다: {text}"
            )
    for name, label, basis in based_slots(reply):
        if not basis:
            reasons.append(f"{name}에 근거(basis)가 없다: {label}")
        for item in basis:
            if item not in ids:
                reasons.append(f"{name}의 근거 '{item}'는 사실 목록에 없다: {label}")
    return reasons


def based_slots(reply: Reply) -> list[tuple[str, str, list[str]]]:
    """근거가 필요한 칸. 가설 확인은 자료 밖 아이디어라 근거를 비워도 된다."""
    rows = [("insight", x.title, x.basis) for x in reply.insights]
    rows += [("strength", x.text, x.basis) for x in reply.strengths]
    rows += [("weakness", x.text, x.basis) for x in reply.weaknesses]
    rows += [("action", x.text, x.basis) for x in reply.actions if x.kind != HYPOTHESIS]
    return rows


def check_style(reply: Reply, _analysis: Analysis, names: frozenset[str]) -> list[str]:
    reasons = []
    for name, text, _, _ in slots(reply):
        if name != "insight 제목" and not text.rstrip().endswith("니다."):
            reasons.append(f"{name}이 '~니다.'로 끝나지 않는다: {text}")
        if LEAK.search(without_names(text, names)):
            reasons.append(f"{name}에 영어 낱말이나 사실 번호가 있다: {text}")
    return reasons


def check_banned(
    reply: Reply, _analysis: Analysis, _names: frozenset[str]
) -> list[str]:
    text = " ".join(t for _, t, _, _ in slots(reply))
    return [
        f"쓰지 않는 낱말 '{word}'가 있다." for word in BANNED_PHRASES if word in text
    ]


def check_health(
    reply: Reply, _analysis: Analysis, _names: frozenset[str]
) -> list[str]:
    text = " ".join(t for _, t, _, kind in slots(reply) if kind != HYPOTHESIS)
    return [
        f"자료에 없는 건강·영양 표현 '{word}'가 있다(가설 확인 칸에서만 가설로 쓸 수 있다)."
        for word in HEALTH_PHRASES
        if word in text
    ]


def check_numbers(reply: Reply, analysis: Analysis, names: frozenset[str]) -> list[str]:
    # ponytail: 순위·개수("1위", "요소 3개 중")의 숫자도 허용 수치라 "3% 올랐다"는 통과하고, 문장의 "N주"는 값을 보지 않는다.
    # 막아야 하면 사실 쪽에서 수치에 단위(%·회)를 붙여 단위별로 비교한다.
    fact_text = NOT_NUMBER.sub(
        "", without_names("\n".join(f.text for f in analysis.facts), names)
    )
    allowed = {to_number(n) for n in NUMBER.findall(fact_text)}
    reasons = []
    for _, text, _, _ in slots(reply):
        cleaned = NOT_NUMBER.sub("", without_names(text, names))
        for number in NUMBER.findall(cleaned):
            if to_number(number) not in allowed:
                reasons.append(f"사실 목록에 없는 수치 {number}가 있다: {text}")
    return list(dict.fromkeys(reasons))


def to_number(text: str) -> Decimal | str:
    text = text.replace(",", "").rstrip(".")
    # "6/8"은 글자 그대로 비교한다(0으로 나누는 값도 오류 없이 다룬다).
    return text if "/" in text else Decimal(text)


def check_polarity(
    reply: Reply, analysis: Analysis, _names: frozenset[str]
) -> list[str]:
    polarity = analysis.polarity
    reasons = []
    for x in reply.strengths:
        kinds = [polarity[b] for b in x.basis if b in polarity]
        if NEGATIVE in kinds:
            reasons.append(f"강점 근거에 부정 사실이 있다: {x.text}")
        if POSITIVE not in kinds:
            reasons.append(f"강점 근거에 긍정 사실이 하나도 없다: {x.text}")
    for x in reply.weaknesses:
        kinds = [polarity[b] for b in x.basis if b in polarity]
        if kinds and all(k == POSITIVE for k in kinds):
            reasons.append(f"약점 근거가 긍정 사실뿐이다: {x.text}")
    return reasons


def check_codes(reply: Reply, analysis: Analysis, _names: frozenset[str]) -> list[str]:
    reasons = []
    for caution in analysis.cautions:
        if not any(
            w.code == caution.code and caution.fact_id in w.basis
            for w in reply.weaknesses
        ):
            reasons.append(
                f"서버가 짚은 {caution.code}({caution.target}) 약점이 없거나 근거에 {caution.fact_id}가 없다."
            )
    return reasons


def check_clauses(
    reply: Reply, analysis: Analysis, _names: frozenset[str]
) -> list[str]:
    """절 단위 의미 검사. 조합 이름은 조합 판정으로, 합성어 이름은 합성어 순위로, 요소 하나만 있는 절은 요소 사실로 본다."""
    reasons = []
    combos = sorted(analysis.combinations, key=len, reverse=True)
    for _, text, _, _ in slots(reply):
        for clause in (c for c in SPLIT_CLAUSES.split(text) if c.strip()):
            reason = clause_reason(clause, analysis, combos)
            if reason:
                reasons.append(f"{reason}: {clause.strip()}")
    return list(dict.fromkeys(reasons))


def clause_reason(clause: str, analysis: Analysis, combos: list[str]) -> str | None:
    named = [n for n in combos if n in clause]
    if len({analysis.combinations[n] for n in named}) > 1:
        # 판정이 다른 조합이 한 절에 섞이면 어느 조합의 말인지 가를 수 없어 조합 판정은 보지 않는다.
        for name in named:
            clause = clause.replace(name, " ")
        named = []
    for name in named:
        if name in clause:
            few = analysis.combinations[name]
            if few and re.search(r"많", clause):
                return "조합 판정과 다르다(적음인데 많다고 함)"
            if not few and re.search(r"적[다어은게]|적습", clause):
                return "조합 판정과 다르다(적지 않음인데 적다고 함)"
            clause = clause.replace(name, " ")
    compound = [q for q in analysis.compounds if q in clause]
    if len(compound) > 1:
        # 합성어가 둘 이상 나오는 절은 어느 합성어의 순위인지 가를 수 없어 보지 않는다.
        return None
    if compound:
        rank = analysis.compounds[compound[0]][1]
        if SUPERLATIVE_HIGH.search(clause) and rank != 1:
            return "합성어 순위와 다르다(1위가 아닌데 가장 크다고 함)"
        return None
    found = [term for term in analysis.elements if term in clause]
    if len(found) != 1:
        return None
    info = analysis.elements[found[0]]
    swing = "오르내림" not in clause
    has_up = swing and any(w in clause for w in UP_WORDS)
    has_down = swing and any(w in clause for w in DOWN_WORDS)
    if (
        info.sparse
        and (has_up or has_down)
        and not re.search(r"클릭이 적|흔들", clause)
    ):
        return "클릭이 적은 요소의 오르내림을 말했다"
    if not info.sparse and "검색" not in clause and not COMPOUND_TALK.search(clause):
        if info.direction == "down" and has_up:
            return "추이와 반대다(내리는데 오른다고 함)"
        if info.direction == "up" and has_down:
            return "추이와 반대다(오르는데 내린다고 함)"
    if DEMOGRAPHIC.search(clause):
        return None
    if "검색" in clause:
        rank, total = info.search_rank, info.search_n
    else:
        rank, total = info.share_rank, info.share_n
    if SUPERLATIVE_HIGH.search(clause) and rank != 1:
        return "순위와 다르다(1위가 아니거나 비교할 대상이 없는데 가장 크다고 함)"
    if SUPERLATIVE_LOW.search(clause) and (rank is None or rank != total):
        return "순위와 다르다(꼴찌가 아니거나 비교할 대상이 없는데 가장 작다고 함)"
    return None


def without_names(text: str, names: frozenset[str]) -> str:
    """이번 요청의 요소·합성어·분야 이름(영문일 수 있다)을 지운다. 긴 이름부터 지운다."""
    for name in sorted(names, key=len, reverse=True):
        if name:
            text = text.replace(name, " ")
    return text
