"""Prometheus 메트릭(ROC-81). `GET /metrics`로 노출하고, 수집·대시보드는 모니터링 쪽(ROC-141·142)에서 쓴다.

라벨에는 값이 정해진 항목(메서드, 경로 템플릿, 상태 코드, 작업 type·상태)만 넣는다.
jobId·traceId·요청 값처럼 계속 늘어나는 값이나 개인정보는 넣지 않는다.
"""

import functools
import time
from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    disable_created_metrics,
    generate_latest,
)

# 지표마다 따라붙는 `_created` 시리즈는 쓰지 않는다. 끄지 않으면 출력과 시리즈 수가 두 배가 된다.
disable_created_metrics()

# 라우트에 맞지 않는 경로(없는 주소, 스캐너 요청)를 한 라벨로 묶는다. 실제 경로를 쓰면 라벨이 끝없이 늘어난다.
UNMATCHED_PATH = "unmatched"
# 작업은 LLM 호출(최대 3번 시도)이라 수 초~수십 초 걸린다. 120초를 넘으면 +Inf 구간에 들어간다.
JOB_DURATION_BUCKETS = (0.1, 0.5, 1, 2, 5, 10, 20, 30, 60, 120)

HTTP_REQUESTS = Counter(
    "http_requests_total", "HTTP 요청 수", ["method", "path", "status"]
)
HTTP_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP 요청 처리 시간(초). 응답이 시작될 때까지이며, 응답 뒤에 도는 작업 실행 시간은 뺀다",
    ["method", "path"],
)
JOBS_IN_PROGRESS = Gauge("ai_jobs_in_progress", "실행 중인 작업 수", ["type"])
JOBS = Counter("ai_jobs_total", "끝난 작업 수(COMPLETED·FAILED)", ["type", "status"])
JOB_DURATION = Histogram(
    "ai_job_duration_seconds",
    "작업 처리 시간(초). 완료와 실패를 모두 포함한다",
    ["type"],
    buckets=JOB_DURATION_BUCKETS,
)
# 금지 표현 LLM 판정 결과(ROC-253). type은 insight·trend, result는 flagged(위반 문장 있음)·clean·skipped(오류·시간 초과 등으로 건너뜀).
BANNED_JUDGE = Counter(
    "ai_banned_judge_total", "금지 표현 LLM 판정 수", ["type", "result"]
)


async def record_http_metrics(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    start = time.perf_counter()
    status = 500  # 처리되지 않은 예외는 바깥 핸들러가 500으로 응답한다
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        # 라우팅은 call_next 안에서 일어나므로 요청이 끝난 뒤에야 경로 템플릿을 알 수 있다.
        route = request.scope.get("route")
        path = route.path if route else UNMATCHED_PATH
        HTTP_REQUESTS.labels(request.method, path, status).inc()
        HTTP_DURATION.labels(request.method, path).observe(time.perf_counter() - start)


def metrics_response() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def track_job(run: Callable[..., Awaitable[None]]) -> Callable[..., Awaitable[None]]:
    """작업 실행 함수(`run_job`)를 감싸 실행 중 수·결과·처리 시간을 잰다.

    `run_job`은 예외를 삼키고 결과를 `job["status"]`에 남기므로, 끝난 뒤 그 값을 센다.
    """

    @functools.wraps(run)
    async def wrapper(job: dict, *args, **kwargs) -> None:
        job_type = job["type"]
        with (
            JOBS_IN_PROGRESS.labels(job_type).track_inprogress(),
            JOB_DURATION.labels(job_type).time(),
        ):
            await run(job, *args, **kwargs)
        JOBS.labels(job_type, job["status"]).inc()

    return wrapper
