"""네이버 트렌드 API 연결(ADR-025). AI 서버만 호출하고, 결과를 ok·no_data·failed로 나눠 돌려준다(AIR-013).

- 데이터랩 쇼핑인사이트: 키워드별 클릭 추이(상대 수치)
- 검색광고 키워드 도구: 키워드 월간 검색수(절대 수치)

값을 고치거나 실패를 0으로 채우지 않는다. 키워드별 분리와 성별·연령 조회는 트렌드 도구(ROC-87)에서 한다.
"""

import base64
import hashlib
import hmac
import logging
import os
import time

import httpx

logger = logging.getLogger(__name__)

TREND_URL = "https://openapi.naver.com/v1/datalab/shopping/category/keywords"
SEARCHAD_URL = "https://api.searchad.naver.com"
SEARCHAD_PATH = "/keywordstool"
TIMEOUT_SECONDS = 5.0


async def keyword_trend(
    keywords: list[str],
    category: str,
    start_date: str,
    end_date: str,
    time_unit: str = "week",
    *,
    client: httpx.AsyncClient | None = None,
) -> dict:
    """쇼핑 분야(category) 안에서 키워드별 클릭 추이를 조회한다. 날짜는 YYYY-MM-DD."""
    keys = _env("NAVER_CLIENT_ID", "NAVER_CLIENT_SECRET")
    if keys is None:
        return _failed("trend", "missing_key")
    client_id, client_secret = keys
    result = await _request(
        "trend",
        client,
        "POST",
        TREND_URL,
        headers={
            "X-Naver-Client-Id": client_id,
            "X-Naver-Client-Secret": client_secret,
        },
        json={
            "startDate": start_date,
            "endDate": end_date,
            "timeUnit": time_unit,
            "category": category,
            "keyword": [{"name": k, "param": [k]} for k in keywords],
        },
    )
    if result["status"] == "ok" and not any(
        r["data"] for r in result["data"]["results"]
    ):
        return {"status": "no_data"}
    return result


async def search_volume(
    keywords: list[str], *, client: httpx.AsyncClient | None = None
) -> dict:
    """키워드 월간 검색수(PC·모바일)를 조회한다. 연관 키워드도 함께 온다."""
    keys = _env(
        "NAVER_SEARCHAD_CUSTOMER_ID",
        "NAVER_SEARCHAD_API_KEY",
        "NAVER_SEARCHAD_SECRET_KEY",
    )
    if keys is None:
        return _failed("search_volume", "missing_key")
    customer_id, api_key, secret_key = keys
    timestamp = str(round(time.time() * 1000))
    message = f"{timestamp}.GET.{SEARCHAD_PATH}".encode()
    signature = hmac.new(secret_key.encode(), message, hashlib.sha256).digest()
    result = await _request(
        "search_volume",
        client,
        "GET",
        SEARCHAD_URL + SEARCHAD_PATH,
        headers={
            "X-Timestamp": timestamp,
            "X-API-KEY": api_key,
            "X-Customer": customer_id,
            "X-Signature": base64.b64encode(signature).decode(),
        },
        # 검색광고 API는 공백이 든 키워드를 받지 않는다.
        params={
            "hintKeywords": ",".join(k.replace(" ", "") for k in keywords),
            "showDetail": "1",
        },
    )
    if result["status"] == "ok" and not result["data"]["keywordList"]:
        return {"status": "no_data"}
    return result


def _env(*names: str) -> list[str] | None:
    values = [os.environ.get(name, "") for name in names]
    return values if all(values) else None


async def _request(
    api: str, client: httpx.AsyncClient | None, method: str, url: str, **kwargs
) -> dict:
    owned = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT_SECONDS)
    try:
        response = await client.request(method, url, **kwargs)
    except httpx.TimeoutException:
        return _failed(api, "timeout")
    except httpx.HTTPError:
        return _failed(api, "network")
    finally:
        if owned:
            await client.aclose()
    if response.status_code in (401, 403):
        return _failed(api, "auth", response.status_code)
    if response.status_code == 429:
        return _failed(api, "rate_limited", response.status_code)
    if response.is_error:
        return _failed(api, "http_error", response.status_code)
    return {"status": "ok", "data": response.json()}


def _failed(api: str, reason: str, status_code: int | None = None) -> dict:
    # 키·요청 본문은 로그에 남기지 않는다.
    logger.warning("네이버 %s 실패 reason=%s status=%s", api, reason, status_code)
    return {"status": "failed", "reason": reason}
