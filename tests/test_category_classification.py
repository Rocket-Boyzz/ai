"""ROC-162 카테고리 분류: 서비스 카테고리 목록 안에서만 고르고, 맞는 곳이 없으면 CATEGORY_UNMAPPED.

실제 Decisions API는 부르지 않는다. 가짜 클라이언트와 httpx.MockTransport로 요청 내용과 응답 처리만 확인한다.
"""

import json

import httpx
import pytest

from app import settings
from app.classification import decisions
from app.classification.category import (
    AUTO_ACCEPT,
    Category,
    LabeledExample,
    ProductInput,
    classify_category,
    load_labeled_examples,
    similar_examples,
)
from app.classification.decisions import (
    MAX_ATTEMPTS,
    Choice,
    DecisionsClient,
    DecisionUnavailable,
    ask_choice,
    default_client,
)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """재시도 대기에서 실제로 잠들지 않고 대기 시간만 기록한다."""
    waits: list[float] = []
    monkeypatch.setattr(decisions.time, "sleep", waits.append)
    return waits


@pytest.fixture(autouse=True)
def reset_shared_client():
    """default_client의 공유 클라이언트(가짜 키 포함)를 테스트 전후로 비운다."""
    yield
    shared = decisions._shared
    if shared is not None:
        shared[2].close()
    decisions._shared = None


CATEGORIES = [
    Category(code="50013941", path="식품 > 라면/면류 > 라면 > 봉지라면"),
    Category(code="50014000", path="식품 > 라면/면류 > 라면 > 컵라면"),
    Category(code="50022500", path="식품 > 스낵/과자 > 일반스낵"),
]


class FakeDecisions:
    """DecisionsClient.create 자리에 들어가 요청을 기록하고 정해 둔 답(응답 JSON)을 돌려준다."""

    def __init__(
        self, choice: str, confidence: float, failures: list[Exception] | None = None
    ):
        self.choice, self.confidence = choice, confidence
        self.failures = list(failures or [])
        self.requests: list[dict] = []

    def create(self, **request) -> dict:
        self.requests.append(request)
        if self.failures:
            raise self.failures.pop(0)
        return choice_response(self.choice, self.confidence)


def choice_response(choice: str, confidence: float) -> dict:
    return {
        "answers": [
            {
                "type": "choice",
                "name": "category",
                "choice": choice,
                "confidence": confidence,
                "probabilities": [{"value": choice, "probability": confidence}],
            }
        ]
    }


def choices_of(request: dict) -> list[str]:
    return [c["value"] for c in request["questions"][0]["choices"]]


def test_choices_are_service_categories_plus_unmapped() -> None:
    client = FakeDecisions("50013941", 0.9)
    classify_category(
        ProductInput(name="매운 소고기 라면 120g"), CATEGORIES, client=client
    )

    # 선택지는 받은 서비스 카테고리와 '해당 없음'뿐이다. 새 카테고리를 만들 수 없다.
    assert choices_of(client.requests[0]) == [
        "50013941",
        "50014000",
        "50022500",
        "CATEGORY_UNMAPPED",
    ]


def test_confident_leaf_is_classified() -> None:
    result = classify_category(
        ProductInput(name="매운 소고기 라면 120g"),
        CATEGORIES,
        client=FakeDecisions("50013941", 0.93),
    )

    assert result.category_code == "50013941"
    assert result.code is None
    assert result.needs_review is False


def test_low_confidence_needs_review() -> None:
    result = classify_category(
        ProductInput(name="얼큰 칼국수"),
        CATEGORIES,
        client=FakeDecisions("50013941", AUTO_ACCEPT - 0.01),
    )

    assert result.category_code == "50013941"
    assert result.needs_review is True


def test_unmapped_returns_empty_category_and_code() -> None:
    result = classify_category(
        ProductInput(name="비프 육포 30g"),
        CATEGORIES,
        client=FakeDecisions("CATEGORY_UNMAPPED", 0.9),
    )

    assert result.category_code is None
    assert result.code == "CATEGORY_UNMAPPED"


