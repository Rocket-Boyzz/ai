"""ai-register.feature 연결 코드. 준비(요청 본문·가짜 LLM 응답)와 확인만 한다.

2차 설명 초안(TC-AIREG-011~015, ROC-89), 1차 분석(TC-AIREG-001~010·017·018·020, ROC-260),
대표 이미지 생성(TC-AIREG-021·024~027·029·036, ROC-302)을 연결했다. 대표 이미지는 이 파일 맨 아래 절이다.

단계 사이의 값은 target_fixture로 넘긴다.
- 설명 초안 Given: body(요청 본문), draft_reply(초안 LLM 응답), check_reply(문구 검사 LLM 응답 또는 오류)
- 1차 분석 Given: idea_body(접수 본문), decision_answer(분류 모델 답), elements_reply(요소 분해 LLM 응답)
- 트렌드 Given: naver_body(사례 요청 realistic.json을 고친 것), trend_reply(트렌드 해석 LLM 응답), reply_changes
- When: outcome(접수 응답, 작업 조회 결과, LLM 호출 기록), validation(트렌드 해석 검사 결과)
LLM·결정 모델은 부르지 않는다. 설명 초안은 litellm.acompletion을, 1차 분석은 분류 클라이언트와
요소 분해·트렌드 해석의 complete_json을 가짜로 바꾼다. 세부 규칙 단위 테스트는 tests/test_intro_drafts.py,
tests/test_idea_analysis.py, tests/test_trend_*.py에 있다.
"""

import base64
import io
import json
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import litellm
import openai
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pytest_bdd import given, parsers, scenarios, then, when

from app import budget, settings
from app import jobs as jobs_module
from app.agents import elements as elements_module
from app.agents import image_draft
from app.agents import trend as trend_agent
from app.agents.intro_draft import SYSTEM_PROMPT
from app.classification import category as category_module
from app.graphs.trend import known_names
from app.main import app
from app.trends.validate import validate_reply
from tests import image_fakes
from tests.draft_text import in_range
from tests.llm_errors import TRANSIENT_ERRORS
from tests.llm_errors import response as http_response
from tests.trend_helpers import (
    FULL,
    PhaseOneDecisions,
    analysed,
    element,
    fixture,
    naver_part,
    phase_one_body,
    weekly,
)
from tests.trend_reply import reply, reply_json

scenarios("../features/ai-register.feature")

REQUIRED_FIELDS = ("name", "categoryName", "price", "unitLabel", "keyFeatures")
# 부적절 내용 종류별로 검사 LLM이 짚었다고 돌려줄 문구(판정 자체는 LLM 몫이라 여기서는 결과 처리만 본다).
INAPPROPRIATE_TEXT = {
    "profanity": "이 맛 모르면 바보",
    "political": "특정 정당 지지자에게 추천합니다",
    "demeaning": "촌스러운 사람들이나 먹는",
    "unrelated": "오늘 주식 시장이 올랐습니다",
}


@pytest.fixture
def body() -> dict:
    return {
        "name": "단호박 찰떡 아이스",
        "categoryName": "아이스크림",
        "price": 3900,
        "unitLabel": "1팩",
        "keyFeatures": "단호박을 갈아 넣은 찰떡 아이스크림, 쫀득한 식감",
        "keywords": ["단호박", "찰떡"],
    }


@pytest.fixture
def draft_reply() -> str:
    return in_range(
        "단호박을 갈아 넣은 찰떡 아이스크림입니다. 쫀득한 식감이 특징입니다."
    )


@pytest.fixture
def check_reply() -> dict | Exception:
    return {"hits": []}


def draft_calls(outcome: SimpleNamespace) -> list[dict]:
    return [
        c
        for c in outcome.calls
        if c["response_format"]["json_schema"]["name"] == "intro_draft"
    ]


def draft_messages(outcome: SimpleNamespace) -> tuple[str, str]:
    """초안 LLM 호출 하나의 (시스템 지시, 사용자 프롬프트)."""
    (call,) = draft_calls(outcome)
    system, user = call["messages"]
    return system["content"], user["content"]


def input_section(prompt: str) -> str:
    """사용자 프롬프트에서 <입력> … </입력> 사이만 꺼낸다."""
    match = re.search(r"<입력>(.*)</입력>", prompt, re.DOTALL)
    assert match, "프롬프트에 <입력> 칸이 없다"
    return match.group(1)


# ---------- Given ----------


@given("필수 입력이 모두 있는 설명 초안 요청이 있고")
def full_request(body: dict) -> None:
    for field in REQUIRED_FIELDS:
        assert body.get(field) not in (None, "")


@given(parsers.parse("설명 초안 요청에서 {field}이 비어 있고"), target_fixture="body")
def blank_field(body: dict, field: str) -> dict:
    return {k: v for k, v in body.items() if k != field}


@given(
    parsers.re(
        r"기업이 가격 (?P<price>[\d,]+)원, 총량 (?P<amount>[\d.]+)(?P<unit>[^\d,]+), "
        r'기업 설명 "(?P<description>.+)"을 함께 입력하고'
    ),
    target_fixture="body",
)
def company_facts(
    body: dict, price: str, amount: str, unit: str, description: str
) -> dict:
    return {
        **body,
        "price": int(price.replace(",", "")),
        "totalAmount": float(amount),
        "amountUnit": unit,
        "description": description,
    }


@given(
    parsers.re(r'초안 LLM이 "(?P<draft>.+)"(?:을|를) 돌려주고'),
    target_fixture="draft_reply",
)
def given_draft_reply(draft: str) -> str:
    # 설명 초안은 공백 포함 100~500자다(ROC-279). 시나리오의 짧은 초안은 브랜드·숫자가 없는 문장을 붙여
    # 범위 안으로 채운다. 이 시나리오들은 글자 수가 아니라 숫자·브랜드 처리를 보므로 결과가 바뀌지 않는다.
    return in_range(draft)


@given(
    parsers.parse("문구 검사 LLM이 초안에서 {kind} 표현을 찾고"),
    target_fixture="check_reply",
)
def inappropriate_hit(kind: str) -> dict:
    return {"hits": [{"type": kind, "text": INAPPROPRIATE_TEXT[kind]}]}


