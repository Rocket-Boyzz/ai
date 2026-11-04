import uuid
from datetime import date
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException

from app.graphs.insight import insight_graph
from app.graphs.ping import ping_graph
from app.jobs import job_response, jobs, start_job
from app.metrics import metrics_response, record_http_metrics

app = FastAPI(title="내일의 장 AI 서버")
app.middleware("http")(record_http_metrics)

INVALID_INPUT = ("INVALID_INPUT", "입력 값을 확인해 주세요.")
INVALID_RANGE = ("INVALID_RANGE", "조회 시작일이 종료일보다 늦습니다.")
# 라우팅에서 나는 HTTP 오류. 코드·메시지는 백엔드 ErrorCode와 같게 둔다.
HTTP_ERRORS = {
    404: ("NOT_FOUND", "요청한 대상을 찾을 수 없습니다."),
    405: ("METHOD_NOT_ALLOWED", "지원하지 않는 요청 방식입니다."),
}


def request_id_of(request: Request) -> str:
    """백엔드가 넘긴 X-Request-Id. 없으면 req_ + 12자리로 만든다(ADR-019).

    오류 응답과 작업 기록이 같은 규칙을 쓰도록 한곳에 둔다.
    """
    return request.headers.get("X-Request-Id") or f"req_{uuid.uuid4().hex[:12]}"


def error_response(
    request: Request, status: int, code: str, message: str, details: dict | None = None
) -> JSONResponse:
    """공통 오류 형식(ADR-011). requestId는 request_id_of 규칙을 따른다."""
    error = {
        "code": code,
        "message": message,
        "requestId": request_id_of(request),
        "details": details or {},
    }
    return JSONResponse({"error": error}, status_code=status)


@app.exception_handler(RequestValidationError)
async def handle_validation(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    # 입력값(input)은 개인정보가 섞일 수 있어 응답에 넣지 않는다.
    fields = [
        {"field": ".".join(map(str, e["loc"][1:])), "reason": e["msg"]}
        for e in exc.errors()
    ]
    return error_response(request, 400, *INVALID_INPUT, {"fields": fields})


@app.exception_handler(HTTPException)
async def handle_http(request: Request, exc: HTTPException) -> JSONResponse:
    return error_response(
        request, exc.status_code, *HTTP_ERRORS.get(exc.status_code, INVALID_INPUT)
    )


@app.exception_handler(Exception)
async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
    # 예외는 응답을 보낸 뒤 다시 올라가 서버(uvicorn) 로그에 남는다.
    return error_response(
        request, 500, "INTERNAL_ERROR", "서버 내부 오류가 발생했습니다."
    )


class PingRequest(BaseModel):
    message: str


class InsightRequest(BaseModel):
    product_id: uuid.UUID = Field(alias="productId")
    date_from: date = Field(alias="from")
    date_to: date = Field(alias="to")
    unit: Literal["day", "week"]


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    return metrics_response()


@app.post("/ai/v1/ping", status_code=202)
async def ping(
    body: PingRequest, request: Request, background_tasks: BackgroundTasks
) -> dict:
    return start_job(
        background_tasks,
        "ping",
        ping_graph,
        {"message": body.message},
        request_id_of(request),
    )


@app.post("/ai/v1/insights", status_code=202, response_model=None)
async def create_insight(
    body: InsightRequest, request: Request, background_tasks: BackgroundTasks
) -> dict | JSONResponse:
    if body.date_from > body.date_to:
        return error_response(request, 400, *INVALID_RANGE)
    graph_input = {
        "product_id": str(body.product_id),
        "date_from": body.date_from,
        "date_to": body.date_to,
        "unit": body.unit,
    }
    return start_job(
        background_tasks,
        "insight",
        insight_graph,
        graph_input,
        request_id_of(request),
    )


@app.get("/ai/v1/jobs/{job_id}", response_model=None)
async def get_job(job_id: str, request: Request) -> dict | JSONResponse:
    job = jobs.get(job_id)
    if job is None:
        return error_response(
            request, 404, "JOB_NOT_FOUND", "작업이 없거나 보관 기간이 지났습니다."
        )
    return job_response(job)
