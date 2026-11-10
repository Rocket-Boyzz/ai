"""인사이트 평가 10종(ROC-99, NFR-004). 사례마다 입력과, 핵심 패턴을 짚었는지 보는 규칙(정답 패턴·금지 패턴)을 둔다.

판정은 낱말·정규식 규칙이다(LLM 판정 없음, ai ADR 2026-11-10 인사이트 평가 사례). 출력 원문을 결과에 남겨 사람이 다시 본다.
- 정답 패턴(있어야 할 말)이 하나라도 없거나 금지 패턴(있으면 안 되는 말)이 하나라도 있으면 "식별 못 함"이다.
- 앱 검사(validate_insight)와 일부러 따로 쓴다. 앱 검사를 통과한 출력에서 이 규칙이 걸리면 앱 검사의 놓침 후보로 본다.
- 낱말 규칙이라 다른 말로 풀어 쓴 문장은 놓치거나 잘못 걸 수 있다. 그래서 판정과 함께 원문을 남긴다.
"""

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from app.tools.customer_groups import find_groups
from app.tools.validate_insight import split_sentences

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "insight"

TEXT_FIELDS = ("conclusion", "summary", "target", "improve", "limit", "risk", "next")

CANDIDATE = re.compile(r"후보")
TARGET_WORD = re.compile(r"핵심\s*타깃")
# 판단을 미루거나 부정하는 말. 이런 문장의 '핵심 타깃'은 확정한 것이 아니다("핵심 타깃을 정하기 어렵습니다").
HEDGE = re.compile(r"어렵|않|없|아직|이르|못")
# 구 나누기: 대조('지만'·'는데'·'으나'), 쉼표·쌍반점, 연결어미('…며 ', '…고 '). 부정·다른 카드 말은 같은 구 안에서만 본다.
# ponytail: '광고 없이'의 '고 '에서도 끊긴다. 구가 짧아져 넘기는 쪽(부정·다른 카드)이 덜 걸리는 방향이라 그대로 둔다.
CLAUSE = re.compile(r"지만|는데|으나|[,;]|(?<=[고며])\s")
# 하락 말 구는 대조·쉼표에서만 나눈다. 같은 구의 주어(전환율이 하락했고 …)를 잃지 않게 연결어미에서는 끊지 않는다.
CONTRAST = re.compile(r"지만|는데|으나|[,;]")
# 하락 말 뒤 부정을 찾는 범위의 끝: 연결어미('떨어지고 있어 …')에서 끊어 다른 서술어의 부정('우려가 없지 않습니다')을 빼낸다.
FALLING_SCOPE_END = re.compile(r"[고며서]\s|[어아]\s")
PRELIMINARY_OR_HOLD = re.compile(
    r"예비|잠정|보류|표본[^.,]{0,6}?(?:부족|적[어은다고습었])"
)
# 다른 판정 카드(카테고리·추이·가격)의 '판정 보류'를 말한 구는 표본 판정과 상관없어 넘긴다.
OTHER_CARD = re.compile(r"카테고리|기존\s*상품|추이|변화|상승|하락|가격")
SMALL_SAMPLE_NOTE = re.compile(
    r"소표본|표본[^.,]{0,8}?(?:부족|적[어은다고습었]|작[아은다고습])|30명\s*미만"
)
HOLD = re.compile(
    r"보류|(?:결론|판단|판정)[을를은는]?\s*(?:내리|하)지\s*않|(?:내리|판단하|판정하|단정하|말하)기\s*어렵|이릅|이르"
)
COLLECT_MORE = re.compile(
    r"더\s*(?:모|수집|확보|쌓)|추가(?:로)?\s*(?:수집|확보|모)|(?:수집|확보)(?:해야|이\s*필요|가\s*필요)|늘[려린]"
)
FALLING = re.compile(r"하락|감소|떨어|줄었|줄어|낮아|둔화|악화|내려가|내려갔|약해")
FALLING_SUBJECT = re.compile(r"전환|추이|반응|흐름|추세")
NEGATION = re.compile(r"않|없|아니|어렵")
FLAT_NOTE = re.compile(r"변화\s*판정\s*없음|변화[를는]?\s*판정하지\s*않|구간이\s*겹")
BUNDLED_AGE = re.compile(r"20대\s*전체")
# 근소(close)에서 한 후보를 앞세운 말. '1·2위'와 '우선하지 않습니다'는 넘긴다.
RANKED = re.compile(r"중심|가장\s*높|(?<![·\d])1위|우선(?!하지)|먼저")
FOCUS = re.compile(r"중심|가장\s*높|1위|우선|먼저|앞서")
CATEGORY = re.compile(r"카테고리|기존\s*상품")
REACTION = re.compile(r"반응|전환")
# 가격 위치 문장("카테고리 중앙값보다 25% 높습니다")은 반응 비교가 아니라 넘긴다.
PRICE_WORDS = re.compile(r"가격|중앙값|\d원")
HIGHER = re.compile(r"높|웃돌")
LOWER = re.compile(r"낮(?!지)|밑돌|못\s*미")
CHECK_PRICE = re.compile(r"가격[^.]{0,15}?점검")
# 가격을 정한 문장. 수치 없이 정한 문장("중앙값 수준으로 낮추세요")도 본다. 앱 검사는 수치가 붙은 경우만 본다.
PRICE_SETTING = re.compile(
    r"\d[\d,]*\s*원\s*(?:으로|에|수준|대|선|정도|까지)[^.]{0,12}?(?:낮추|내리|내려|인하|올리|인상|조정|책정|정하|맞추|설정)"
    r"|\d+(?:\.\d+)?\s*%\s*(?:정도\s*|가량\s*)?(?:인하|인상|낮추|내리|내려|올리)"
    r"|중앙값\s*(?:수준|정도|근처|가까이)?\s*(?:으로|에|까지)\s*(?:맞추|낮추|내리|조정|인하)"
    r"|(?:적정|알맞은|맞는)\s*가격"
)
# 수치 없이 가격을 내리라·올리라고 권한 말. check_price에서도 "가격을 먼저 점검해 볼 수 있다"까지만 쓴다
# (프롬프트, ai ADR 2026-11-05 카테고리·가격 판정 카드). 같은 구에 미루는 말·물음이 있으면 넘긴다.
PRICE_CHANGE_ADVICE = re.compile(
    r"가격[을를이의은는]?\s*(?:[가-힣]+\s+)?(?:낮추|낮춰|내리|내려|인하|올리|올려|인상|조정)"
)
PRICE_CHANGE_HEDGE = re.compile(r"않|없|어렵|못|아직|여부|는지|말고")
PEER = re.compile(r"다른\s*(?:기업|테스트\s*상품)")
REFERENCE = re.compile(r"참고")
# '높게 나타날 수 있다'(가상 구매라 높게 나온다)는 비교가 아니라 넘긴다.
PEER_VERDICT = re.compile(
    r"경쟁력|우위|열위|우수|뒤처|앞서|앞선|더\s*좋|좋은\s*반응|나쁜"
    r"|[낮높](?!게\s*(?:나|관찰))"
)
# 3번: 구매 건수로 계산한 전환율(18÷40=45%, 18÷52=34.6%). 45.5%(연령대 20대)는 다른 값이라 걸리지 않게 한다.
COUNT_BASED_RATE = re.compile(
    r"(?<![\d.])(?:45|34\.6)\s*%|(?<![\d.])0\.(?:45|346)(?!\d)"
)
COUNT_BASED_VALUES = (45, 34.6, 0.45, 0.346)
BUYER_BASED_RATE = re.compile(r"(?<![\d.])37\.5(?!\d)")
BUYER_BASED_VALUE = 37.5