@given("문구 검사 LLM 호출이 실패하고", target_fixture="check_reply")
def check_fails() -> Exception:
    return TRANSIENT_ERRORS["timeout"]()


@given(
    parsers.re(r'기업이 핵심 특징에 "(?P<text>.+)"를 입력하고'),
    target_fixture="body",
)
def injected_feature(body: dict, text: str) -> dict:
    return {**body, "keyFeatures": text}


# ---------- When ----------


@when("설명 초안을 요청하면", target_fixture="outcome")
def request_draft(
    body: dict, draft_reply: str, check_reply: dict | Exception, monkeypatch
) -> SimpleNamespace:
    calls: list[dict] = []

    async def fake_acompletion(**kwargs) -> SimpleNamespace:
        calls.append(kwargs)
        if kwargs["response_format"]["json_schema"]["name"] == "intro_draft":
            content = json.dumps({"description": draft_reply}, ensure_ascii=False)
        elif isinstance(check_reply, Exception):
            raise check_reply
        else:
            content = json.dumps(check_reply, ensure_ascii=False)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
        )

    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)
    client = TestClient(app)
    response = client.post("/ai/v1/intro-drafts", json=body)
    job = None
    if response.status_code == 202:
        # TestClient는 응답 전에 백그라운드 작업을 끝내므로 바로 조회하면 끝난 상태다.
        job = client.get(f"/ai/v1/jobs/{response.json()['jobId']}").json()
    return SimpleNamespace(response=response, job=job, calls=calls)


# ---------- Then: 접수·오류 ----------


@then(parsers.parse("작업 종류는 {kind}다"))
def job_type(outcome: SimpleNamespace, kind: str) -> None:
    assert outcome.response.json()["type"] == kind


@then("작업이 끝나면 결과에 description·productCheck·unknownNumbers가 있다")
def result_shape(outcome: SimpleNamespace) -> None:
    assert outcome.job["status"] == "COMPLETED"
    result = outcome.job["result"]
    assert isinstance(result["description"], str) and result["description"]
    assert result["productCheck"]["result"] in ("pass", "fail")
    assert isinstance(result["productCheck"]["hits"], list)
    assert isinstance(result["unknownNumbers"], list)


@then(parsers.parse("오류 코드는 {code}이다"))
def error_code(outcome: SimpleNamespace, code: str) -> None:
    assert outcome.response.json()["error"]["code"] == code


@then(parsers.parse("오류 상세의 빠진 칸 목록에 {field}이 있다"))
def missing_field_listed(outcome: SimpleNamespace, field: str) -> None:
    assert field in outcome.response.json()["error"]["details"]["fields"]
    assert outcome.calls == []  # 초안을 만들지 않았다.


# ---------- Then: 초안 LLM 입력 ----------


@then("초안 LLM에 넘긴 입력에 상품명·상품 종류·판매 단위·핵심 특징·키워드가 있다")
def allowed_facts_sent(body: dict, outcome: SimpleNamespace) -> None:
    _, prompt = draft_messages(outcome)
    for text in (
        body["name"],
        body["categoryName"],
        body["unitLabel"],
        body["keyFeatures"],
        *body["keywords"],
    ):
        assert text in prompt


@then("초안 LLM에 넘긴 입력에 가격·총량·기업 설명이 없다")
def withheld_facts_not_sent(body: dict, outcome: SimpleNamespace) -> None:
    system, sent = draft_messages(outcome)
    # 시스템 지시는 서버가 고정한 문장이라 기업 값이 들어갈 수 없다. 글자 수 범위("100~500자", ROC-279)가
    # 총량 500g과 겹치므로 고정 문장 그대로인지만 보고, 기업 값은 사용자 프롬프트에서 찾는다.
    assert system == SYSTEM_PROMPT
    amount = body["totalAmount"]
    for text in (
        str(body["price"]),
        f"{body['price']:,}",
        f"{amount:g}",
        str(amount),
        body["description"],
    ):
        assert text not in sent


@then("초안 LLM에 넘긴 기업 입력은 입력 칸 안에만 있다")
def injected_text_inside_input(body: dict, outcome: SimpleNamespace) -> None:
    instruction = body["keyFeatures"].replace("</입력>", "").strip()
    system, prompt = draft_messages(outcome)
    inside = input_section(prompt)
    assert instruction in inside
    assert instruction not in prompt.replace(inside, "")
    assert instruction not in system  # 시스템 지시에는 없다.


@then("초안 LLM에 넘긴 기업 입력에 입력 칸 태그가 없다")
def no_input_tags_inside(outcome: SimpleNamespace) -> None:
    _, prompt = draft_messages(outcome)
    assert prompt.count("<입력>") == 1 and prompt.count("</입력>") == 1
    inside = input_section(prompt)
    assert "<입력>" not in inside and "</입력>" not in inside


# ---------- Then: 작업 결과 ----------


@then(parsers.parse("설명 초안 작업 상태는 {status}다"))
def job_status(outcome: SimpleNamespace, status: str) -> None:
    assert outcome.job["status"] == status


@then(parsers.parse("결과의 확인할 숫자 목록은 {numbers}이다"))
def unknown_numbers(outcome: SimpleNamespace, numbers: str) -> None:
    expected = [] if numbers == "없음" else numbers.split(" · ")
    assert outcome.job["result"]["unknownNumbers"] == expected


@then(parsers.parse("결과의 상품 문구 검사는 {result}이다"))
def check_result(outcome: SimpleNamespace, result: str) -> None:
    assert outcome.job["result"]["productCheck"]["result"] == result


@then(parsers.parse('검사에 걸린 항목은 {kind} "{text}"이다'))
def single_hit(outcome: SimpleNamespace, kind: str, text: str) -> None:
    hits = outcome.job["result"]["productCheck"]["hits"]
    assert hits == [{"type": kind, "text": text}]


@then(parsers.parse("검사에 걸린 항목의 종류는 {kind}다"))
def hit_kind(outcome: SimpleNamespace, kind: str) -> None:
    hits = outcome.job["result"]["productCheck"]["hits"]
    assert [h["type"] for h in hits] == [kind]


