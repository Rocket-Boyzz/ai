"""실제 네이버 API로 키와 연결을 확인한다. 키가 있어도 기본 실행(CI 포함)에서는 건너뛴다.

실행: set -a; source .env; set +a; NAVER_LIVE_TEST=1 uv run pytest tests/test_naver_live.py
"""

import asyncio
import os

import pytest

from app import naver

pytestmark = pytest.mark.skipif(
    not os.getenv("NAVER_LIVE_TEST"),
    reason="NAVER_LIVE_TEST=1일 때만 실제 API를 부른다",
)

FOOD_CATEGORY = "50000006"  # 네이버 쇼핑 분야 코드: 식품


def test_trend_live() -> None:
    result = asyncio.run(
        naver.keyword_trend(["사과"], FOOD_CATEGORY, "2026-09-01", "2026-09-30")
    )

    assert result["status"] == "ok", result


def test_search_volume_live() -> None:
    result = asyncio.run(naver.search_volume(["사과"]))

    assert result["status"] == "ok", result