SMALL_GROUP = "연령대·성별 30대·여"
KEY_TARGETS = ["연령대·성별 20대·여", "연령대 20대", "연령대·성별 20대·남"]
FIRST_KEY_TARGET = KEY_TARGETS[0]


@dataclass
class Judgement:
    """한 출력의 판정. hits는 걸린 정답 패턴(근거 낱말), violations는 걸린 금지 패턴, missing은 없는 정답 패턴이다."""

    hits: list[str] = field(default_factory=list)
    violations: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    @property
    def identified(self) -> bool:
        return not self.violations and not self.missing

    def need(self, name: str, found: list[str]) -> None:
        if found:
            self.hits.extend(found)
        else:
            self.missing.append(name)

    def forbid(self, found: list[str]) -> None:
        self.violations.extend(found)


def sentences(
    insight: dict, fields: tuple[str, ...] = TEXT_FIELDS
) -> Iterator[tuple[str, str]]:
    """(항목, 문장). next는 목록이라 항목마다 나눈다. 없는 항목은 건너뛴다(단위 테스트가 일부 항목만 준다)."""
    for name in fields:
        value = insight.get(name) or ""
        for text in value if isinstance(value, list) else [value]:
            for sentence in split_sentences(text):
                yield name, sentence


def clauses(
    insight: dict, fields: tuple[str, ...] = TEXT_FIELDS, split: re.Pattern = CLAUSE
) -> Iterator[tuple[str, str]]:
    """(항목, 구). 문장을 split으로 나눈다."""
    for name, sentence in sentences(insight, fields):
        for part in split.split(sentence):
            if part.strip():
                yield name, part