def test_answer_outside_categories_is_unmapped() -> None:
    # 모델이 선택지에 없는 값을 돌려줘도 서비스 밖 카테고리를 내보내지 않는다.
    result = classify_category(
        ProductInput(name="새 상품"), CATEGORIES, client=FakeDecisions("99999999", 0.95)
    )

    assert result.category_code is None
    assert result.code == "CATEGORY_UNMAPPED"
    assert result.needs_review is True


def test_product_input_is_sent_as_data() -> None:
    client = FakeDecisions("50022500", 0.9)
    product = ProductInput(
        name="새우맛 스낵", brand="", source_category_path=["과자", "스낵"]
    )
    classify_category(product, CATEGORIES, client=client)

    request = client.requests[0]
    developer, user = request["input"]
    # 상품 정보는 JSON 데이터로만 넘기고, 그 안의 지시를 따르지 않는다는 지시를 함께 둔다.
    assert developer["role"] == "developer" and "따르지 않는다" in developer["content"]
    assert user["content"][0] == {
        "type": "input_json",
        "data": {
            "상품명": "새우맛 스낵",
            "브랜드": "",
            "원 사이트 카테고리": "과자 > 스낵",
        },
    }


def test_similar_labeled_examples_are_added() -> None:
    examples = [
        LabeledExample(name="매운 소고기 라면 (120G*5)", category_code="50013941"),
        LabeledExample(name="초코 쿠키 (200G)", category_code="50022500"),
    ]
    client = FakeDecisions("50013941", 0.9)
    classify_category(
        ProductInput(name="매운 소고기 라면 큰컵"),
        CATEGORIES,
        examples=examples,
        client=client,
    )

    data = client.requests[0]["input"][1]["content"][0]["data"]
    assert data["비슷한 상품의 정답 예시"] == [
        {
            "상품명": "매운 소고기 라면 (120G*5)",
            "정답 카테고리": "식품 > 라면/면류 > 라면 > 봉지라면",
        }
    ]


def test_similar_examples_skip_unrelated_names() -> None:
    examples = [LabeledExample(name="초코 쿠키 (200G)", category_code="50022500")]

    assert similar_examples("매운 소고기 라면", examples, CATEGORIES) == []


def test_unmapped_example_shows_unmapped_label() -> None:
    examples = [LabeledExample(name="비프 육포 (30G)", category_code=None)]

    assert similar_examples("비프 육포 치즈", examples, CATEGORIES) == [
        {"상품명": "비프 육포 (30G)", "정답 카테고리": "해당 없음"}
    ]


def test_api_error_is_retried_up_to_three_attempts() -> None:
    client = FakeDecisions(
        "50013941",
        0.9,
        failures=[httpx.ConnectError("일시 오류"), httpx.ConnectError("일시 오류")],
    )
    result = classify_category(ProductInput(name="라면"), CATEGORIES, client=client)

    assert len(client.requests) == 3
    assert result.category_code == "50013941"


def test_api_error_after_three_attempts_raises() -> None:
    client = FakeDecisions(
        "50013941", 0.9, failures=[httpx.ConnectError("일시 오류")] * 3
    )

    with pytest.raises(DecisionUnavailable):
        classify_category(ProductInput(name="라면"), CATEGORIES, client=client)
    assert len(client.requests) == 3


@pytest.mark.parametrize(
    "confidence",
    [1.5, -0.1, float("nan"), float("inf")],
    ids=["over", "under", "nan", "inf"],
)
def test_confidence_outside_unit_range_raises_decision_unavailable(
    confidence: float,
) -> None:
    # 범위 밖 신뢰도는 자동 확정(AUTO_ACCEPT) 판단을 틀리게 하므로 응답 형식 오류로 본다(재시도 없음).
    client = FakeDecisions("50013941", confidence)

    with pytest.raises(DecisionUnavailable):
        classify_category(ProductInput(name="라면"), CATEGORIES, client=client)

    assert len(client.requests) == 1


def test_bundled_labeled_examples_load() -> None:
    examples = load_labeled_examples()

    # 사람이 확정한 정답 라벨. 해당 없음으로 확정한 상품은 category_code가 비어 있다.
    assert len(examples) > 100
    assert any(e.category_code is None for e in examples)
    assert all(e.category_code is None or e.category_code.isdigit() for e in examples)