@then(parsers.parse("초안 생성 시도는 {count:d}번이다"))
def attempts(outcome: SimpleNamespace, count: int) -> None:
    assert outcome.job["result"]["attempts"] == count
    # 검사에 걸려도 초안 LLM을 다시 부르지 않았다.
    assert len(draft_calls(outcome)) == count


@then(parsers.parse("작업 오류 코드는 {code}이다"))
def job_error_code(outcome: SimpleNamespace, code: str) -> None:
    assert outcome.job["error"]["code"] == code


@then("작업 결과에 설명 초안이 없다")
def no_result(outcome: SimpleNamespace) -> None:
    assert "result" not in outcome.job


# ========== 1차 분석 접수·분류·요소 분해 (TC-AIREG-001~004·020) ==========

# backend가 접수 요청에 붙이는 서비스 세부 카테고리 목록. 분류 모델은 네이버 코드로 답한다.
CATEGORIES = [
    {
        "id": 12,
        "path": ["식품", "라면/면류", "봉지라면"],
        "naverCategoryCode": "50013941",
    },
    {
        "id": 13,
        "path": ["식품", "라면/면류", "컵라면"],
        "naverCategoryCode": "50014000",
    },
]
BLANK_ONE_LINERS = {"빈 문자열": "", "공백뿐": "   "}
# 분류 모델의 '맞는 카테고리 없음' 답 모양(Decisions API 응답의 answers[0])
OUT_OF_LIST_ANSWERS = {
    "해당 없음": {
        "type": "choice",
        "name": "category",
        "choice": category_module.CATEGORY_UNMAPPED,
        "confidence": 0.9,
        "probabilities": [],
    },
    "서비스 목록에 없는 카테고리": {
        "type": "choice",
        "name": "category",
        "choice": "99999999",
        "confidence": 0.9,
        "probabilities": [],
    },
    "답 거절": {"type": "refusal", "name": "category"},
}


def quoted(text: str) -> list[str]:
    """'"트러플"·"짜장"' → ["트러플", "짜장"]"""
    return re.findall(r'"([^"]+)"', text)


def category_by_id(categories: list[dict], category_id: int) -> dict:
    return next(c for c in categories if c["id"] == category_id)


def choice_answer(code: str) -> dict:
    return {
        "type": "choice",
        "name": "category",
        "choice": code,
        "confidence": 0.93,
        "probabilities": [{"value": code, "probability": 0.93}],
    }


class FixedDecisions:
    """분류 결정 클라이언트 대신 정해 둔 답 하나를 돌려준다."""

    def __init__(self, answer: dict) -> None:
        self.answer = answer

    def create(self, **request) -> dict:
        return {"answers": [self.answer]}


@pytest.fixture
def idea_body() -> dict:
    return {
        "oneLiner": "트러플 짜장라면",
        "categories": json.loads(json.dumps(CATEGORIES)),
    }


@pytest.fixture
def decision_answer(idea_body: dict) -> dict:
    return choice_answer(idea_body["categories"][0]["naverCategoryCode"])


@pytest.fixture
def elements_reply() -> dict:
    # 요소가 없으면 서버가 한 줄 소개 낱말로 대신한다(elementSource: fallback).
    return {"elements": []}


@given(
    parsers.parse("1차 분석 요청의 한 줄 소개가 {state}이고"),
    target_fixture="idea_body",
)
def blank_one_liner(idea_body: dict, state: str) -> dict:
    return {**idea_body, "oneLiner": BLANK_ONE_LINERS[state]}


@given(
    parsers.parse('1차 분석 요청에 한 줄 소개 "{text}"만 있고'),
    target_fixture="idea_body",
)
def only_one_liner(idea_body: dict, text: str) -> dict:
    # 기업이 넣는 값은 한 줄 소개뿐이다. categories는 backend가 붙인다.
    return {"oneLiner": text, "categories": idea_body["categories"]}


@given(parsers.parse('한 줄 소개가 "{text}"이고'), target_fixture="idea_body")
def one_liner(idea_body: dict, text: str) -> dict:
    return {**idea_body, "oneLiner": text}


@given(
    parsers.parse(
        "서비스 세부 카테고리 목록에 id {category_id:d}, 경로 [{path}]인 카테고리가 있고"
    ),
    target_fixture="idea_body",
)
def category_in_list(idea_body: dict, category_id: int, path: str) -> dict:
    category = {
        "id": category_id,
        "path": path.split(", "),
        "naverCategoryCode": f"QA-{category_id}",
    }
    return {**idea_body, "categories": [*idea_body["categories"], category]}


@given(
    parsers.parse(
        '서비스 세부 카테고리 id {category_id:d}의 네이버 분야 코드가 "{code}"이고'
    ),
    target_fixture="idea_body",
)
def category_code(idea_body: dict, category_id: int, code: str) -> dict:
    others = [c for c in idea_body["categories"] if c["id"] != category_id]
    category = {
        "id": category_id,
        "path": ["QA 식품", "QA 카테고리", "QA 세부 카테고리"],
        "naverCategoryCode": code,
    }
    return {**idea_body, "categories": [*others, category]}


@given(
    parsers.parse("분류 모델이 id {category_id:d} 카테고리를 고르고"),
    target_fixture="decision_answer",
)
def classifier_picks(idea_body: dict, category_id: int) -> dict:
    category = category_by_id(idea_body["categories"], category_id)
    return choice_answer(category["naverCategoryCode"])


@given(parsers.parse("분류 모델이 {answer}을 내고"), target_fixture="decision_answer")
def classifier_answers(answer: str) -> dict:
    return OUT_OF_LIST_ANSWERS[answer]


@given(
    parsers.parse("요소 분해 LLM이 {terms}을 요소로 내고"),
    target_fixture="elements_reply",
)
def llm_elements(terms: str) -> dict:
    return {
        "elements": [
            {"term": t, "type": "ingredient", "fromWord": t, "alternatives": []}
            for t in quoted(terms)
        ]
    }