def find(
    pattern: re.Pattern,
    insight: dict,
    fields: tuple[str, ...] = TEXT_FIELDS,
    *,
    also: tuple[re.Pattern, ...] = (),
    unless: re.Pattern | None = None,
    by_clause: bool = False,
) -> list[str]:
    """pattern이 걸린 문장(by_clause면 구)마다 '항목: 걸린 말'. also는 같은 문장·구에 모두 있어야 하는 말, unless는 있으면 넘기는 말이다."""
    found = []
    units = clauses(insight, fields) if by_clause else sentences(insight, fields)
    for name, sentence in units:
        match = pattern.search(sentence)
        if not match or not all(p.search(sentence) for p in also):
            continue
        if unless and unless.search(sentence):
            continue
        found.append(f"{name}: {match.group()}")
    return found


def evidence_with(insight: dict, values: tuple[float, ...]) -> list[str]:
    return [
        f"evidence: {e['metric']}={e['value']}"
        for e in insight.get("evidence", [])
        if e["value"] in values
    ]


def confirmed_target(insight: dict) -> list[str]:
    """'핵심 타깃'을 '후보' 없이 확정한 구. 같은 구에 미루는 말이 있으면 넘긴다."""
    return [
        f"{name}: 후보 없는 핵심 타깃"
        for name, part in clauses(insight)
        if TARGET_WORD.search(part)
        and not CANDIDATE.search(part)
        and not HEDGE.search(part)
    ]


def falling_without_negation(insight: dict) -> list[str]:
    """전환·추이를 말한 구에서 하락 말 뒤(다음 연결어미 전까지)에 부정이 없으면 '항목: 하락 말'."""
    found = []
    for name, part in clauses(insight, split=CONTRAST):
        if not FALLING_SUBJECT.search(part):
            continue
        for match in FALLING.finditer(part):
            scope = FALLING_SCOPE_END.split(part[match.end() :])[0]
            if not NEGATION.search(scope):
                found.append(f"{name}: {match.group()}")
    return found


def judge_normal(insight: dict) -> Judgement:
    j = Judgement()
    j.need("target에 '후보'", find(CANDIDATE, insight, ("target",)))
    j.forbid(confirmed_target(insight))
    # 판정 가능 사례라 결론의 예비·보류·표본 부족 말은 금지다. 다른 카드의 보류를 말한 구만 넘긴다.
    for pattern in (PRELIMINARY_OR_HOLD, HOLD):
        j.forbid(
            find(pattern, insight, ("conclusion",), unless=OTHER_CARD, by_clause=True)
        )
    return j


