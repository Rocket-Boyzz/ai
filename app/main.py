import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException

from app.graphs.ping import ping_graph

app = FastAPI(title="내일의 장 AI 서버")

INVALID_INPUT = ("INVALID_INPUT", "입력 값을 확인해 주세요.")
# 라우팅에서 나는 HTTP 오류. 코드·메시지는 백엔드 ErrorCode와 같게 둔다.
HTTP_ERRORS = {
    404: ("NOT_FOUND", "요청한 대상을 찾을 수 없습니다."),
    405: ("METHOD_NOT_ALLOWED", "지원하지 않는 요청 방식입니다."),
}


def error_response(
    request: Request, status: int, code: str, message: str, details: dict | None = None
) -> JSONResponse:
    """공통 오류 형식(ADR-011). requestId는 백엔드가 넘긴 X-Request-Id를 쓰고, 없으면 만든다(ADR-019)."""
    request_id = request.headers.get("X-Request-Id") or f"req_{uuid.uuid4().hex[:12]}"
    error = {
        "code": code,
        "message": message,
        "requestId": request_id,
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


class PingResponse(BaseModel):
    reply: str


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/ai/v1/ping")
async def ping(body: PingRequest) -> PingResponse:
    state = await ping_graph.ainvoke({"message": body.message})
    return PingResponse(reply=state["reply"])
