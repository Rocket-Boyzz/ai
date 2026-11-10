"""요청별 LLM 비용 기록과 월 예산 상한(ROC-77, NFR-009).

- LLM 호출(LiteLLM `complete_json`, 카테고리 분류 Decisions API)이 끝날 때마다 `record(usage)`를 부른다.
  - 작업 실행 중이면 그 작업의 합계(`job["usage"]`)에 더한다. 작업 완료·대기·실패 로그와 함께 남는다.
  - 이번 달(한국 시간) 누적에 더한다.
- 누적의 기준은 프로세스 메모리다. 파일(settings.AI_BUDGET_FILE)은 다시 켤 때 이어 세기 위한 백업이다.
  - 처음 쓸 때 파일을 한 번 읽는다. 읽지 못하면(잠김 등 OSError) 파일을 덮어쓰지 않고 메모리로만 센다.
    다음 기록 때 다시 읽어 보고, 읽히면 파일 값에 메모리 값을 더해 이어 간다.
  - 깨진 파일(JSON 아님)은 `.broken`으로 옮겨 두고 0부터 센다.
  - 쓰기에 실패해도 메모리 누적은 남아 상한 검사가 계속 동작한다.
- `is_exceeded()`: 이번 달 누적 비용이 상한(settings.AI_MONTHLY_BUDGET_USD) 이상이면 True.
  새 생성 요청은 접수 단계에서 503 AI_BUDGET_EXCEEDED로 거절한다. 이미 실행 중인 작업은 끝까지 돌린다.
  1차 분석 이어 가기(naver-results)가 거절되면 작업은 WAITING으로 남고, 대기 시간이 지나면 WAIT_EXPIRED가 된다.
- 비용은 LiteLLM 가격표로 계산한 USD다. 비용을 알 수 없는 호출(가격표에 없는 모델, 응답에 사용량 없음)은
  비용 0으로 세고 토큰만 더한다(경고 로그).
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
# 달별 누적(메모리 기준값). _loaded_path는 파일을 읽어 합친 경로다(None이면 아직 못 읽음).
_months: dict[str, dict] = {}
_loaded_path: str | None = None
_current_path: str | None = None
# 작업 실행 중 그 작업의 사용량 합계(dict). run_job이 넣는다.
job_usage: ContextVar[dict | None] = ContextVar("job_usage", default=None)


def month_key(now: datetime | None = None) -> str:
    """한국 시간 기준 'YYYY-MM'."""
    return (now or datetime.now(UTC)).astimezone(KST).strftime("%Y-%m")


def empty_usage() -> dict:
    return {"calls": 0, "inputTokens": 0, "outputTokens": 0, "costUsd": 0.0}


def _add(total: dict, usage: dict) -> None:
    total["calls"] += int(usage.get("calls", 1))
    total["inputTokens"] += int(
        usage.get("input_tokens", usage.get("inputTokens")) or 0
    )
    total["outputTokens"] += int(
        usage.get("output_tokens", usage.get("outputTokens")) or 0
    )
    total["costUsd"] = round(
        total["costUsd"] + float(usage.get("total_cost", usage.get("costUsd")) or 0), 8
    )


def _sync_file() -> None:
    """파일을 아직 합치지 않았으면 읽어 메모리에 더한다. _lock 안에서 부른다."""
    global _months, _loaded_path, _current_path
    path = settings.AI_BUDGET_FILE
    if path != _current_path:
        # 설정 경로가 바뀌면(테스트 등) 그 파일 기준으로 새로 센다.
        _months, _loaded_path, _current_path = {}, None, path
    if _loaded_path == path:
        return
    try:
        saved = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(saved, dict):
            raise TypeError("월 누적 파일 형식이 아닙니다")
    except FileNotFoundError:
        saved = {}
    except OSError:
        # 잠김 등으로 지금 못 읽음. 덮어쓰지 않고 메모리로만 세다가 다음 기록 때 다시 읽는다.
        logger.warning("예산 누적 파일을 읽지 못해 메모리로만 셉니다 path=%s", path)
        return
    except (ValueError, TypeError):
        broken = f"{path}.broken"
        logger.warning(
            "예산 누적 파일이 깨져 %s로 옮기고 0부터 셉니다 path=%s", broken, path
        )
        try:
            os.replace(path, broken)
        except OSError:
            return
        saved = {}
    for month, usage in saved.items():
        total = empty_usage()
        if isinstance(usage, dict):
            _add(total, {**usage, "calls": usage.get("calls", 0)})
        if month in _months:
            _add(total, {**_months[month]})
        _months[month] = total
    _loaded_path = path


def _write() -> None:
    """메모리 누적을 파일에 쓴다. 파일을 합친 뒤에만 쓴다(못 읽은 파일을 덮어쓰지 않는다). _lock 안에서 부른다."""
    if _loaded_path != settings.AI_BUDGET_FILE:
        return
    path = Path(_loaded_path)
    temp = path.with_suffix(path.suffix + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp.write_text(
            json.dumps(_months, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        os.replace(temp, path)  # 쓰는 도중 꺼져도 이전 파일이 남는다
    except OSError:
        logger.warning(
            "예산 누적 파일을 쓰지 못했습니다. 메모리 누적으로 계속 셉니다 path=%s",
            path,
        )


def record(usage: dict) -> None:
    """LLM 호출 한 번의 사용량(LangSmith usage_metadata 모양: input_tokens·output_tokens·total_cost)을 더한다."""
    if "total_cost" not in usage:
        logger.warning("LLM 호출 비용을 알 수 없어 토큰만 셉니다")
    with _lock:
        current = job_usage.get()
        if current is not None:
            _add(current, usage)
        _sync_file()
        _add(_months.setdefault(month_key(), empty_usage()), usage)
        _write()


def month_usage(now: datetime | None = None) -> dict:
    with _lock:
        _sync_file()
        return {**empty_usage(), **_months.get(month_key(now), {})}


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
