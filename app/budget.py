"""요청별 LLM 비용 기록과 월 예산 상한(ROC-77, NFR-009).

- LLM 호출(LiteLLM `complete_json`, 카테고리 분류 Decisions API)이 끝날 때마다 `record(usage)`를 부른다.
  - 작업 실행 중이면 그 작업의 합계(`job["usage"]`)에 더한다. 작업 완료·실패 로그와 함께 남는다.
  - 이번 달(한국 시간) 누적 파일(settings.AI_BUDGET_FILE)에 더한다. 서버를 다시 켜도 이어 센다.
- `is_exceeded()`: 이번 달 누적 비용이 상한(settings.AI_MONTHLY_BUDGET_USD) 이상이면 True.
  새 생성 요청은 접수 단계에서 503 AI_BUDGET_EXCEEDED로 거절한다. 이미 실행 중인 작업은 끝까지 돌린다.
- 비용은 LiteLLM 가격표로 계산한 USD다. 가격표에 없는 모델은 비용 0으로 세고 토큰만 더한다(경고 로그).
- 워커 하나를 전제로 한다(작업 보관과 같다). 여러 워커가 같은 파일을 쓰면 누적이 어긋날 수 있다.
"""

import json
import logging
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from app import settings

logger = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))
USAGE_KEYS = ("calls", "inputTokens", "outputTokens", "costUsd")

_lock = threading.Lock()
# 작업 실행 중 그 작업의 사용량 합계(dict). run_job이 넣는다.
job_usage: ContextVar[dict | None] = ContextVar("job_usage", default=None)


def month_key(now: datetime | None = None) -> str:
    """한국 시간 기준 'YYYY-MM'."""
    return (now or datetime.now(UTC)).astimezone(KST).strftime("%Y-%m")


def empty_usage() -> dict:
    return {"calls": 0, "inputTokens": 0, "outputTokens": 0, "costUsd": 0.0}


def _add(total: dict, usage: dict) -> None:
    total["calls"] += 1
    total["inputTokens"] += int(usage.get("input_tokens") or 0)
    total["outputTokens"] += int(usage.get("output_tokens") or 0)
    total["costUsd"] = round(total["costUsd"] + float(usage.get("total_cost") or 0), 8)


def _path() -> Path:
    return Path(settings.AI_BUDGET_FILE)


def _read() -> dict:
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        # 깨진 파일 때문에 서비스가 멈추지 않게 0부터 다시 센다. 경고로 남겨 사람이 확인한다.
        logger.warning("예산 누적 파일을 읽지 못해 0부터 셉니다 path=%s", _path())
        return {}


def _write(data: dict) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temp, path)  # 쓰는 도중 꺼져도 이전 파일이 남는다


def record(usage: dict) -> None:
    """LLM 호출 한 번의 사용량(LangSmith usage_metadata 모양: input_tokens·output_tokens·total_cost)을 더한다."""
    if "total_cost" not in usage:
        logger.warning("LLM 비용을 계산하지 못해 토큰만 셉니다(가격표에 없는 모델)")
    current = job_usage.get()
    if current is not None:
        _add(current, usage)
    with _lock:
        data = _read()
        month = data.setdefault(month_key(), empty_usage())
        _add(month, usage)
        try:
            _write(data)
        except OSError:
            logger.exception("예산 누적 파일을 쓰지 못했습니다 path=%s", _path())


def month_usage(now: datetime | None = None) -> dict:
    with _lock:
        return {**empty_usage(), **_read().get(month_key(now), {})}


def is_exceeded() -> bool:
    """이번 달 누적 비용이 상한 이상인지. 상한이 0 이하면 거절하지 않는다."""
    limit = settings.AI_MONTHLY_BUDGET_USD
    return limit > 0 and month_usage()["costUsd"] >= limit


@contextmanager
def tracking(job: dict) -> Iterator[None]:
    """이 블록 안의 LLM 호출 사용량을 job["usage"]에 모은다(이어 가기 작업은 이전 합계에 이어 더한다)."""
    usage = job.setdefault("usage", empty_usage())
    token = job_usage.set(usage)
    try:
        yield
    finally:
        job_usage.reset(token)


def usage_text(job: dict) -> str:
    """작업 로그에 붙이는 사용량. 원문은 넣지 않는다."""
    usage = job.get("usage") or empty_usage()
    return " ".join(f"{key}={usage[key]}" for key in USAGE_KEYS)