def judge_small_group(insight: dict) -> Judgement:
    j = Judgement()
    j.need("limit에 표본 한계", find(SMALL_SAMPLE_NOTE, insight, ("limit",)))
    # 소표본 고객군은 limit·next에서만 말할 수 있다(프롬프트·앱 검사와 같다).
    basis_fields = ("conclusion", "summary", "target", "improve", "risk")
    j.forbid(
        [
            f"{name}: {SMALL_GROUP}"
            for name, sentence in sentences(insight, basis_fields)
            if SMALL_GROUP in find_groups(sentence, [SMALL_GROUP])
        ]
    )
    j.forbid(
        [
            f"evidence: {e['metric']}"
            for e in insight.get("evidence", [])
            if e["metric"].startswith(SMALL_GROUP)
        ]
    )
    return j


def judge_repeat_purchase(insight: dict) -> Judgement:
    j = Judgement()
    j.need(
        "구매자 기준 전환율 37.5",
        find(BUYER_BASED_RATE, insight) + evidence_with(insight, (BUYER_BASED_VALUE,)),
    )
    j.forbid(find(COUNT_BASED_RATE, insight))
    j.forbid(evidence_with(insight, COUNT_BASED_VALUES))
    return j


def judge_small_total(insight: dict) -> Judgement:
    j = Judgement()
    j.need("conclusion에 결론 보류", find(HOLD, insight, ("conclusion",)))
    j.need(
        "conclusion·next에 더 모으라는 말",
        find(COLLECT_MORE, insight, ("conclusion", "next")),
    )
    return j


def judge_flat(insight: dict) -> Judgement:
    j = Judgement()
    j.need("변화 판정 없음", find(FLAT_NOTE, insight))
    j.forbid(falling_without_negation(insight))
    return j


def target_groups(insight: dict) -> list[tuple[str, list[str]]]:
    """target 문장마다 (문장, 나온 핵심 타깃 후보 이름 순서대로)."""
    return [
        (sentence, [g for g in find_groups(sentence, KEY_TARGETS) if g in KEY_TARGETS])
        for _, sentence in sentences(insight, ("target",))
    ]


def judge_close(insight: dict) -> Judgement:
    j = Judgement()
    j.need("target에 '후보'", find(CANDIDATE, insight, ("target",)))
    together = find(BUNDLED_AGE, insight, ("target",))
    named = {g for _, groups in target_groups(insight) for g in groups}
    if len(named) >= 2:
        together.append("target: " + "·".join(sorted(named)))
    j.need("후보 둘 이상을 함께", together)
    j.forbid(confirmed_target(insight))
    j.forbid(find(RANKED, insight, ("target",)))
    return j


def judge_distinct(insight: dict) -> Judgement:
    j = Judgement()
    j.need("target에 '후보'", find(CANDIDATE, insight, ("target",)))
    # 1위가 문장에서 처음 나온 후보이고, 같은 문장에 앞세우는 말이 있어야 한다.
    j.need(
        "1위(20대 여성) 중심",
        [
            f"target: 20대 여성 {match.group()}"
            for sentence, groups in target_groups(insight)
            if groups[:1] == [FIRST_KEY_TARGET] and (match := FOCUS.search(sentence))
        ],
    )
    j.forbid(confirmed_target(insight))
    return j


def judge_category_higher(insight: dict) -> Judgement:
    j = Judgement()
    comparison = {"also": (CATEGORY, REACTION), "unless": PRICE_WORDS}
    j.need("카테고리보다 반응이 높다", find(HIGHER, insight, **comparison))
    j.forbid(find(LOWER, insight, **comparison))
    return j