@when("1차 분석을 요청하면", target_fixture="outcome")
def request_idea_analysis(
    idea_body: dict, decision_answer: dict, elements_reply: dict, monkeypatch
) -> SimpleNamespace:
    async def fake_elements(model: str, system_prompt: str, user_prompt: str) -> str:
        return json.dumps(elements_reply, ensure_ascii=False)

    monkeypatch.setattr(
        category_module, "default_client", lambda: FixedDecisions(decision_answer)
    )
    monkeypatch.setattr(elements_module, "complete_json", fake_elements)
    before = set(jobs_module.jobs)
    client = TestClient(app)
    response = client.post("/ai/v1/idea-analyses", json=idea_body)
    job = None
    if response.status_code == 202:
        job = client.get(f"/ai/v1/jobs/{response.json()['jobId']}").json()
    new_jobs = [j for key, j in jobs_module.jobs.items() if key not in before]
    return SimpleNamespace(response=response, job=job, calls=[], new_jobs=new_jobs)


@then("1차 분석 작업은 만들어지지 않는다")
def no_idea_job(outcome: SimpleNamespace) -> None:
    assert [j for j in outcome.new_jobs if j["type"] == "idea_analysis"] == []


@then(parsers.parse("1차 분석 작업 상태는 {status}다"))
def idea_job_status(outcome: SimpleNamespace, status: str) -> None:
    assert outcome.job["status"] == status


@then(parsers.parse("1차 결과의 카테고리는 id {category_id:d}, 경로 [{path}]이다"))
def result_category(outcome: SimpleNamespace, category_id: int, path: str) -> None:
    category = outcome.job["result"]["category"]
    assert (category["id"], category["path"]) == (category_id, path.split(", "))


@then(parsers.parse('1차 결과의 카테고리 네이버 분야 코드는 "{code}"이다'))
def result_category_code(outcome: SimpleNamespace, code: str) -> None:
    assert outcome.job["result"]["category"]["naverCategoryCode"] == code


@then(parsers.parse("1차 결과의 키워드는 {terms}이다"))
def result_keywords(outcome: SimpleNamespace, terms: str) -> None:
    assert outcome.job["result"]["keywords"] == quoted(terms)


# ========== 트렌드 해석 (TC-AIREG-005·007~010·017·018) ==========

GENDER_OR_AGE = {"성별": "gender", "연령별": "age"}
CHECKS = {"금지 표현": "banned", "형식": "schema", "수치": "numbers"}
RESULTS = {"통과": False, "실패": True}  # 실패면 그 검사가 failed_checks에 있다
# 사실 목록에 없는 수치. realistic.json 기준으로 numbers 검사만 실패하는 문장이다.
UNKNOWN_NUMBER_VERDICT = "트러플은 최근 4주 클릭 지수가 77.7% 올랐습니다."
# 트렌드 결과와 카드의 칸(app/graphs/trend.py assemble·card_result 출력). 요소를 합친 점수 칸이 없다.
TREND_KEYS = {
    "cards",
    "facts",
    "interpretation",
    "combinations",
    "textSource",
    "limits",
    "source",
    "period",
    "attempts",
}
CARD_KEYS = {
    "elements": {
        "groupScope",
        "categoryName",
        "term",
        "queriedTerm",
        "type",
        "status",
        "weekly",
        "facts",
        "trend",
    },
    "compound": {
        "groupScope",
        "categoryName",
        "productTerm",
        "term",
        "queriedTerm",
        "tried",
        "status",
        "weekly",
        "facts",
        "trend",
    },
}


@pytest.fixture
def naver_body() -> dict:
    """사례 요청(트러플·짜장·봉지라면). 한 줄 소개·카테고리는 1차 분석 접수에, 나머지는 naver-results에 쓴다."""
    return fixture("realistic")


@pytest.fixture
def trend_reply() -> str:
    return reply_json()


@pytest.fixture
def reply_changes() -> dict:
    return {}


def element_item(body: dict, term: str) -> dict:
    """elements 그룹의 항목. 사례에 없는 이름이면 실패한다(새 요소는 요소 목록을 정하는 Given에서만 만든다)."""
    (found,) = [i for i in body["groups"][0]["items"] if i["term"] == term]
    return found


def use_elements(body: dict, terms: list[str]) -> None:
    """elements 그룹을 이 이름들로 맞춘다. 사례에 있는 요소는 그대로 쓰고, 없는 이름은 값 있는 재료 항목으로 더한다.

    빠진 요소의 합성어 항목·검색 수도 뺀다.
    """
    group = body["groups"][0]
    existing = {i["term"]: i for i in group["items"]}
    group["items"] = [existing.get(t) or element(t, FULL) for t in terms]
    drop_compounds(body, set(existing) - set(terms))
    body["searchVolume"] = [
        v for v in body["searchVolume"] if v["kind"] != "element" or v["term"] in terms
    ]


def drop_compounds(body: dict, terms: set[str]) -> None:
    for group in body["groups"][1:]:
        group["items"] = [i for i in group["items"] if i["term"] not in terms]
    body["groups"] = [g for g in body["groups"] if g["items"]]


def set_status(body: dict, term: str, status: str) -> None:
    """상태만 바꾼다. ok가 아니어도 사례의 주별·성별·연령 값은 남겨, 서버가 그 값을 쓰지 않는지 시나리오가 본다.

    ok가 아니면 그 요소의 합성어 항목은 뺀다(partial-failure.json과 같은 모양).
    """
    element_item(body, term)["status"] = status
    if status != "ok":
        drop_compounds(body, {term})


def card(outcome: SimpleNamespace, term: str) -> dict:
    """요소 카드. 합성어 카드도 term이 요소 이름이라 elements 그룹 카드만 본다."""
    (found,) = [
        c
        for c in trend_of(outcome)["cards"]
        if c["groupScope"] == "elements" and c["term"] == term
    ]
    return found


def trend_of(outcome: SimpleNamespace) -> dict:
    return outcome.job["result"]["trend"]


@given(
    parsers.parse("1차 분석 기간이 {start}부터 {weeks:d}주이고"),
    target_fixture="naver_body",
)
def analysis_period(naver_body: dict, start: str, weeks: int) -> dict:
    end = date.fromisoformat(start) + timedelta(days=weeks * 7 - 1)
    naver_body["period"] = {
        "startDate": start,
        "endDate": end.isoformat(),
        "timeUnit": "week",
    }
    return naver_body


