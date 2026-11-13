"""인사이트 검사 도구 validate_insight. 에이전트 응답을 schema·numbers·bannedPhrases·smallSample·judgement로 검사한다(ROC-93, ROC-95).

규칙은 ai ADR 2026-11-02「인사이트 수치 대조 허용 범위와 금지 표현 목록」결정 1~4를 따른다.
- schema에 실패하면 나머지는 하지 않는다. 통과하면 나머지 검사를 모두 실행하고 실패 사유를 모두 모은다(재시도 때 LLM에 알리는 용도, ROC-97).
- schema는 charts(summary·target·improve·risk·limit 다섯 키, 모두 boolean, 다른 키 금지)도 본다(공통 ADR-061).
- 강조 `**`는 검사 전에 벗겨서 본다(ADR-061 결정 3). result.insight는 강조가 남은 원본이다.
- 근거 존재는 별도 코드 없이 schema(evidence 1개 이상)와 numbers(evidence 지표가 집계에 있고 값이 같음)로 이미 검사된다.
- judgement는 항목마다 서버 판정과 어긋나지 않는지와 문장 수를 본다(ROC-206, TC-AI-021~027).
  target은 핵심 타깃 후보 밖의 고객군(ROC-95), 나머지는 sample 코드·카드가 없는 category·price와 맞는지 본다.
  판정 보류(insufficient) 카드는 카드 없음과 같고, price 점검 신호 없음(no_signal)도 가격 조정 규칙은 카드 없음과 같다(ROC-207).
  higher·lower·similar·check_price일 때 문장이 판정과 반대인지는 보지 않는다. 다만 가격을 정하는 문장(2,000원으로 낮추)은 늘 실패다.
  trend가 하락(falling)이 아니면(변화 판정 없음·판정 보류·비교 불가·카드 없음) 전환·반응이 내려갔다고 읽히는 말도 실패다(ROC-218).
  다른 테스트 상품 평균 지표가 metrics에 없으면 다른 테스트 상품·다른 기업과 비교한 문장도 실패다(ROC-236).
  next에 가상 쇼핑몰 밖(실제 구매·결제) 검증을 쓴 문장도 실패다(ROC-248).
- bannedPhrases는 글 항목·next에 섞인 한자도 본다(ROC-248).
"""

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal

from pydantic import ValidationError

from app.agents.insight import Insight
from app.rules.banned_phrases import all_banned_phrases
from app.tools.customer_groups import (
    METRICS_KEY,
    find_groups,
    key_target_candidates,
    known_groups,
    metric_group,
    small_sample_groups,
)

PASS = "pass"
FAIL = "fail"

# 문장 항목. next는 목록이라 문장마다 따로 본다.
SENTENCE_FIELDS = ("conclusion", "summary", "target", "improve", "limit", "risk")
# 소표본 고객군은 limit·next에서만 말할 수 있다. 나머지 문장 항목에서는 나오면 안 된다.
SMALL_SAMPLE_ALLOWED = ("limit", "next")

# 보이지 않는 제로폭 문자: U+200B~U+200D, U+2060, U+FEFF
ZERO_WIDTH = re.compile("[\u200b-\u200d\u2060\ufeff]")
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
# 연령대 표기(20대, 20~30대, 50대 이상)는 수치로 보지 않는다.
AGE_GROUP = re.compile(r"\d+(?:\s*~\s*\d+)?대")
# 순위 표기(1위, 1·2위)도 수치로 보지 않는다. 지표 이름 '핵심 타깃 1·2위 전환율 차이(%p)'를 글에 쓸 때 나온다(ROC-239).
RANK = re.compile(r"\d+(?:·\d+)*위")
# next 문장 맨 앞의 목록 번호(1. 2))
LIST_NUMBER = re.compile(r"^\s*\d+[.)]\s*")
# 쉼표 묶음(1,000)과 소수(14.6)를 숫자 하나로 본다. 앞의 부호는 값에 넣지 않는다.
# 원·배는 ROC-94 명세 4절로 추가했다(ai ADR 2026-11-02 결정 2-5 표에는 없었다): 1,863원, 1.51배.
# %p(퍼센트포인트)는 ROC-239로 추가했다: 핵심 타깃 1·2위 전환율 차이(%p), target basis의 기준 1%p. %와 다른 단위라 서로 맞추지 않는다.
# 표기 차이(%P, %포인트, 퍼센트포인트, 사이 공백)는 같은 %p로 본다(ai ADR 2026-11-02 결정 1).
NUMBER = re.compile(
    r"(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?"
    r"(?: ?(%\s?[pP]|%\s?포인트|퍼센트\s?포인트|%|명|건|회|원|배))?"
)
# 숫자 바로 뒤 단위(공백을 빼고 소문자로 바꾼 표기 → 단위). 회는 건과 같은 단위로 본다.
UNITS = {
    "%p": "%p",
    "%포인트": "%p",
    "퍼센트포인트": "%p",
    "%": "%",
    "명": "명",
    "건": "건",
    "회": "건",
    "원": "원",
    "배": "배",
}


