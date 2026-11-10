"""ai-register.feature 연결 코드. 준비(요청 본문·가짜 LLM 응답)와 확인만 한다.

2차 설명 초안(TC-AIREG-011~015, ROC-89)과 1차 분석 접수·분류·요소 분해(TC-AIREG-001~004·020, ROC-260)를 연결했다.

단계 사이의 값은 target_fixture로 넘긴다.
- 설명 초안 Given: body(요청 본문), draft_reply(초안 LLM 응답), check_reply(문구 검사 LLM 응답 또는 오류)
- 1차 분석 Given: idea_body(접수 본문), decision_answer(분류 모델 답), elements_reply(요소 분해 LLM 응답)
- When: outcome(접수 응답, 작업 조회 결과, LLM 호출 기록)
LLM·결정 모델은 부르지 않는다. 설명 초안은 litellm.acompletion을, 1차 분석은 분류 클라이언트와
요소 분해의 complete_json을 가짜로 바꾼다. 세부 규칙 단위 테스트는 tests/test_intro_drafts.py,
tests/test_idea_analysis.py에 있다.
"""

import json
import re
from types import SimpleNamespace

import litellm
import pytest
from fastapi.testclient import TestClient
from pytest_bdd import given, parsers, scenarios, then, when

from app import jobs as jobs_module
from app.agents import elements as elements_module
from app.classification import category as category_module
from app.main import app
from tests.llm_errors import TRANSIENT_ERRORS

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
    return "단호박을 갈아 넣은 찰떡 아이스크림입니다. 쫀득한 식감이 특징입니다."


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
    return draft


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


@then(parsers.parse("응답 상태 코드는 {status:d}이다"))
def status_code(outcome: SimpleNamespace, status: int) -> None:
    assert outcome.response.status_code == status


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
    sent = "".join(draft_messages(outcome))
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