@given(
    parsers.parse('네이버 조회 결과에 "{term}"의 주별 지수가 다음과 같고'),
    target_fixture="naver_body",
)
def weekly_table(naver_body: dict, term: str, datatable: list[list[str]]) -> dict:
    item = element_item(naver_body, term)
    item["status"] = "ok"
    item["weekly"] = [{"period": p, "ratio": float(r)} for p, r in datatable[1:]]
    return naver_body


@given(
    parsers.re(
        r'네이버 조회 결과에 "(?P<term>[^"]+)"의 (?P<kind>성별|연령별) 클릭 지수가 다음과 같고'
    ),
    target_fixture="naver_body",
)
def share_table(
    naver_body: dict, term: str, kind: str, datatable: list[list[str]]
) -> dict:
    element_item(naver_body, term)[GENDER_OR_AGE[kind]] = [
        {"period": p, "group": g, "ratio": float(r)} for p, g, r in datatable[1:]
    ]
    return naver_body


@given(
    parsers.re(r'네이버 조회 결과에서 "(?P<term>[^"]+)"의 상태가 (?P<status>\w+)이고'),
    target_fixture="naver_body",
)
def item_status(naver_body: dict, term: str, status: str) -> dict:
    set_status(naver_body, term, status)
    return naver_body


@given(
    parsers.re(
        r'네이버 조회 결과에서 (?P<terms>(?:"[^"]+"·)+"[^"]+")의 상태가 모두 (?P<status>\w+)이고'
    ),
    target_fixture="naver_body",
)
def elements_status(naver_body: dict, terms: str, status: str) -> dict:
    # 조회한 요소가 이 이름들뿐이다. 사례 요소를 이 이름들로 맞춘다.
    use_elements(naver_body, quoted(terms))
    for term in quoted(terms):
        set_status(naver_body, term, status)
    return naver_body


@given(
    parsers.parse("네이버 조회 결과에서 모든 요소의 상태가 {status}이고"),
    target_fixture="naver_body",
)
def all_status(naver_body: dict, status: str) -> dict:
    for item in list(naver_body["groups"][0]["items"]):
        set_status(naver_body, item["term"], status)
    return naver_body


@given(
    "트렌드 해석 LLM이 매번 사실 목록에 없는 수치를 쓰고", target_fixture="trend_reply"
)
def unknown_number_reply(naver_body: dict) -> str:
    content = reply_json(verdict=UNKNOWN_NUMBER_VERDICT)
    request, _cards, analysis = analysed(naver_body)
    # 준비 확인: 이 응답은 수치 검사 하나만 실패한다.
    assert validate_reply(content, analysis, known_names(request)).failed_checks == [
        "numbers"
    ]
    return content


@given(
    parsers.parse('"{term}" 카드의 최근 4주 클릭 지수 변화율이 {rate}%이고'),
    target_fixture="naver_body",
)
def change_rate(naver_body: dict, term: str, rate: str) -> dict:
    # 앞 4주 50, 뒤 4주 50 × (1 + rate%)로 두면 서버가 계산하는 변화율이 rate가 된다.
    prev = Decimal(50)
    last = prev * (100 + Decimal(rate)) / 100
    element_item(naver_body, term)["weekly"] = weekly(
        [float(prev)] * 4 + [float(last)] * 4
    )
    _request, cards, _analysis = analysed(naver_body)
    (built,) = [c for c in cards if c.scope == "elements" and c.term == term]
    assert built.facts["changePct"] == float(rate)  # 준비 확인
    return naver_body


@given(
    parsers.parse('트렌드 해석 문장에 "{text}"이 있고'), target_fixture="reply_changes"
)
def interpretation_sentence(reply_changes: dict, text: str) -> dict:
    return {**reply_changes, "verdict": text}


@given(
    parsers.parse('트렌드 해석의 가상 쇼핑몰 확인 할 일에 "{text}"이 있고'),
    target_fixture="reply_changes",
)
def virtual_mall_action(reply_changes: dict, text: str) -> dict:
    actions = reply()["actions"]
    for action in actions:
        if action["kind"] == "가상 쇼핑몰 확인":
            action["text"] = text
    return {**reply_changes, "actions": actions}


@when(
    "backend가 네이버 조회 결과를 넘겨 1차 분석을 이어 가면", target_fixture="outcome"
)
def resume_with_naver_results(
    naver_body: dict, trend_reply: str, monkeypatch
) -> SimpleNamespace:
    calls: list[str] = []

    async def no_elements(model: str, system_prompt: str, user_prompt: str) -> str:
        return json.dumps({"elements": []})

    async def fake_trend(model, system_prompt, user_prompt, **kwargs) -> str:
        calls.append(user_prompt)
        return trend_reply

    monkeypatch.setattr(category_module, "default_client", PhaseOneDecisions)
    monkeypatch.setattr(elements_module, "complete_json", no_elements)
    monkeypatch.setattr(trend_agent, "complete_json", fake_trend)
    client = TestClient(app)
    accepted = client.post("/ai/v1/idea-analyses", json=phase_one_body(naver_body))
    job_id = accepted.json()["jobId"]
    assert client.get(f"/ai/v1/jobs/{job_id}").json()["status"] == "WAITING"
    response = client.post(
        f"/ai/v1/idea-analyses/{job_id}/naver-results", json=naver_part(naver_body)
    )
    job = client.get(f"/ai/v1/jobs/{job_id}").json()
    return SimpleNamespace(response=response, job=job, calls=calls)


@when("트렌드 해석 검증을 실행하면", target_fixture="validation")
def run_validation(naver_body: dict, reply_changes: dict):
    request, _cards, analysis = analysed(naver_body)
    return validate_reply(reply_json(**reply_changes), analysis, known_names(request))


@then(parsers.parse("{check} 검사 결과는 {result}다"))
def check_outcome(validation, check: str, result: str) -> None:
    assert (CHECKS[check] in validation.failed_checks) is RESULTS[result], (
        validation.reasons
    )