# 숫자 앞에 붙으면 부호로 보는 글자: -, +, 마이너스 기호(U+2212), 전각 -·+. en dash(–)는 범위 표기라 부호가 아니다.
SIGNS = "-+−－＋"
# 부호 앞에 이 글자가 있으면 부호가 아니라 범위 표기다(5-10%, 5%-10%, 5명-10건).
RANGE_BEFORE = "%명건회원배"
# 구의 끝. 방향 말은 같은 구 안에서만 찾는다.
CLAUSE_END = ".!?,;" + chr(10)
# 방향 말(NFC 정규화 후 찾는다). '위'·'아래'는 '위치'·'위험' 오탐 때문에 넣지 않는다. '비싸'의 '싸'는 낮음이 아니다.
LOW_WORDS = re.compile(r"낮|저렴|(?<!비)[싸싼]|밑돌")
HIGH_WORDS = re.compile(r"높|비[싸싼쌉쌌쌀]|웃돌")
# 값의 부호가 방향을 뜻하는 지표는 이름에 '차이'가 들어간 지표다(카테고리 중앙값 대비 가격 차이(%)).
# %p 지표(핵심 타깃 1·2위 전환율 차이)는 1위 − 2위라 늘 0 이상이고 부호가 방향을 뜻하지 않아 뺀다(is_direction_metric).
DIRECTION_METRIC_WORD = "차이"
# 지표 이름 속 % 수치(95% 구간·25% 값·75% 값)는 이 말이 바로 뒤에 올 때만 인용으로 본다(ROC-207).
NAME_PERCENT_FOLLOW = re.compile(r"\s*(?:값|구간)")