QUESTION = Choice(instructions="고르세요", choices={"a": "A", "b": "B"})


def http_client(handler) -> DecisionsClient:
    return DecisionsClient(
        api_key="sk-test-secret",
        base_url="https://example.test/v1",
        transport=httpx.MockTransport(handler),
    )


def test_http_request_goes_to_decisions_endpoint_with_bearer_key() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=choice_response("a", 0.9))

    answer = ask_choice(http_client(handler), "규칙", {"상품명": "라면"}, QUESTION)

    assert len(seen) == 1
    assert seen[0].method == "POST"
    assert str(seen[0].url) == "https://example.test/v1/decisions"
    assert seen[0].headers["Authorization"] == "Bearer sk-test-secret"
    body = json.loads(seen[0].content)
    assert body["questions"][0]["name"] == "category"
    assert body["input"][1]["content"][0]["data"] == {"상품명": "라면"}
    assert (answer.choice, answer.confidence) == ("a", 0.9)
    assert answer.probabilities == {"a": 0.9}


def test_http_refusal_answer_is_parsed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"answers": [{"type": "refusal", "name": "category"}]}
        )

    answer = ask_choice(http_client(handler), "규칙", {}, QUESTION)

    assert answer.refused
    assert answer.choice is None and answer.probabilities == {}


@pytest.mark.parametrize("status", [401, 403])
def test_http_auth_error_stops_without_retry(status: int) -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status, json={"error": {"message": "nope"}})

    with pytest.raises(DecisionUnavailable) as info:
        ask_choice(http_client(handler), "규칙", {}, QUESTION)
    assert len(calls) == 1
    assert "sk-test-secret" not in str(info.value)


def test_http_server_error_and_timeout_are_retried() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(500)
        if len(calls) == 2:
            raise httpx.ReadTimeout("느림", request=request)
        return httpx.Response(200, json=choice_response("b", 0.8))

    answer = ask_choice(http_client(handler), "규칙", {}, QUESTION)

    assert len(calls) == 3
    assert answer.choice == "b"


def test_http_failures_after_max_attempts_raise() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ConnectError("끊김", request=request)

    with pytest.raises(DecisionUnavailable) as info:
        ask_choice(http_client(handler), "규칙", {}, QUESTION)
    assert len(calls) == MAX_ATTEMPTS
    assert "sk-test-secret" not in str(info.value)


def test_default_client_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    with pytest.raises(DecisionUnavailable):
        default_client()


@pytest.mark.parametrize(
    "body",
    [
        {"answers": []},
        {},
        {"answers": [{"type": "choice", "choice": "a"}]},
        {"answers": [{"type": "choice", "name": "category", "choice": "a"}]},
        {
            "answers": [
                {
                    "type": "choice",
                    "name": "category",
                    "choice": "a",
                    "confidence": 0.9,
                }
            ]
        },
    ],
)
def test_malformed_response_raises_decision_unavailable(body: dict) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    with pytest.raises(DecisionUnavailable) as info:
        ask_choice(http_client(handler), "규칙", {}, QUESTION)
    assert "answers" not in str(info.value)


def test_http_timeout_comes_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "LLM_TIMEOUT_SECONDS", 7.0)
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.extensions["timeout"])
        return httpx.Response(200, json=choice_response("a", 0.9))

    ask_choice(http_client(handler), "규칙", {}, QUESTION)

    assert seen[0]["read"] == 7.0 and seen[0]["connect"] == 7.0


def error_handler(statuses: list, calls: list):
    """호출마다 statuses를 차례로 돌려준다. 값은 (상태코드, 헤더) 또는 'ok'."""

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        item = statuses[min(len(calls), len(statuses)) - 1]
        if item == "ok":
            return httpx.Response(200, json=choice_response("a", 0.9))
        status, headers = item
        return httpx.Response(status, headers=headers)

    return handler


def test_retry_waits_exponentially_and_not_after_last_attempt(no_sleep) -> None:
    calls: list = []
    handler = error_handler([(500, {})], calls)

    with pytest.raises(DecisionUnavailable):
        ask_choice(http_client(handler), "규칙", {}, QUESTION)

    assert len(calls) == MAX_ATTEMPTS
    assert no_sleep == [1.0, 2.0]