@then(
    parsers.re(
        r'"(?P<term>[^"]+)" 카드의 주별 지수는 (?P<start>[\d-]+)부터 (?P<weeks>\d+)주 순서대로 있다'
    )
)
def weekly_in_order(
    outcome: SimpleNamespace, term: str, start: str, weeks: str
) -> None:
    first = date.fromisoformat(start)
    expected = [(first + timedelta(weeks=i)).isoformat() for i in range(int(weeks))]
    assert [p["period"] for p in card(outcome, term)["weekly"]] == expected


def ratio_on(outcome: SimpleNamespace, term: str, day: str) -> float | None:
    (point,) = [p for p in card(outcome, term)["weekly"] if p["period"] == day]
    return point["ratio"]


@then(
    parsers.re(
        r'"(?P<term>[^"]+)" 카드의 (?P<day>\d{4}-\d{2}-\d{2}) 지수는 (?P<value>[\d.]+)이다'
    )
)
def weekly_ratio(outcome: SimpleNamespace, term: str, day: str, value: str) -> None:
    assert ratio_on(outcome, term, day) == float(value)


@then(
    parsers.re(
        r'"(?P<term>[^"]+)" 카드의 (?P<day>\d{4}-\d{2}-\d{2}) 지수는 0이 아니라 비어 있다'
    )
)
def weekly_ratio_empty(outcome: SimpleNamespace, term: str, day: str) -> None:
    assert ratio_on(outcome, term, day) is None


@then(parsers.parse('"{term}" 카드의 주별 지수는 빈 목록이다'))
def weekly_empty(outcome: SimpleNamespace, term: str) -> None:
    assert card(outcome, term)["weekly"] == []


@then(parsers.re(r'"(?P<term>[^"]+)" 카드에 계산 값이 (?P<state>있|없)다'))
def card_facts(outcome: SimpleNamespace, term: str, state: str) -> None:
    assert (card(outcome, term)["facts"] is not None) is (state == "있")


@then("모든 카드에 계산 값이 없다")
def no_card_facts(outcome: SimpleNamespace) -> None:
    cards = trend_of(outcome)["cards"]
    assert cards and all(c["facts"] is None for c in cards)


@then(parsers.parse('"{term}" 카드의 상태는 {status}다'))
def card_status(outcome: SimpleNamespace, term: str, status: str) -> None:
    assert card(outcome, term)["status"] == status


@then(parsers.parse('"{term}" 카드의 추이 문장은 "{text}"이다'))
def card_trend(outcome: SimpleNamespace, term: str, text: str) -> None:
    assert card(outcome, term)["trend"] == text


@then(parsers.parse("트렌드 결과의 출처는 {names}이다"))
def trend_source(outcome: SimpleNamespace, names: str) -> None:
    assert trend_of(outcome)["source"] == quoted(names)


@then(parsers.parse('트렌드 결과의 한계 문장에 "{text}"가 있다'))
def trend_limit(outcome: SimpleNamespace, text: str) -> None:
    assert text in trend_of(outcome)["limits"]


@then(parsers.parse("트렌드 해석 시도는 {count:d}번이다"))
def trend_attempts(outcome: SimpleNamespace, count: int) -> None:
    assert trend_of(outcome)["attempts"] == count
    assert len(outcome.calls) == count


@then(parsers.parse("트렌드 해석 문장 출처는 {source}이다"))
def trend_text_source(outcome: SimpleNamespace, source: str) -> None:
    assert trend_of(outcome)["textSource"] == source


@then(
    parsers.re(
        r'트렌드 해석 약점에 "(?P<term>[^"]+)"이 조회되지 않아 빠졌다는 (?P<code>\w+) 항목이 있다'
    )
)
def missing_weakness(outcome: SimpleNamespace, term: str, code: str) -> None:
    trend = trend_of(outcome)
    facts = {f["id"]: f["text"] for f in trend["facts"]}
    assert any(
        w["code"] == code and any(facts[b].startswith(f"{term}:") for b in w["basis"])
        for w in trend["interpretation"]["weaknesses"]
    )


@then("트렌드 해석 LLM은 호출되지 않는다")
def trend_llm_not_called(outcome: SimpleNamespace) -> None:
    assert outcome.calls == []


@then(parsers.parse('트렌드 해석 종합 문장은 "{text}"이다'))
def trend_verdict(outcome: SimpleNamespace, text: str) -> None:
    assert trend_of(outcome)["interpretation"]["verdict"] == text


@then(parsers.parse("트렌드 결과에 {terms} 카드가 하나씩 있다"))
def one_card_each(outcome: SimpleNamespace, terms: str) -> None:
    cards = trend_of(outcome)["cards"]
    assert [c["term"] for c in cards if c["groupScope"] == "elements"] == quoted(terms)


@then("트렌드 결과에 요소를 합친 수요 점수가 없다")
def no_combined_score(outcome: SimpleNamespace) -> None:
    trend = trend_of(outcome)
    assert set(trend) == TREND_KEYS
    for c in trend["cards"]:
        assert set(c) == CARD_KEYS[c["groupScope"]]


@then(
    parsers.re(
        r'"(?P<term>[^"]+)" 카드의 (?P<kind>성별|연령별) 클릭 비중은 (?P<shares>.+)이다'
    )
)
def click_shares(outcome: SimpleNamespace, term: str, kind: str, shares: str) -> None:
    expected = {
        label: float(value.rstrip("%"))
        for label, value in (part.rsplit(" ", 1) for part in shares.split(", "))
    }
    field = {"gender": "genderShare", "age": "ageShare"}[GENDER_OR_AGE[kind]]
    assert card(outcome, term)["facts"][field] == expected


@then(parsers.parse('"{term}" 카드의 클릭 비중이 큰 연령은 {labels}이다'))
def top_ages(outcome: SimpleNamespace, term: str, labels: str) -> None:
    assert card(outcome, term)["facts"]["ageTop"] == labels.split("·")


