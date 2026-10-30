import asyncio
import base64
import hashlib
import hmac
import json

import httpx
import pytest

from app import naver

TREND_BODY = {
    "startDate": "2026-10-01",
    "endDate": "2026-10-28",
    "timeUnit": "week",
    "results": [
        {
            "title": "사과",
            "keyword": ["사과"],
            "data": [{"period": "2026-10-01", "ratio": 100}],
        }
    ],
}


@pytest.fixture(autouse=True)
def naver_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "NAVER_CLIENT_ID",
        "NAVER_CLIENT_SECRET",
        "NAVER_SEARCHAD_CUSTOMER_ID",
        "NAVER_SEARCHAD_API_KEY",
        "NAVER_SEARCHAD_SECRET_KEY",
    ):
        monkeypatch.setenv(name, f"test-{name}")


def call_trend(handler) -> dict:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return asyncio.run(
        naver.keyword_trend(
            ["사과"], "50000006", "2026-10-01", "2026-10-28", client=client
        )
    )


def call_search_volume(handler) -> dict:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return asyncio.run(naver.search_volume(["사과"], client=client))


def test_trend_sends_keys_and_returns_ok() -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=TREND_BODY)

    result = call_trend(handler)

    assert result == {"status": "ok", "data": TREND_BODY}
    request = seen[0]
    assert str(request.url) == naver.TREND_URL
    assert request.headers["X-Naver-Client-Id"] == "test-NAVER_CLIENT_ID"
    assert request.headers["X-Naver-Client-Secret"] == "test-NAVER_CLIENT_SECRET"
    assert json.loads(request.content) == {
        "startDate": "2026-10-01",
        "endDate": "2026-10-28",
        "timeUnit": "week",
        "category": "50000006",
        "keyword": [{"name": "사과", "param": ["사과"]}],
    }


def test_trend_without_data_is_no_data() -> None:
    empty = {**TREND_BODY, "results": [{**TREND_BODY["results"][0], "data": []}]}

    result = call_trend(lambda request: httpx.Response(200, json=empty))

    # 값이 없으면 0으로 채우지 않고 no_data로 돌려준다(AIR-013).
    assert result == {"status": "no_data"}


@pytest.mark.parametrize(
    ("status_code", "reason"),
    [(401, "auth"), (403, "auth"), (429, "rate_limited"), (500, "http_error")],
)
def test_trend_http_error_is_failed(status_code: int, reason: str) -> None:
    result = call_trend(lambda request: httpx.Response(status_code))

    assert result == {"status": "failed", "reason": reason}


def test_trend_timeout_is_failed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    assert call_trend(handler) == {"status": "failed", "reason": "timeout"}


def test_trend_network_error_is_failed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    assert call_trend(handler) == {"status": "failed", "reason": "network"}


def test_trend_without_keys_does_not_call(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NAVER_CLIENT_SECRET")
    seen = []

    result = call_trend(lambda request: seen.append(request))

    assert result == {"status": "failed", "reason": "missing_key"}
    assert seen == []


def test_search_volume_signs_request_and_returns_ok(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(naver.time, "time", lambda: 1_700_000_000.123)
    body = {"keywordList": [{"relKeyword": "사과", "monthlyMobileQcCnt": 45600}]}
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=body)

    result = call_search_volume(handler)

    assert result == {"status": "ok", "data": body}
    request = seen[0]
    assert request.url.path == "/keywordstool"
    assert request.url.params["hintKeywords"] == "사과"
    assert request.url.params["showDetail"] == "1"
    assert request.headers["X-Timestamp"] == "1700000000123"
    assert request.headers["X-API-KEY"] == "test-NAVER_SEARCHAD_API_KEY"
    assert request.headers["X-Customer"] == "test-NAVER_SEARCHAD_CUSTOMER_ID"
    # 서명은 "{타임스탬프}.{메서드}.{경로}"를 비밀 키로 HMAC-SHA256한 값의 base64다(검색광고 API 규칙).
    expected = base64.b64encode(
        hmac.new(
            b"test-NAVER_SEARCHAD_SECRET_KEY",
            b"1700000000123.GET./keywordstool",
            hashlib.sha256,
        ).digest()
    ).decode()
    assert request.headers["X-Signature"] == expected


def test_search_volume_removes_spaces_in_keywords() -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"keywordList": []})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    asyncio.run(naver.search_volume(["유기농 사과", "배"], client=client))

    # 검색광고 API는 공백이 있는 키워드를 받지 않는다.
    assert seen[0].url.params["hintKeywords"] == "유기농사과,배"


def test_search_volume_without_keywords_is_no_data() -> None:
    result = call_search_volume(
        lambda request: httpx.Response(200, json={"keywordList": []})
    )

    assert result == {"status": "no_data"}


def test_search_volume_auth_error_is_failed() -> None:
    result = call_search_volume(lambda request: httpx.Response(401))

    assert result == {"status": "failed", "reason": "auth"}


def test_search_volume_without_keys_does_not_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NAVER_SEARCHAD_SECRET_KEY")
    seen = []

    result = call_search_volume(lambda request: seen.append(request))

    assert result == {"status": "failed", "reason": "missing_key"}
    assert seen == []
