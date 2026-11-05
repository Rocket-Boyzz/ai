"""ai-register.feature 연결 코드. 준비(요청 본문·가짜 LLM 응답)와 확인만 한다.

지금은 2차 설명 초안(TC-AIREG-011~015, ROC-89)만 연결했다. 1차 분석 시나리오(TC-AIREG-005 등)는 @todo이고,
그 작업에서 이 파일에 연결 코드를 더한다.

단계 사이의 값은 target_fixture로 넘긴다.
- Given: body(요청 본문), draft_reply(초안 LLM 응답), check_reply(문구 검사 LLM 응답 또는 오류)
- When: outcome(접수 응답, 작업 조회 결과, LLM 호출 기록)
LLM은 부르지 않는다. litellm.acompletion을 가짜로 바꿔 구조화 출력 이름(intro_draft / intro_check)에 따라
draft_reply·check_reply를 돌려준다. 세부 규칙 단위 테스트는 tests/test_intro_drafts.py에 있다.
"""

import json
import re
from types import SimpleNamespace

import litellm
import pytest
from fastapi.testclient import TestClient
from pytest_bdd import given, parsers, scenarios, then, when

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