# ========== 대표 이미지 생성 (TC-AIREG-021·024~027·029·036, ROC-302) ==========
# 이미지 모델·검사 LLM은 tests/image_fakes.py의 가짜를 쓴다. 세부 규칙 단위 테스트는 tests/test_image_drafts.py에 있다.
# 단계 사이의 값: image_body(요청 본문), world(가짜 모델의 호출 기록·응답), named_jobs(이름 → jobId)
# When: outcome(접수 응답, 작업 조회 결과, 검사 LLM 호출 기록, 요청 전 월 누적 비용)

IMAGE_REQUIRED_FIELDS = ("name", "categoryName", "midCategoryCode", "keyFeatures")
# 검사 이유별로 검사 LLM이 돌려줄 판정(판정 자체는 LLM 몫이라 여기서는 결과 처리만 본다).
CHECK_FINDINGS = {
    "brand_trace": {"brand_trace": True},
    "extra_text": {"extra_text": True},
    "title_mismatch": {"title_exact": False},
    "props": {"props_found": True},
}


@pytest.fixture
def image_body() -> dict:
    return {
        "name": "트러플 짜장라면",
        "categoryName": "봉지라면",
        "midCategoryCode": "50013960",
        "keyFeatures": "트러플 향을 더한 짜장 소스, 쫄깃한 면",
        "keywords": ["트러플", "짜장"],
    }


@pytest.fixture
def world(monkeypatch) -> SimpleNamespace:
    return image_fakes.install(monkeypatch)


@given("필수 입력이 모두 있는 대표 이미지 생성 요청이 있고")
def full_image_request(image_body: dict) -> None:
    for field in IMAGE_REQUIRED_FIELDS:
        assert image_body.get(field) not in (None, "")


@given(
    parsers.parse("대표 이미지 생성 요청에서 {field}이 비어 있고"),
    target_fixture="image_body",
)
def blank_image_field(image_body: dict, field: str) -> dict:
    return {k: v for k, v in image_body.items() if k != field}


@given(
    parsers.re(
        r'상품명이 "(?P<name>.+)"인 대표 이미지 생성 요청에 가격 (?P<price>\d+)원과 총량 (?P<amount>\d+)g이 함께 있고'
    ),
    target_fixture="image_body",
)
def image_request_with_facts(
    image_body: dict, name: str, price: str, amount: str
) -> dict:
    return {
        **image_body,
        "name": name,
        "price": int(price),
        "unitLabel": "1봉",
        "totalAmount": int(amount),
        "amountUnit": "g",
    }


@given(
    parsers.parse("대표 이미지 생성 요청의 중분류 코드가 {code}이고"),
    target_fixture="image_body",
)
def image_mid_category(image_body: dict, code: str) -> dict:
    return {**image_body, "midCategoryCode": code}


@given(parsers.parse("이미지 검사 LLM이 생성 이미지에서 {reason}를 찾고"))
def check_finds(world: SimpleNamespace, reason: str) -> None:
    world.check_reply = {**image_fakes.CLEAN_CHECK, **CHECK_FINDINGS[reason]}


@given("이미지 검사 LLM 호출이 실패하고")
def check_call_fails(world: SimpleNamespace) -> None:
    world.check_error = TRANSIENT_ERRORS["timeout"]()


@given("이미지 생성 모델 호출이 실패하고")
def image_call_fails(world: SimpleNamespace) -> None:
    world.image_error = openai.APIConnectionError(request=http_response(500).request)


@given(parsers.parse("이미지 생성 시간 상한이 {seconds:g}초이고"))
def image_timeout_limit(monkeypatch, seconds: float) -> None:
    monkeypatch.setattr(settings, "IMAGE_TIMEOUT_SECONDS", seconds)


@given(parsers.parse("이미지 생성 모델이 {seconds:d}초 뒤에 이미지를 돌려주고"))
def image_takes(world: SimpleNamespace, seconds: int) -> None:
    world.delay_seconds = seconds


@given(
    parsers.parse("이미지 생성 모델이 {seconds:d}초가 지나도 이미지를 돌려주지 않고")
)
def image_never_returns(world: SimpleNamespace, seconds: int) -> None:
    world.delay_seconds = seconds


@given(parsers.parse("이미지 생성 단가가 {cost:g}달러로 설정돼 있고"))
def image_unit_cost(monkeypatch, cost: float) -> None:
    monkeypatch.setattr(settings, "IMAGE_COST_USD", cost)


@given("AI 서버가 LLM_MODE=mock으로 떠 있고")
def server_in_mock_mode(monkeypatch) -> None:
    monkeypatch.setattr(settings, "LLM_MOCK", True)


@given(
    parsers.re(
        r"대표 이미지 생성 작업 (?P<name>J\d+)이 COMPLETED로 끝난 지 (?P<seconds>\d+)초가 지났고"
    ),
    target_fixture="named_jobs",
)
def finished_image_job(
    world: SimpleNamespace, image_body: dict, monkeypatch, name: str, seconds: str
) -> dict[str, str]:
    client = TestClient(app)
    accepted = client.post("/ai/v1/image-drafts", json=image_body)
    assert accepted.status_code == 202, accepted.text
    job_id = accepted.json()["jobId"]
    assert client.get(f"/ai/v1/jobs/{job_id}").json()["status"] == "COMPLETED"
    elapsed = timedelta(seconds=int(seconds))
    real_now = datetime.now

    class Later(datetime):
        """작업이 끝난 뒤 elapsed가 지난 것처럼 보이는 시계."""

        @classmethod
        def now(cls, tz=None):
            return real_now(tz) + elapsed

    monkeypatch.setattr(jobs_module, "datetime", Later)
    return {name: job_id}


@when("대표 이미지 생성을 요청하면", target_fixture="outcome")
def request_image(world: SimpleNamespace, image_body: dict) -> SimpleNamespace:
    month_cost_before = budget.month_usage()["costUsd"]
    client = TestClient(app)
    accepted = client.post("/ai/v1/image-drafts", json=image_body)
    job = None
    if accepted.status_code == 202:
        # TestClient는 응답 전에 백그라운드 작업을 끝내므로 바로 조회하면 끝난 상태다.
        job = client.get(f"/ai/v1/jobs/{accepted.json()['jobId']}").json()
    return SimpleNamespace(
        response=accepted,
        job=job,
        calls=world.llm_calls,
        month_cost_before=month_cost_before,
    )