# ── 항목별 판정 검사(judgement, ROC-206) ──
# ponytail: 낱말 목록 기반이라 다른 말로 풀어 쓴 표현은 놓친다. 오탐(멀쩡한 리포트를 실패시킴)을 피하려고 목록을 좁게 두고
#   '아직·어렵·없' 같은 말이 있으면 넘긴다. 의미 판단(LLM 검사)은 평가 ROC-99 결과를 보고 정한다.
# 문장 끝: 마침표·물음표·느낌표 뒤의 공백. 앞이 숫자면(목록 번호 '1. ') 나누지 않고, 소수(9.3%)는 뒤에 공백이 없어 안 나뉜다.
SENTENCE_END = re.compile(r"(?<=[^\d\s][.!?])\s+")
# 항목별 최대 문장 수. next는 항목마다 본다.
MAX_SENTENCES = {"conclusion": 2, "summary": 3, "next": 1}
# sample 코드의 한국어 이름. 사유는 재시도 때 LLM이 읽으므로 코드 대신 이 이름을 쓴다(프롬프트가 코드를 글에 쓰지 말라고 한다).
SAMPLE_LABELS = {
    "insufficient": "판정 보류",
    "preliminary": "예비",
    "judgeable": "판정 가능",
}
# 판정 보류일 때 conclusion에 있어야 하는 표본 부족·추가 수집·판단 유보 말
SAMPLE_SHORT_MENTION = re.compile(
    r"부족|충분하지 않|소표본|미만|적[어은습고]|모자|보류|미루|미룹|이르|이릅|더 (?:많|모|수집|확보)|모은 뒤"
)
# 예비면 conclusion에 있어야 하는 말
PRELIMINARY_WORDS = re.compile(r"예비|잠정")
# 판정 가능이면 conclusion에 없어야 하는 말. '예비 구매자·예비 고객'은 대상이 아니다.
PRELIMINARY_CLAIM = re.compile(r"(?:예비|잠정)(?!\s*(?:구매자|고객))")
# 판정 가능이면 limit·risk에 쓰면 안 되는 표본 부족 말
SAMPLE_SHORTAGE = re.compile(r"표본[^.,]{0,6}?(?:부족(?!하지)|적[어은다고습]|모자라)")
# 다른 기업 테스트 상품(같은 카테고리 다른 테스트 상품 평균, 공통 ADR-060)을 가리키는 말. 지표 이름에서도 찾는다.
PEER_WORDS = re.compile(r"다른\s*(?:기업|테스트\s*상품)")
# 같은 문장에 있으면 표본 검사에서 넘기는 말: 부정, 하위 집단·주별 언급(고객군 이름도 넘긴다)
SAMPLE_SKIP_WORDS = re.compile(
    r"아니|않|군|집단|세부|세그먼트|그룹|일부|별|교차|하위|나누|나눠"
)
# 표본 부족 말과 같은 구에 있으면 이 상품 표본 얘기다. 다른 테스트 상품 평균의 표본 얘기로 넘기지 않는다(ROC-236).
OWN_SAMPLE_WORDS = re.compile(r"이\s*(?:테스트\s*)?상품|전체")
# 이 코드인 category·price 카드는 판정하지 않은 것이라 카드 없음과 같게 본다(ROC-207). price no_signal은 가격 점검을 요구하지 않는다.
CATEGORY_UNJUDGED = (None, "insufficient")
PRICE_NO_CHECK = (None, "insufficient", "no_signal")
# category 카드가 없을 때: 카테고리·기존 상품과 반응을 비교한 문장
CATEGORY_WORDS = re.compile(r"카테고리|기존 상품")
REACTION_WORDS = re.compile(r"반응|전환")
COMPARE_WORDS = re.compile(r"높|낮|비슷|유사|웃돌|밑돌|못 미")
# price 카드가 없을 때: 조정 말이 '가격'에 붙어 있을 때만 본다(가격을 [한 낱말] 낮추…, 가격 인하·실험…)
PRICE_CHANGE = re.compile(
    r"가격[을를]\s*(?:\S+\s+)?(?:낮추|낮춘|올리|올려|올린|인하|인상|조정|할인)"
    r"|가격\s*(?:인하|인상|조정|할인|실험|테스트|민감도)"
)
# 가격 조정 말 바로 뒤에 오면 조정을 권하지 않고 다른 일을 앞세운 문장이다(가격 조정보다는…, 가격을 조정하기보다…, 가격 조정 필요성은 낮습니다).
PRICE_CHANGE_ASIDE = re.compile(
    r"(?:하기|기|하는\s*것|는\s*것)?\s*(?:보다|보단|대신)|\s*필요성"
)
# 가격을 정하는 문장: 원·% 수치 뒤 같은 구 안에서 낮추·인하·올리·인상·조정(가격을 2,000원 수준으로 낮추세요, 25% 인하).
# 사이에 '가격'·'낮'·'높'이 끼면 위치 설명 뒤 다른 말이라 보지 않는다(7.3% 낮은 편이라 가격 조정 필요성은…).
# ponytail: 수치가 붙은 경우만 본다. '중앙값 수준으로 낮추세요'처럼 수치 없이 정하는 문장은 놓친다(오탐 방지).
PRICE_SETTING = re.compile(
    r"\d[\d,]*(?:\.\d+)?\s*(?:원|%)(?:(?!가격|낮|높)[^.!?,;\n]){0,15}?(?:낮추|낮춰|낮춘|올리|올려|올린|인하|인상|조정)"
)
# 판정하지 않았다·말하기 어렵다·단정하기 이르다처럼 판단을 미루는 문장. category·price 검사는 이 문장을 넘긴다.
HEDGE_WORDS = re.compile(r"아직|않|어렵|없|전이|전에|이르|이릅|단정|모르|불확실")
# next에 쓰면 안 되는 검증이 아닌 일(판촉 실행). '마케팅'은 '마케팅 문구 비교' 같은 검증 문장에도 나와 넣지 않는다.
NOT_VERIFICATION = ("쿠폰", "광고", "프로모션", "인플루언서")
# 같은 문장에 있으면 넘기는 말: 판촉을 빼는 말, 문구 비교(상세 페이지 문구를 바꿔 보는 검증)
NOT_VERIFICATION_SKIP = re.compile(r"없이|않|빼고|문구")
# next에 쓰면 안 되는 가상 쇼핑몰 밖 검증(ROC-248). '실제 구매·결제'를 확인할 곳으로 쓴 말만 본다:
# 실제 구매로·실제 구매에서·실제 결제 데이터로·실제 구매 상황에서. '실제 구매와 다를 수 있으므로'·'실제 결제가 없는'·
# '실제 구매 대신' 같은 주의 문구는 넘긴다(limit·risk의 주의 문구가 next로 옮겨 와도 재시도가 나지 않게).
# ponytail: '실제 구매에서는 다를 수 있으므로'는 막히고, '실제 판매·매출', '오프라인'처럼 다른 말로 쓴 밖 검증은 놓친다. 평가에서 나온 말만 넣었다.
OUTSIDE_MALL = re.compile(
    r"(실제\s*(?:구매|결제))(?:\s*(?:상황|데이터|환경|단계))?\s*(?:으로|로|에서)"
)
# 글 항목·next에 쓰면 안 되는 한자(CJK 통합 한자, 확장 A, 호환 한자). evidence.metric은 집계 이름 그대로라 보지 않는다(ROC-248).
HANJA = re.compile("[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
# 추이가 하락으로 판정되지 않았을 때(변화 판정 없음·판정 보류·비교 불가·카드 없음) 내려간 것으로 읽히는 말(ROC-218).
# '낮아'는 '반응이 낮아 …'(낮아서)와 겹쳐 '낮아지·낮아졌·낮아집' 같은 활용형만 본다.
TREND_NOT_FALLING = (None, "insufficient", "not_comparable", "flat")
FALLING_WORDS = re.compile(
    r"하락|감소|하향|둔화|약세|내림세|악화|꺾"
    r"|떨어[지져졌진질집]|낮아[지져졌진질집]|줄어[들드든듦듭]|줄었|줄고|내려[가갔간갈갑오왔온]"
)
# 하락 말이 붙은 구에서 전환·반응·추이를 말할 때만 본다. '조회 수·가상 구매 수가 줄었다'처럼 추이 판정(전환율 구간 비교)
# 밖의 지표는 넘기고, '조회 수는 줄었고 전환율은 …'처럼 다른 구의 전환율도 하락 말의 주어로 보지 않는다.
FALLING_SUBJECT = re.compile(r"전환|추이|반응|수요|흐름|추세")
# 하락 말 앞쪽 구의 시작: 대조 뒤(줄었지만 …)나 문장 부호 뒤. 소수점(12.5%)의 마침표에서는 끊지 않는다.
FALLING_CLAUSE_START = re.compile(r"지만|는데|으나|\.(?!\d)|[!?;\n]")
# 그 안을 다시 연결어미(그대로이고 …, 22%였고 …, 높았으며 …)로 나눈다. 명사 끝 '고 '(광고 없이)도 끊기지만
# 끊긴 구에 주어가 없으면 바로 앞 구의 주어를 이어 받으므로(falling_subject) 놓치지 않는다.
FALLING_LINK = re.compile(r"[고며]\s")
# 추이 판정 밖의 다른 지표 주어(조회 수·가상 구매 수·구매자). 이 말이 있으면 앞 구의 주어를 이어 받지 않는다.
OTHER_METRIC = re.compile(r"조회|구매\s*(?:수|건|자)")
# % 수치는 전환율로 본다(조회·구매 수는 회·건·명). 다른 지표나 가격·부담과 함께 나오면 보지 않는다(가격 차이 7.3%).
PERCENT_NOT_RATE = re.compile(r"조회|구매\s*(?:수|건|자)|가격|부담")
# 하락 말 바로 앞이 가격·부담(조사 포함)이면 전환·반응이 아니라 가격 이야기다(가격 하락 시, 가격이 내려갈 때, 부담 감소로).
FALLING_NOT_REACTION = re.compile(r"(?:가격|부담)[이가을를의은는]?\s*$")
# 하락 말 바로 뒤가 가능성이면 하락 판정 단정이 아니다(줄어들 수 있습니다, 감소할 수도, 낮아질 가능성, 떨어질 여지, 하락 우려).
FALLING_POSSIBLE = re.compile(r"[할될]?\s*(?:수도?\s*있|가능성|여지|우려)")
# 하락 말 뒤부터 문장 끝(또는 '지만'·'는데'·'으나'·과거형 연결어미 전)까지 이 말이 있으면 하락을 부정·유보하거나 묻는 문장이다
# (하락으로 판정하지 않았습니다, 하락 여부, 낮아지는지 확인, 보기는 이릅니다). '낮아졌지만 … 판정하지 않았습니다'는 넘기지 않는다.
# ponytail: 낱말 목록이라 '첫 주보다 낮습니다'처럼 움직임 말 없이 비교한 문장은 놓친다(프롬프트로 막는다).
#   부정이 다른 서술어에 붙은 문장('전환율이 하락해 수요가 없습니다')도 넘긴다.
FALLING_NEGATION = re.compile(
    r"않|아니|아닌|없|어렵|여부|는지|인지|이르|이릅|모르|모릅|단정"
)
# 과거형 연결어미(하락했고·줄었으며·내려갔고)에서도 끊는다. 그 뒤의 부정은 다른 서술어에 붙은 것이다.
# 현재형(낮아지고 있는지, 하락하고)과 '하락했다고'의 '다고'는 끊지 않는다.
# 하락 말의 마지막 글자부터 맞춰 본다(줄었|고, 떨어졌|고). falling()이 그 글자를 넣어 자른다.
FALLING_CONTRAST = re.compile(
    r"지만|는데|으나|(?:했|졌|었|였|됐|갔|왔)(?:고|으며)|\.(?!\d)|[!?;\n]"
)


@dataclass(frozen=True)
class Number:
    value: Decimal
    unit: str | None  # %p, %, 명, 건, 원, 배. 단위가 없으면 None
    text: str  # 문장에 쓰인 그대로(실패 사유에 씀)
    start: int = 0  # prepare()한 문장 안의 위치
    end: int = 0
    sign: str | None = (
        None  # 숫자 바로 앞에 붙은 부호(공백 0~1칸 건너뜀). 범위 표기의 하이픈은 None
    )


@dataclass
class InsightValidation:
    checks: dict[str, str] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    insight: Insight | None = None

    @property
    def passed(self) -> bool:
        return all(result == PASS for result in self.checks.values())


def validate_insight(reply: str, agent_input: dict) -> InsightValidation:
    """에이전트 응답(JSON 문자열)을 검사한다. 스키마에 실패하면 나머지 검사는 하지 않는다."""
    result = InsightValidation()
    try:
        result.insight = Insight.model_validate_json(reply or "")
    except ValidationError as exc:
        result.checks["schema"] = FAIL
        result.reasons.extend(schema_reasons(exc))
        return result
    result.checks["schema"] = PASS

    plain = strip_emphasis(result.insight)
    for name, check in (
        ("numbers", check_numbers),
        ("bannedPhrases", check_banned_phrases),
        ("smallSample", check_small_sample),
        ("judgement", check_judgement),
    ):
        reasons = check(plain, agent_input)
        result.checks[name] = FAIL if reasons else PASS
        result.reasons.extend(reasons)
    return result


def strip_emphasis(insight: Insight) -> Insight:
    """글 항목 6개와 next 각 항목에서 강조 `**`만 지운 사본. 별표 하나(`*`)와 evidence는 그대로 둔다."""
    update = {
        name: getattr(insight, name).replace("**", "") for name in SENTENCE_FIELDS
    }
    update["next"] = [text.replace("**", "") for text in insight.next]
    return insight.model_copy(update=update)


def schema_reasons(exc: ValidationError) -> list[str]:
    """실패한 필드 위치와 오류 종류만 남긴다. ValidationError 메시지에는 응답 원문이 들어가 로그·결과에 남기지 않는다."""
    errors = exc.errors(include_input=False, include_url=False)
    return [
        f"schema: {'.'.join(map(str, e['loc'])) or '(root)'} {e['type']}"
        for e in errors
    ]


def check_numbers(insight: Insight, agent_input: dict) -> list[str]:
    """evidence는 지표 이름과 값을, 문장 항목은 문장 속 수치가 허용 값에 있는지 대조한다. 실패 사유 목록을 돌려준다."""
    metrics: dict = agent_input.get(METRICS_KEY, {})
    reasons = []

    for item in insight.evidence:
        if item.metric not in metrics:
            reasons.append(f"numbers: 집계에 없는 근거 지표 '{item.metric}'")
        elif not same_value(item.value, metrics[item.metric]):
            reasons.append(
                f"numbers: 근거 지표 '{item.metric}' 값 다름(인용 {item.value}, 집계 {metrics[item.metric]})"
            )

    allowed = allowed_numbers(agent_input)
    any_unit = set().union(*allowed.values())
    directional = direction_metrics(metrics)
    others = allowed_numbers(agent_input, skip_direction=True)
    name_percents = metric_name_percents(metrics)
    for name, sentence in sentences(insight):
        text = prepare(sentence)
        numbers = extract_numbers(sentence)
        for index, number in enumerate(numbers):
            if (
                number.unit == "%"
                and number.value in name_percents
                and NAME_PERCENT_FOLLOW.match(text, number.end)
            ):
                continue  # 지표 이름(75% 값)을 인용한 것이라 값·방향 대조 대상이 아니다.
            candidates = allowed.get(number.unit, set()) if number.unit else any_unit
            if number.value not in candidates:
                reasons.append(f"numbers: {name}에 집계에 없는 수치 '{number.text}'")
            if number.sign:
                reasons.append(
                    f"numbers: {name}에 부호를 붙인 수치 '{number.sign}{number.text}'"
                )
                continue
            reasons += check_direction(name, text, numbers, index, directional, others)
    return reasons + check_peer_evidence(insight, metrics)


def check_peer_evidence(insight: Insight, metrics: dict) -> list[str]:
    """다른 테스트 상품 평균 지표의 값을 그 평균을 말하는 문장에 인용했으면 그 지표가 evidence에도 있어야 한다(ROC-236 완료 기준).

    ponytail: 항목(필드) 단위로 본다. PEER_WORDS가 있는 항목에 값·단위가 같은 수치가 있으면 인용으로 본다.
    PEER_WORDS가 없는 다른 항목에서 값만 인용하면 놓친다.
    """
    peers = {name: v for name, v in metrics.items() if PEER_WORDS.search(name)}
    cited = {item.metric for item in insight.evidence}
    reasons = []
    for field_name, sentence in sentences(insight):
        if not PEER_WORDS.search(unicodedata.normalize("NFC", sentence)):
            continue
        numbers = {(n.value, n.unit) for n in extract_numbers(sentence)}
        reasons += [
            f"numbers: {field_name}에 인용한 '{name}'를 evidence에도 넣어야 함"
            for name, value in peers.items()
            if name not in cited
            and (abs(to_decimal(value)), metric_unit(name)) in numbers
        ]
    return list(dict.fromkeys(reasons))


def metric_name_percents(metrics: dict) -> set[Decimal]:
    """지표 이름 속 % 수치(95% 구간의 95, 75% 값의 75). 이름 속 다른 숫자(100g 등)는 넣지 않는다."""
    return {
        number.value
        for name in metrics
        for number in extract_numbers(name)
        if number.unit == "%"
    }


def direction_metrics(metrics: dict) -> dict[tuple[Decimal, str | None], dict]:
    """방향 지표(이름에 '차이'가 있고 값이 0이 아닌 것)를 (|값|, 단위) → {지표 이름: 값}으로 모은다.

    %p 지표(핵심 타깃 1·2위 전환율 차이)는 늘 0 이상이라 부호가 방향을 뜻하지 않아 넣지 않는다(is_direction_metric, ROC-239).
    """
    found: dict[tuple[Decimal, str | None], dict] = {}
    for name, value in metrics.items():
        if is_direction_metric(name) and to_decimal(value) != 0:
            key = (abs(to_decimal(value)), metric_unit(name))
            found.setdefault(key, {})[name] = value
    return found


def is_direction_metric(name: str) -> bool:
    """값의 부호가 낮다·높다 방향을 뜻하는 지표인지. 이름에 '차이'가 있고 %p 지표가 아니면 그렇다."""
    return DIRECTION_METRIC_WORD in name and metric_unit(name) != "%p"


def check_direction(
    name: str,
    text: str,
    numbers: list[Number],
    index: int,
    directional: dict[tuple[Decimal, str | None], dict],
    others: dict[str | None, set[Decimal]],
) -> list[str]:
    """방향 지표의 |값|·단위와 같은 수치는 '낮다·높다' 방향이 값의 부호와 맞아야 한다.

    한계(건너뛰는 경우): 단위가 없는 수치, 방향 아닌 같은 단위 허용 값에도 있는 값, 방향이 다른 방향 지표 둘에 같은 |값|이 있는 값.
    """
    number = numbers[index]
    metrics = directional.get((number.value, number.unit)) if number.unit else None
    if not metrics or number.value in others.get(number.unit, set()):
        return []
    expected = {"낮" if to_decimal(v) < 0 else "높" for v in metrics.values()}
    if len(expected) != 1:
        return []
    (expected_word,) = expected
    metric, value = next(iter(metrics.items()))
    previous_end = numbers[index - 1].end if index else 0
    next_start = numbers[index + 1].start if index + 1 < len(numbers) else len(text)
    after = clause(text[number.end : next_start], first=True)
    before = clause(text[previous_end : number.start], first=False)
    found = direction_of(after) or direction_of(before)
    if found is None:
        return [f"numbers: {name}의 '{number.text}'는 방향 없이 쓴 차이 수치"]
    if found != expected_word:
        return [
            f"numbers: {name}의 '{number.text}'는 '{metric}'({value})라 '{expected_word}다' 쪽으로 써야 함"
        ]
    return []


def clause(text: str, first: bool) -> str:
    """숫자 뒤쪽(first=True)은 구 끝 전까지, 앞쪽은 마지막 구 끝 뒤부터를 돌려준다."""
    ends = [i for i, ch in enumerate(text) if ch in CLAUSE_END]
    if first:
        return text[: ends[0]] if ends else text
    return text[ends[-1] + 1 :] if ends else text


def direction_of(text: str) -> str | None:
    """구 안에서 먼저 나온 방향 말로 '낮'·'높'을 정한다. 방향 말이 없으면 None."""
    low, high = LOW_WORDS.search(text), HIGH_WORDS.search(text)
    if low and high:
        return "낮" if low.start() < high.start() else "높"
    if low:
        return "낮"
    return "높" if high else None


def check_banned_phrases(insight: Insight, agent_input: dict) -> list[str]:
    """모든 문장 항목에서 금지 표현을 찾는다. 공백을 모두 뺀 문장에 공백을 뺀 표현이 있으면 실패다. 부정문도 실패다.

    한자가 섞인 문장도 실패다(ROC-248). 사유에는 걸린 한자만 넣는다.
    """
    phrases = {phrase: squash(phrase) for phrase in all_banned_phrases()}
    reasons = []
    for name, sentence in sentences(insight):
        squashed = squash(sentence)
        reasons += [
            f"bannedPhrases: {name}에 금지 표현 '{phrase}'"
            for phrase, key in phrases.items()
            if key in squashed
        ]
        if found := "".join(dict.fromkeys(HANJA.findall(sentence))):
            reasons.append(f"bannedPhrases: {name}에 한자 '{found}'. 한글로 써야 함")
    return reasons


def squash(text: str) -> str:
    """NFC로 정규화하고 공백 문자(띄어쓰기·줄바꿈·NBSP 등 정규식 \\s)를 모두 뺀다.

    ADR 결정 3-2보다 넓힘(제로폭 문자 우회 방지): 제로폭 문자(ZERO_WIDTH)도 뺀다.
    """
    squashed = re.sub(r"\s+", "", unicodedata.normalize("NFC", text))
    return ZERO_WIDTH.sub("", squashed)


def check_small_sample(insight: Insight, agent_input: dict) -> list[str]:
    """소표본 고객군은 limit·next에서만 말할 수 있다. evidence 지표나 다른 문장 항목에 나오면 실패다."""
    small = small_sample_groups(agent_input)
    groups = known_groups(agent_input)
    reasons = []
    for item in insight.evidence:
        if metric_group(item.metric, small):
            reasons.append(
                f"smallSample: 근거 지표 '{item.metric}'는 소표본 고객군 지표"
            )
    for name, sentence in sentences(insight):
        if name.startswith(SMALL_SAMPLE_ALLOWED):
            continue
        reasons += [
            f"smallSample: {name}에 소표본 고객군 '{group}'"
            for group in find_groups(sentence, groups)
            if group in small
        ]
    return reasons


def check_judgement(insight: Insight, agent_input: dict) -> list[str]:
    """항목마다 서버 판정과 어긋나지 않는지, 문장 수가 맞는지 본다. 사유에는 항목 이름과 걸린 낱말을 넣는다(TC-AI-021~027)."""
    candidates = key_target_candidates(agent_input)
    groups = known_groups(agent_input)
    reasons = [
        f"judgement: target에 핵심 타깃 후보가 아닌 고객군 '{group}'"
        for group in find_groups(insight.target, groups)
        if group not in candidates
    ]
    codes = card_codes(agent_input)
    sample = (
        "insufficient"
        if agent_input.get("smallSample") is True
        else codes.get("sample")
    )
    has_peer = any(
        PEER_WORDS.search(metric) for metric in agent_input.get(METRICS_KEY, {})
    )
    reasons += sample_reasons(insight, sample, groups, has_peer)
    for name, sentence in sentences(insight):
        field_name = name.split("[")[0]
        parts = split_sentences(sentence)
        limit = MAX_SENTENCES.get(field_name)
        if limit and len(parts) > limit:
            reasons.append(
                f"judgement: {name}은(는) {limit}문장 이하여야 함({len(parts)}문장)"
            )
        for part in parts:
            if codes.get("trend") in TREND_NOT_FALLING and (words := falling(part)):
                reasons.append(
                    f"judgement: {name}에 기간 추이 하락 판정 없이 내려간 것으로 읽히는 말({words})"
                )
            if (
                codes.get("category") in CATEGORY_UNJUDGED
                and field_name in ("conclusion", "risk")
                and (words := category_comparison(part))
            ):
                reasons.append(
                    f"judgement: {name}에 카테고리 대비 판정 없이 카테고리·기존 상품과 반응을 비교함({words})"
                )
            if not has_peer and (words := peer_comparison(part)):
                reasons.append(
                    f"judgement: {name}에 다른 테스트 상품 평균 없이 다른 테스트 상품과 비교함({words})"
                )
            if (
                codes.get("price") in PRICE_NO_CHECK
                and field_name in ("improve", "next")
                and (words := price_change(part))
            ):
                reasons.append(
                    f"judgement: {name}에 가격을 먼저 점검하라는 판정 없이 가격 조정·가격 실험을 권함({words})"
                )
            # 위 사유가 이미 붙은 문장에는 같은 말로 사유를 하나 더 붙이지 않는다.
            elif field_name in ("improve", "next") and (words := price_setting(part)):
                reasons.append(
                    f"judgement: {name}에 가격을 정하는 말({words}). 가격은 점검할 방향만 쓴다"
                )
            if field_name == "next" and not NOT_VERIFICATION_SKIP.search(part):
                reasons += [
                    f"judgement: {name}에 가상 쇼핑몰 검증이 아닌 일 '{word}'"
                    for word in NOT_VERIFICATION
                    if word in part
                ]
            if field_name == "next" and (found := OUTSIDE_MALL.search(part)):
                reasons.append(
                    f"judgement: {name}에 가상 쇼핑몰 밖 검증 '{found.group(1)}'. 가상 쇼핑몰의 조회·가상 구매로 확인할 일만 쓴다"
                )
    return reasons


def sample_reasons(
    insight: Insight, sample: str | None, groups: list[str], has_peer: bool = False
) -> list[str]:
    """sample 코드와 conclusion·limit·risk가 맞는지 본다. sample 카드가 없으면 보지 않는다.

    has_peer(다른 테스트 상품 평균 지표가 있음)면 그 평균의 표본이 적다는 문장(ADR-060 결정 4가 요구)은 넘긴다(peer_sample_note).
    """
    mismatch = (
        f"judgement: {{}}이(가) 표본 판정({SAMPLE_LABELS.get(sample)})과 어긋남: {{}}"
    )
    if sample == "insufficient" and not SAMPLE_SHORT_MENTION.search(insight.conclusion):
        return [mismatch.format("conclusion", "표본이 부족해 더 모아야 한다고 써야 함")]
    if sample == "preliminary" and not PRELIMINARY_WORDS.search(insight.conclusion):
        return [mismatch.format("conclusion", "예비 결과라고 밝혀야 함")]
    if sample != "judgeable":
        return []
    reasons = []
    for part in split_sentences(insight.conclusion):
        claim = PRELIMINARY_CLAIM.search(part)
        if claim and not re.search(r"아니|아닌|아닙|않", part):
            reasons.append(
                mismatch.format("conclusion", f"'{claim.group()}'를 쓰지 않아야 함")
            )
    for name in ("limit", "risk"):
        for part in split_sentences(getattr(insight, name)):
            shortage = SAMPLE_SHORTAGE.search(part)
            if (
                shortage
                and not SAMPLE_SKIP_WORDS.search(part)
                and not find_groups(part, groups)
                and not (has_peer and peer_sample_note(part, shortage))
            ):
                reasons.append(
                    mismatch.format(
                        name,
                        f"'{shortage.group()}'처럼 전체 표본이 부족하다고 쓰지 않아야 함",
                    )
                )
    return reasons


def peer_sample_note(sentence: str, shortage: re.Match) -> bool:
    """다른 테스트 상품 평균의 표본이 적다는 문장인지. 문장에 PEER_WORDS가 있고, 표본 부족 말의 구에 이 상품·전체가 없으면 그렇다.

    ponytail: 구는 CLAUSE_END(쉼표·마침표 등)로만 나눈다. '다른 테스트 상품과 달리, 표본이 부족합니다'처럼 쉼표로 떨어진 이 상품 얘기는 놓친다.
    """
    if not PEER_WORDS.search(sentence):
        return False
    before = clause(sentence[: shortage.start()], first=False)
    after = clause(sentence[shortage.end() :], first=True)
    return not OWN_SAMPLE_WORDS.search(before + shortage.group() + after)


def card_codes(agent_input: dict) -> dict[str, str | None]:
    """판정 카드 key → judgement.code. 카드가 없는 key는 들어 있지 않다."""
    return {
        card.get("key"): (card.get("judgement") or {}).get("code")
        for card in agent_input.get("judgements", [])
    }


def split_sentences(text: str) -> list[str]:
    return [part for part in SENTENCE_END.split(text.strip()) if part]


def category_comparison(sentence: str) -> str | None:
    """카테고리와 반응을 비교한 문장이면 걸린 낱말('카테고리'·'반응'·'높'), 아니면 None."""
    found = [
        p.search(sentence) for p in (CATEGORY_WORDS, REACTION_WORDS, COMPARE_WORDS)
    ]
    if not all(found) or HEDGE_WORDS.search(sentence):
        return None
    return "·".join(f"'{m.group()}'" for m in found)


def peer_comparison(sentence: str) -> str | None:
    """다른 테스트 상품·다른 기업과 높다·낮다·비슷하다로 비교한 문장이면 걸린 낱말, 아니면 None. 판단을 미루는 말이 있으면 넘긴다."""
    found = [p.search(sentence) for p in (PEER_WORDS, COMPARE_WORDS)]
    if not all(found) or HEDGE_WORDS.search(sentence):
        return None
    return "·".join(f"'{m.group()}'" for m in found)


def falling(sentence: str) -> str | None:
    """전환·반응이 내려갔다고 읽히는 문장이면 걸린 말('하락'), 아니면 None.

    하락 말이 붙은 구에 전환·반응이 없는 문장, 가격·부담에 붙은 하락 말, 가능성(~ㄹ 수 있다·가능성·여지·우려),
    하락 말 뒤 같은 구의 부정·유보·물음은 넘긴다.
    """
    for found in FALLING_WORDS.finditer(sentence):
        before = sentence[: found.start()]
        if FALLING_NOT_REACTION.search(before):
            continue
        if FALLING_POSSIBLE.match(sentence[found.end() :]):
            continue
        # 마지막 글자를 넣어 자르고 뺀다: '줄었고'의 '었고'에서 끊기게
        after = FALLING_CONTRAST.split(sentence[found.end() - 1 :], maxsplit=1)[0][1:]
        if not falling_subject(before, found.group() + after):
            continue
        if not FALLING_NEGATION.search(after):
            return f"'{found.group()}'"
    return None


def falling_subject(before: str, rest: str) -> bool:
    """하락 말(rest는 하락 말부터 구 끝까지)의 주어가 전환·반응인지. before는 하락 말 앞의 문장이다.

    하락 말이 붙은 구에 주어 낱말이나 % 수치가 있으면 본다. 없으면 연결어미로 끊긴 바로 앞 구의 주어를 이어 받는다
    ('반응은 … 높았으며 이후 감소했습니다'). 어느 쪽에든 조회 수·구매 수가 있으면 이어 받지 않는다('조회 수는 줄었고 …').
    """
    parts = FALLING_LINK.split(FALLING_CLAUSE_START.split(before)[-1])
    clause = parts[-1] + rest
    if FALLING_SUBJECT.search(clause) or (
        "%" in clause and not PERCENT_NOT_RATE.search(clause)
    ):
        return True
    if len(parts) < 2 or OTHER_METRIC.search(clause) or OTHER_METRIC.search(parts[-2]):
        return False
    return bool(FALLING_SUBJECT.search(parts[-2]))


def price_change(sentence: str) -> str | None:
    """가격 조정·실험을 권한 문장이면 걸린 말('가격을 10% 낮추'), 아니면 None.

    판단을 미루는 말이 있거나, 조정 말 바로 뒤에 '보다·대신·필요성'이 오면 권한 것으로 보지 않는다.
    """
    if HEDGE_WORDS.search(sentence):
        return None
    for found in PRICE_CHANGE.finditer(sentence):
        if not PRICE_CHANGE_ASIDE.match(sentence, found.end()):
            return f"'{found.group()}'"
    return None


def price_setting(sentence: str) -> str | None:
    """가격을 얼마로 바꾸라고 정한 문장이면 걸린 말('2,000원 수준으로 낮추'), 아니면 None. 판정과 상관없이 본다."""
    if "가격" not in sentence or HEDGE_WORDS.search(sentence):
        return None
    for found in PRICE_SETTING.finditer(sentence):
        if not PRICE_CHANGE_ASIDE.match(sentence, found.end()):
            return f"'{found.group()}'"
    return None


def sentences(insight: Insight) -> list[tuple[str, str]]:
    """(항목 이름, 문장) 목록. next는 맨 앞 목록 번호를 뗀다."""
    items = [(name, getattr(insight, name)) for name in SENTENCE_FIELDS]
    items += [
        (f"next[{i}]", LIST_NUMBER.sub("", text, count=1))
        for i, text in enumerate(insight.next)
    ]
    return items


def prepare(text: str) -> str:
    """NFC로 정규화하고 ISO 날짜·연령대·순위 표기를 같은 길이의 공백으로 가린다(수치 위치가 바뀌지 않게)."""
    text = unicodedata.normalize("NFC", text)

    def mask(match: re.Match) -> str:
        return " " * len(match.group())

    return RANK.sub(mask, AGE_GROUP.sub(mask, ISO_DATE.sub(mask, text)))


def extract_numbers(text: str) -> list[Number]:
    """문장에서 수치를 뽑는다. ISO 날짜와 연령대·순위 표기는 뺀다. 한글 수사(두 배)는 수치로 보지 않는다.

    숫자 바로 앞(공백 0~1칸)의 부호는 sign에 담는다. 부호 앞이 숫자·단위면 범위 표기라 부호가 아니다(5-10%).
    값은 부호와 상관없이 절댓값이다. 허용 값을 뽑을 때는 sign을 보지 않는다.
    """
    text = prepare(text)
    return [
        Number(
            value=Decimal(integer.replace(",", "") + (fraction or "")),
            unit=UNITS[re.sub(r"\s", "", unit).lower()] if unit else None,
            text=match.group(0),
            start=match.start(),
            end=match.end(),
            sign=sign_before(text, match.start()),
        )
        for match in NUMBER.finditer(text)
        for integer, fraction, unit in [match.groups()]
    ]


def sign_before(text: str, start: int) -> str | None:
    pos = start - 1
    if pos >= 0 and text[pos] == " ":
        pos -= 1
    if pos < 0 or text[pos] not in SIGNS:
        return None
    before = text[:pos].rstrip()
    if before and (before[-1].isdigit() or before[-1] in RANGE_BEFORE):
        return None
    return text[pos]


def allowed_numbers(
    agent_input: dict, skip_direction: bool = False
) -> dict[str | None, set[Decimal]]:
    """문장에 쓸 수 있는 수치를 단위별로 모은다: metrics 값, judgements[].basis의 수치, smallSampleRule의 수치.

    문장 수치는 부호를 떼고 뽑으므로(ADR 결정 2-3) metrics 값도 절댓값으로 담는다(-5 → 5).
    부호(높다·낮다 방향)는 여기서 보지 않는다. 방향은 check_direction이 방향 지표(이름에 '차이')에 대해서만 본다.
    skip_direction=True면 방향 지표를 빼고 모은다(방향 아닌 다른 허용 값에도 같은 값이 있는지 볼 때).
    %p 지표는 방향 지표가 아니라 이때도 담는다(is_direction_metric, ROC-239).
    이때 basis 수치 중 방향 지표의 |값|·단위와 같은 것도 뺀다. price basis가 '가격 차이 18.2%'처럼 그 값을 되풀이해
    방향 검사가 늘 꺼지는 것을 막는다(ROC-207). 지표 이름 속 % 수치는 check_numbers가 따로 본다.
    """
    allowed: dict[str | None, set[Decimal]] = {}

    def add(value: Decimal, unit: str | None) -> None:
        allowed.setdefault(unit, set()).add(value)

    metrics = agent_input.get(METRICS_KEY, {})
    for name, value in metrics.items():
        if skip_direction and is_direction_metric(name):
            continue
        add(abs(to_decimal(value)), metric_unit(name))
    echoes = set(direction_metrics(metrics)) if skip_direction else set()
    texts = [card.get("basis", "") for card in agent_input.get("judgements", [])]
    texts.append(agent_input.get("smallSampleRule", ""))
    for text in texts:
        for number in extract_numbers(text):
            if (number.value, number.unit) not in echoes:
                add(number.value, number.unit)
    return allowed


def metric_unit(name: str) -> str | None:
    """지표 이름으로 단위를 정한다(명세 4절). 이름 끝의 (%p)·(%)·(원)·(배)가 단위이고, 사람 수는 …자 수, 건수는 조회 수·가상 구매 수다.

    이름 끝에 단위 괄호가 없으면 아래 이름 끝으로 정하고, 어느 쪽도 아니면 단위 없음이다.
    """
    for mark in ("%p", "%", "원", "배"):
        if name.endswith(f"({mark})"):
            return mark
    if name.endswith(("고유 조회자 수", "고유 가상 구매자 수", "고유 노출자 수")):
        return "명"
    if name.endswith(("조회 수", "가상 구매 수")):
        return "건"
    return None


def same_value(cited: float, actual: float) -> bool:
    """표기 차이(15와 15.0)만 같은 값으로 본다. 허용 오차는 없다."""
    return to_decimal(cited) == to_decimal(actual)


def to_decimal(value: float) -> Decimal:
    # float를 바로 Decimal로 바꾸면 2진 오차(14.6 → 14.599…)가 붙으므로 문자열을 거친다.
    return Decimal(str(value))