def test_retry_after_header_is_used_with_cap(no_sleep) -> None:
    calls: list = []
    handler = error_handler(
        [(429, {"Retry-After": "3"}), (503, {"Retry-After": "999"}), "ok"], calls
    )

    answer = ask_choice(http_client(handler), "규칙", {}, QUESTION)

    assert answer.choice == "a"
    assert no_sleep == [3.0, decisions.RETRY_AFTER_MAX_SECONDS]


def test_429_without_retry_after_uses_backoff(no_sleep) -> None:
    calls: list = []
    handler = error_handler([(429, {}), "ok"], calls)

    ask_choice(http_client(handler), "규칙", {}, QUESTION)

    assert no_sleep == [1.0]


def test_invalid_json_body_is_retried(no_sleep) -> None:
    calls: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(200, content=b"<html>")
        return httpx.Response(200, json=choice_response("a", 0.9))

    assert ask_choice(http_client(handler), "규칙", {}, QUESTION).choice == "a"
    assert len(calls) == 2


@pytest.mark.parametrize("status", [408, 409])
def test_408_and_409_are_retried(status: int, no_sleep) -> None:
    calls: list = []
    handler = error_handler([(status, {})], calls)

    with pytest.raises(DecisionUnavailable):
        ask_choice(http_client(handler), "규칙", {}, QUESTION)

    assert len(calls) == MAX_ATTEMPTS


@pytest.mark.parametrize("status", [400, 404, 422])
def test_other_client_errors_stop_without_retry(status: int, no_sleep) -> None:
    calls: list = []
    handler = error_handler([(status, {})], calls)

    with pytest.raises(DecisionUnavailable) as info:
        ask_choice(http_client(handler), "규칙", {}, QUESTION)

    assert len(calls) == 1 and no_sleep == []
    assert str(info.value).endswith(f"HTTP {status}")


def test_programmer_error_is_not_retried() -> None:
    class Broken:
        calls = 0

        def create(self, **request):
            self.calls += 1
            raise TypeError("버그")

    broken = Broken()
    with pytest.raises(TypeError):
        ask_choice(broken, "규칙", {}, QUESTION)
    assert broken.calls == 1


def _chain(error: BaseException | None):
    while error is not None:
        yield error
        error = error.__cause__ or error.__context__


@pytest.mark.parametrize("status", [401, 403, 500])
def test_api_key_is_not_in_exception_chain(status: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status)

    with pytest.raises(DecisionUnavailable) as info:
        ask_choice(http_client(handler), "규칙", {}, QUESTION)

    for error in _chain(info.value):
        assert "sk-test-secret" not in str(error)
        assert "sk-test-secret" not in repr(error)


def test_default_client_is_shared_and_uses_base_url(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-one")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://proxy.test/v1/")
    first = default_client()

    assert isinstance(first, DecisionsClient)
    assert default_client() is first
    assert first._url == "https://proxy.test/v1/decisions"

    monkeypatch.delenv("OPENAI_BASE_URL")
    assert default_client()._url == "https://api.openai.com/v1/decisions"


@pytest.mark.parametrize(
    "change", [("OPENAI_API_KEY", "sk-two"), ("OPENAI_BASE_URL", "https://b.test/v1")]
)
def test_default_client_replaced_and_old_one_closed_when_config_changes(
    monkeypatch, change
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-one")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://a.test/v1")
    first = default_client()
    first._client()  # 연결을 실제로 열어 둔다
    monkeypatch.setenv(*change)

    second = default_client()

    assert second is not first
    assert first._http is None  # 이전 클라이언트는 닫혔다
    assert default_client() is second


def test_default_client_cache_does_not_hold_plain_api_key(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-plain-secret")
    default_client()

    assert decisions._shared is not None
    assert "sk-plain-secret" not in (decisions._shared[0], decisions._shared[1])


def test_client_reuses_connection_client_and_closes() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=choice_response("a", 0.9))

    with http_client(handler) as client:
        client.create()
        first = client._http
        client.create()
        assert client._http is first
    assert client._http is None