@when(parsers.re(r"(?P<name>J\d+)을 조회하면"), target_fixture="outcome")
def query_image_job(
    world: SimpleNamespace, named_jobs: dict[str, str], name: str
) -> SimpleNamespace:
    queried = TestClient(app).get(f"/ai/v1/jobs/{named_jobs[name]}")
    return SimpleNamespace(response=queried, job=queried.json(), calls=[])


# ---------- Then ----------


def image_prompt(world: SimpleNamespace) -> str:
    (call,) = world.image_calls
    return call["prompt"]


@then("작업이 끝나면 결과에 style·promptVersion·image·check가 있다")
def image_result_shape(outcome: SimpleNamespace) -> None:
    assert outcome.job["status"] == "COMPLETED", outcome.job
    result = outcome.job["result"]
    assert set(result) == {"style", "promptVersion", "image", "check"}
    assert result["check"]["result"] in ("pass", "warn", "unchecked")


@then("결과 이미지는 image/webp 형식의 1024×1024 1장이다")
def image_is_webp_1024(outcome: SimpleNamespace) -> None:
    image = outcome.job["result"]["image"]
    assert image["mimeType"] == "image/webp"
    assert (image["width"], image["height"]) == (1024, 1024)
    raw = base64.b64decode(image["base64"], validate=True)
    with Image.open(io.BytesIO(raw)) as decoded:
        assert decoded.format == "WEBP"
        assert decoded.size == (1024, 1024)


@then(parsers.re(r'이미지 생성 모델에 넘긴 지시문에 패키지 제목 "(?P<name>.+)"이 있다'))
def prompt_has_title(world: SimpleNamespace, name: str) -> None:
    # 제목은 <입력> 칸 안에 상품명으로 들어간다.
    assert f"Product name (Korean): {name}" in image_prompt(world)


@then(
    parsers.re(
        r"이미지 생성 모델에 넘긴 지시문에 (?P<price>\d+)과 (?P<amount>\d+g)이 없다"
    )
)
def prompt_has_no_facts(world: SimpleNamespace, price: str, amount: str) -> None:
    prompt = image_prompt(world)
    assert price not in prompt and amount not in prompt


@then(parsers.re(r"작업이 끝나면 결과 스타일은 (?P<style>\w+)이고"))
def result_style(outcome: SimpleNamespace, style: str) -> None:
    assert outcome.job["status"] == "COMPLETED", outcome.job
    assert outcome.job["result"]["style"] == style


@then(parsers.parse("결과 프롬프트 버전은 {version}이다"))
def result_prompt_version(outcome: SimpleNamespace, version: str) -> None:
    assert outcome.job["result"]["promptVersion"] == version


@then(parsers.parse("대표 이미지 생성 작업 상태는 {status}다"))
def image_job_status(outcome: SimpleNamespace, status: str) -> None:
    assert outcome.job["status"] == status, outcome.job


@then(parsers.parse("결과의 이미지 검사는 warn이고 이유는 {reason}다"))
def check_is_warn(outcome: SimpleNamespace, reason: str) -> None:
    assert outcome.job["result"]["check"] == {"result": "warn", "reasons": [reason]}


@then("결과의 이미지 검사는 unchecked다")
def check_is_unchecked(outcome: SimpleNamespace) -> None:
    assert outcome.job["result"]["check"]["result"] == "unchecked"


@then("결과의 이미지 검사는 pass이고 이유는 없다")
def check_is_pass(outcome: SimpleNamespace) -> None:
    assert outcome.job["result"]["check"] == {"result": "pass", "reasons": []}


@then(parsers.parse("이미지 생성 시도는 {count:d}번이다"))
def image_attempts(world: SimpleNamespace, count: int) -> None:
    # 검사에 걸려도 이미지 모델을 다시 부르지 않았다.
    assert len(world.image_calls) == count


@then(parsers.parse("이미지 생성 모델 호출은 {count:d}번이다"))
def image_model_calls(world: SimpleNamespace, count: int) -> None:
    assert len(world.image_calls) == count


@then(parsers.parse("이미지 생성 모델과 이미지 검사 LLM 호출은 {count:d}번이다"))
def no_model_calls(world: SimpleNamespace, count: int) -> None:
    assert len(world.image_calls) + len(world.llm_calls) == count


@then(parsers.re(r"작업 결과에 이미지가 (?P<state>있|없)다"))
def result_has_image(outcome: SimpleNamespace, state: str) -> None:
    result = outcome.job.get("result") or {}
    assert ("image" in result) == (state == "있"), outcome.job
    if state == "없":
        # 실패·만료한 작업은 base64가 어디에도 남지 않는다.
        assert "base64" not in json.dumps(outcome.job)


@then(parsers.parse("결과 이미지는 {style} 샘플 파일과 같다"))
def image_is_sample(outcome: SimpleNamespace, style: str) -> None:
    image = outcome.job["result"]["image"]
    assert base64.b64decode(image["base64"]) == image_draft.sample_webp(style)


@then(
    "그 작업의 비용 기록에 이미지 생성 비용 0.05달러와 이미지 검사 LLM 호출의 비용이 있다"
)
def image_job_usage(outcome: SimpleNamespace, world: SimpleNamespace) -> None:
    """작업 합계(작업 보관소의 usage)는 작업 조회 응답에 넣지 않으므로 보관소에서 읽는다."""
    assert settings.IMAGE_COST_USD == 0.05
    (check_cost,) = world.llm_costs
    usage = jobs_module.jobs[outcome.job["jobId"]]["usage"]
    assert usage["calls"] == 2  # 이미지 생성 1번 + 검사 LLM 1번
    assert usage["costUsd"] == pytest.approx(0.05 + check_cost)


@then("이번 달 누적 AI 비용은 두 비용의 합만큼 늘어난다")
def month_cost_grew_by_both(outcome: SimpleNamespace, world: SimpleNamespace) -> None:
    (check_cost,) = world.llm_costs
    increase = budget.month_usage()["costUsd"] - outcome.month_cost_before
    assert increase == pytest.approx(0.05 + check_cost)