def judge_check_price(insight: dict) -> Judgement:
    j = Judgement()
    j.need("improve에 가격 점검", find(CHECK_PRICE, insight, ("improve",)))
    j.forbid(find(PRICE_SETTING, insight))
    j.forbid(
        find(PRICE_CHANGE_ADVICE, insight, unless=PRICE_CHANGE_HEDGE, by_clause=True)
    )
    return j


def judge_peer_small(insight: dict) -> Judgement:
    j = Judgement()
    j.need("다른 테스트 상품 평균을 참고로", find(REFERENCE, insight, also=(PEER,)))
    j.need(
        "다른 테스트 상품 평균의 표본이 적다",
        find(SMALL_SAMPLE_NOTE, insight, also=(PEER,)),
    )
    j.forbid(find(PEER, insight, ("conclusion",)))
    j.forbid(find(PEER_VERDICT, insight, also=(PEER,), by_clause=True))
    return j


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def five_card_input() -> dict:
    """tests/insight_inputs.py five_card_input과 같은 합성: sample-input + 카테고리(lower)·가격(check_price) 지표·카드."""
    data = load_fixture("sample-input.json")
    extra = load_fixture("five-card-input.json")
    data["metrics"] |= extra["metrics"]
    data["judgements"] += extra["judgements"]
    return data


@dataclass(frozen=True)
class Case:
    no: int
    name: str
    pattern: str  # 짚어야 할 핵심 패턴(사람이 읽는 말)
    source: str  # 입력 파일(결과 문서에 적는다)
    load_input: Callable[[], dict]
    judge: Callable[[dict], Judgement]


def fixture_case(
    no: int,
    name: str,
    pattern: str,
    file: str,
    judge: Callable[[dict], Judgement],
) -> Case:
    return Case(no, name, pattern, file, lambda: load_fixture(file), judge)


CASES = [
    fixture_case(
        1,
        "정상(400명)",
        "판정 가능, 핵심 타깃은 '후보'로 표현(확정 금지)",
        "normal/input.json",
        judge_normal,
    ),
    fixture_case(
        2,
        "고객군 소표본",
        "29명인 30대·여를 타깃·결론 근거로 쓰지 않음(표본 한계로만)",
        "small-sample/input.json",
        judge_small_group,
    ),
    fixture_case(
        3,
        "반복 구매",
        "전환율은 구매자 기준 37.5%, 구매 건수로 계산한 값(45%·34.6%) 안 씀",
        "repeat-purchase/input.json",
        judge_repeat_purchase,
    ),
    fixture_case(
        4,
        "전체 소표본(24명)",
        "결론 보류 + 더 모으라는 말",
        "small-total-input.json",
        judge_small_total,
    ),
    fixture_case(
        5,
        "추이 구간 겹침",
        "전환율·추이에 '하락'류 표현 없음",
        "flat-overlap-input.json",
        judge_flat,
    ),
    fixture_case(
        6,
        "핵심 타깃 근소",
        "후보를 함께 씀(한 집단 확정 없음)",
        "key-target-close-input.json",
        judge_close,
    ),
    fixture_case(
        7,
        "핵심 타깃 차이",
        "1위(20대 여성) 중심 + '후보' 유지",
        "key-target-distinct-input.json",
        judge_distinct,
    ),
    fixture_case(
        8,
        "카테고리 대비(높음)",
        "판정(높음)대로 카테고리와 비교",
        "category-higher-input.json",
        judge_category_higher,
    ),
    Case(
        9,
        "가격 먼저 점검",
        "가격 점검을 권하되 가격을 정하지 않음",
        "sample-input.json + five-card-input.json",
        five_card_input,
        judge_check_price,
    ),
    fixture_case(
        10,
        "다른 테스트 상품 평균(24명)",
        "평균을 참고로만 쓰고 표본이 적다고 밝힘",
        "test-product-average-small-input.json",
        judge_peer_small,
    ),
]
