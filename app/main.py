import hmac
import json
import logging
import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import date
from typing import Annotated, Literal

from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
)
from starlette._utils import get_route_path
from starlette.exceptions import HTTPException

from app import budget, settings
from app.graphs.idea_analysis import idea_analysis_graph
from app.graphs.image_draft import image_draft_graph
from app.graphs.insight import insight_graph
from app.graphs.intro_draft import intro_draft_graph
from app.graphs.ping import ping_graph
from app.insight_input import InsightInput
from app.jobs import (
    IMAGE_JOB_TYPE,
    expire_if_due,
    jobs,
    resume_job,
    start_job,
    thread_config,
)
from app.log_context import install as install_job_logging
from app.metrics import metrics_response, record_http_metrics
from app.trends.schemas import NaverResults, TrendRequest

logger = logging.getLogger(__name__)
# 작업 실행 중 app 로그에 jobId·traceId를 붙인다(ROC-188).
install_job_logging()

SERVICE_PATH_PREFIX = "/ai/v1/"
# 받아 쓰는 X-Request-Id 형식(ROC-83). 백엔드는 req_ + 영문·숫자를 보낸다.
REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._:-]{1,64}")
UNAUTHORIZED = ("UNAUTHORIZED", "서비스 인증에 실패했습니다.")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    if not settings.AI_SERVICE_TOKEN:
        logger.warning("AI_SERVICE_TOKEN이 비어 있어 서비스 토큰 검증을 하지 않습니다")
    if settings.LLM_MOCK:
        logger.warning(
            "LLM_MODE=mock: LLM·이미지 모델을 부르지 않고 고정 모양 응답(대표 이미지는 샘플)을 씁니다(테스트 환경 전용)"
        )
    if settings.BANNED_JUDGE_MODE_INVALID:
        logger.warning(
            "BANNED_JUDGE_MODE 값이 warn·off가 아니어서 off로 봅니다(금지 표현 LLM 판정을 하지 않음)"
        )
    yield


app = FastAPI(title="내일의 장 AI 서버", lifespan=lifespan)

INVALID_INPUT = ("INVALID_INPUT", "입력 값을 확인해 주세요.")
INVALID_RANGE = ("INVALID_RANGE", "조회 시작일이 종료일보다 늦습니다.")
BUDGET_EXCEEDED = (
    "AI_BUDGET_EXCEEDED",
    "이번 달 AI 사용 예산을 모두 사용했습니다. 관리자에게 문의해 주세요.",
)
JOB_NOT_FOUND = ("JOB_NOT_FOUND", "작업이 없거나 보관 기간이 지났습니다.")
JOB_NOT_WAITING = (
    "JOB_NOT_WAITING",
    "네이버 조회 결과를 받을 수 있는 상태가 아닙니다. 이미 받았거나 작업이 끝났습니다.",
)
JOB_EXPIRED = (
    "JOB_EXPIRED",
    "네이버 조회 결과를 기다리는 시간이 지났습니다. 1차 분석부터 다시 요청해 주세요.",
)
REQUIRED_FIELD_MISSING = ("REQUIRED_FIELD_MISSING", "필수 항목을 모두 입력해 주세요.")
ONE_LINER_REQUIRED = ("ONE_LINER_REQUIRED", "한 줄 소개를 입력해 주세요.")
# 한 줄 소개 길이 상한(글자 수). 넘으면 INVALID_INPUT이다.
ONE_LINER_MAX_LENGTH = 200
# 설명 초안 입력 상한(글자 수·개수, ROC-96 2026-11-09 사용자 결정). 넘으면 INVALID_INPUT이다.
# 프론트·백엔드에는 아직 같은 상한이 없어 넘는 입력은 백엔드 접수 실패가 된다. 같은 값을 두도록 알린다.
INTRO_NAME_MAX_LENGTH = 50
INTRO_KEY_FEATURES_MAX_LENGTH = 500
INTRO_KEYWORDS_MAX_COUNT = 10  # 백엔드 DB check(cardinality(keywords) <= 10)와 같다
INTRO_KEYWORD_MAX_LENGTH = 20  # 백엔드 네이버 검색어 상한(TERM_MAX_LENGTH)과 같다
# 1차 분석 카테고리 목록 상한. 지금은 세부 카테고리 43개, 경로 3단계, 이름 50자 이하(백엔드 CATEGORY_NAME_MAX_LENGTH)다.
# 대표 이미지 중분류 코드 모양(네이버 카테고리 코드, 지금 값은 8자리)
MID_CATEGORY_CODE_PATTERN = re.compile(r"\d{8,10}")
CATEGORIES_MAX_COUNT = 200
CATEGORY_PATH_MAX_DEPTH = 5
CATEGORY_NAME_MAX_LENGTH = 50
# 라우팅에서 나는 HTTP 오류. 코드·메시지는 백엔드 ErrorCode와 같게 둔다.
HTTP_ERRORS = {
    404: ("NOT_FOUND", "요청한 대상을 찾을 수 없습니다."),
    405: ("METHOD_NOT_ALLOWED", "지원하지 않는 요청 방식입니다."),
}


def request_id_of(request: Request) -> str:
    """백엔드가 넘긴 X-Request-Id를 쓰고, 없으면 만든다(ADR-019). 오류 응답과 작업 기록이 같은 규칙을 쓴다(ROC-83).

    로그·LangSmith 메타데이터·작업 기록에 들어가므로 영문·숫자·`._:-` 1~64자만 받고, 아니면 새로 만든다.
    """
    request_id = request.headers.get("X-Request-Id", "")
    if REQUEST_ID_PATTERN.fullmatch(request_id):
        return request_id
    return f"req_{uuid.uuid4().hex[:12]}"


def error_response(
    request: Request, status: int, code: str, message: str, details: dict | None = None
) -> JSONResponse:
    """공통 오류 형식(ADR-011)."""
    error = {
        "code": code,
        "message": message,
        "requestId": request_id_of(request),
        "details": details or {},
    }
    return JSONResponse({"error": error}, status_code=status)


def budget_exceeded(request: Request) -> JSONResponse | None:
    """이번 달 LLM 비용이 월 예산 상한 이상이면 503 AI_BUDGET_EXCEEDED(ROC-77). 입력 검사 뒤, 작업을 만들기 전에 부른다."""
    if not budget.is_exceeded():
        return None
    logger.warning(
        "월 예산 상한으로 생성 요청 거절 path=%s requestId=%s",
        get_route_path(request.scope),
        request_id_of(request),
    )
    return error_response(request, 503, *BUDGET_EXCEEDED)


def has_valid_service_token(request: Request, token: str) -> bool:
    """`Authorization: Bearer {token}`이 설정한 토큰과 같은지 본다. 값은 상수 시간으로 비교한다."""
    scheme, _, credentials = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer":
        return False
    return hmac.compare_digest(credentials.encode(), token.encode())


async def verify_service_token(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """/ai/v1/ 요청은 라우팅·입력 검증보다 먼저 서비스 토큰을 확인한다(ROC-193).

    토큰이 비어 있으면 검증하지 않는다(시작할 때 경고). 토큰 값과 Authorization 헤더는 기록하지 않는다.
    """
    token = settings.AI_SERVICE_TOKEN
    # 라우터가 보는 경로(root_path를 뗀 값)로 검사한다. url.path는 root_path가 붙어 접두사 검사를 우회할 수 있다.
    if (
        token
        and get_route_path(request.scope).startswith(SERVICE_PATH_PREFIX)
        and not has_valid_service_token(request, token)
    ):
        response = error_response(request, 401, *UNAUTHORIZED)
        logger.warning(
            "서비스 토큰 검증 실패 method=%s requestId=%s",
            request.method,
            json.loads(response.body)["error"]["requestId"],
        )
        return response
    return await call_next(request)


# 나중에 등록한 미들웨어가 바깥이다. 메트릭을 바깥에 두어 401도 http_requests_total에 잡히게 한다.
app.middleware("http")(verify_service_token)
app.middleware("http")(record_http_metrics)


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
    unit: Literal["week"]  # 인사이트는 늘 주 단위다(명세 3절)
    input: InsightInput


class IntroDraftRequest(BaseModel):
    """백엔드 IntroDraftService가 보내는 본문. 필수값은 비었는지 직접 검사해 REQUIRED_FIELD_MISSING으로 돌려주려고 선택으로 받는다.

    모르는 필드는 거절하지 않고 무시한다(거절하면 백엔드 접수가 400으로 실패한다).
    description(기업이 쓴 설명)·price·totalAmount·amountUnit은 받기만 하고 쓰지 않는다(ADR 2026-11-05-intro-draft).
    글자 수 상한은 앞뒤 공백을 뺀 길이로 센다(백엔드는 앞뒤 공백을 빼고 저장한다).
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, max_length=INTRO_NAME_MAX_LENGTH)
    category_name: str | None = Field(default=None, alias="categoryName")
    price: int | None = None
    unit_label: str | None = Field(default=None, alias="unitLabel")
    key_features: str | None = Field(
        default=None, alias="keyFeatures", max_length=INTRO_KEY_FEATURES_MAX_LENGTH
    )
    keywords: (
        list[Annotated[str, StringConstraints(max_length=INTRO_KEYWORD_MAX_LENGTH)]]
        | None
    ) = Field(default=None, max_length=INTRO_KEYWORDS_MAX_COUNT)
    description: object = None
    total_amount: object = Field(default=None, alias="totalAmount")
    amount_unit: object = Field(default=None, alias="amountUnit")


def missing_intro_fields(body: IntroDraftRequest) -> list[str]:
    """빠졌거나 공백뿐인 필수 항목 이름(백엔드 검사 순서: name, categoryName, price, unitLabel, keyFeatures)."""
    texts = {
        "name": body.name,
        "categoryName": body.category_name,
        "unitLabel": body.unit_label,
        "keyFeatures": body.key_features,
    }
    missing = [name for name, value in texts.items() if not (value or "").strip()]
    if body.price is None:
        missing.append("price")
    order = ["name", "categoryName", "price", "unitLabel", "keyFeatures"]
    return sorted(missing, key=order.index)


class ImageDraftRequest(BaseModel):
    """백엔드가 보내는 대표 이미지 생성 본문(ROC-302, ai ADR 2026-11-12-product-image-generation 결정 2).

    필수값은 비었는지 직접 검사해 REQUIRED_FIELD_MISSING으로 돌려주려고 선택으로 받는다. 글자 수 상한은 설명 초안과 같다.
    가격·용량·설명·이미지는 받지 않는다. 모르는 필드는 거절하지 않고 무시한다(백엔드 접수가 400으로 실패하지 않게).
    midCategoryCode는 스타일을 정하는 중분류의 네이버 카테고리 코드다(숫자로 와도 문자열로 본다).
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, max_length=INTRO_NAME_MAX_LENGTH)
    category_name: str | None = Field(
        default=None, alias="categoryName", max_length=CATEGORY_NAME_MAX_LENGTH
    )
    mid_category_code: str | int | None = Field(default=None, alias="midCategoryCode")
    key_features: str | None = Field(
        default=None, alias="keyFeatures", max_length=INTRO_KEY_FEATURES_MAX_LENGTH
    )
    keywords: (
        list[Annotated[str, StringConstraints(max_length=INTRO_KEYWORD_MAX_LENGTH)]]
        | None
    ) = Field(default=None, max_length=INTRO_KEYWORDS_MAX_COUNT)

    @field_validator("mid_category_code", mode="before")
    @classmethod
    def check_mid_category_code(cls, value: object) -> str | None:
        return mid_category_code_format(value)


def mid_category_code_format(value: object) -> str | None:
    """중분류 코드는 네이버 카테고리 코드(숫자 8~10자리)다. 빈 값은 통과시켜 REQUIRED_FIELD_MISSING으로 돌려주고,
    다른 모양이면 거절한다(로그에 찍히는 값이 숫자 코드로 제한된다). 거절 사유에 입력 값은 넣지 않는다."""
    if value is None:
        return None
    text = str(value).strip()
    if text and not MID_CATEGORY_CODE_PATTERN.fullmatch(text):
        raise ValueError("숫자 8~10자리여야 합니다")
    return text


def missing_image_fields(body: ImageDraftRequest) -> list[str]:
    """빠졌거나 공백뿐인 필수 항목 이름(검사 순서: name, categoryName, midCategoryCode, keyFeatures)."""
    texts = {
        "name": body.name,
        "categoryName": body.category_name,
        "midCategoryCode": (
            None if body.mid_category_code is None else str(body.mid_category_code)
        ),
        "keyFeatures": body.key_features,
    }
    return [name for name, value in texts.items() if not (value or "").strip()]


class ServiceCategory(BaseModel):
    id: int
    path: list[
        Annotated[str, StringConstraints(max_length=CATEGORY_NAME_MAX_LENGTH)]
    ] = Field(max_length=CATEGORY_PATH_MAX_DEPTH)
    naver_category_code: str = Field(alias="naverCategoryCode")


class IdeaAnalysisRequest(BaseModel):
    one_liner: str = Field(alias="oneLiner", max_length=ONE_LINER_MAX_LENGTH)
    # 서비스 세부 카테고리 전체. 분류는 이 목록 안에서만 고른다.
    categories: list[ServiceCategory] = Field(max_length=CATEGORIES_MAX_COUNT)


def has_duplicate_category(categories: list[ServiceCategory]) -> bool:
    """id나 naverCategoryCode가 겹치면 분류 결과를 어느 카테고리로 돌려줄지 정할 수 없다."""
    ids = {c.id for c in categories}
    codes = {c.naver_category_code for c in categories}
    return len(ids) != len(categories) or len(codes) != len(categories)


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


@app.post("/ai/v1/idea-analyses", status_code=202, response_model=None)
async def create_idea_analysis(
    body: IdeaAnalysisRequest, request: Request, background_tasks: BackgroundTasks
) -> dict | JSONResponse:
    if not body.one_liner.strip():
        return error_response(request, 400, *ONE_LINER_REQUIRED)
    if not body.categories or has_duplicate_category(body.categories):
        return error_response(request, 400, *INVALID_INPUT)
    graph_input = {
        "one_liner": body.one_liner,
        "categories": [c.model_dump(by_alias=True) for c in body.categories],
    }
    if rejected := budget_exceeded(request):
        return rejected
    return start_job(
        background_tasks,
        "idea_analysis",
        idea_analysis_graph,
        graph_input,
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
        "input": body.input.as_agent_dict(),
    }
    if rejected := budget_exceeded(request):
        return rejected
    return start_job(
        background_tasks, "insight", insight_graph, graph_input, request_id_of(request)
    )


@app.post("/ai/v1/intro-drafts", status_code=202, response_model=None)
async def create_intro_draft(
    body: IntroDraftRequest, request: Request, background_tasks: BackgroundTasks
) -> dict | JSONResponse:
    missing = missing_intro_fields(body)
    if missing:
        return error_response(
            request, 400, *REQUIRED_FIELD_MISSING, {"fields": missing}
        )
    # 그래프에는 초안에 쓰는 항목만 넘긴다. 가격·용량·기업이 쓴 설명은 여기서 버린다.
    graph_input = {
        "name": body.name,
        "category_name": body.category_name,
        "unit_label": body.unit_label,
        "key_features": body.key_features,
        "keywords": body.keywords or [],
    }
    if rejected := budget_exceeded(request):
        return rejected
    return start_job(
        background_tasks,
        "intro_draft",
        intro_draft_graph,
        graph_input,
        request_id_of(request),
    )


@app.post("/ai/v1/image-drafts", status_code=202, response_model=None)
async def create_image_draft(
    body: ImageDraftRequest, request: Request, background_tasks: BackgroundTasks
) -> dict | JSONResponse:
    missing = missing_image_fields(body)
    if missing:
        return error_response(
            request, 400, *REQUIRED_FIELD_MISSING, {"fields": missing}
        )
    # 그래프에는 이미지에 쓰는 항목만 넘긴다.
    graph_input = {
        "name": body.name,
        "category_name": body.category_name,
        "mid_category_code": str(body.mid_category_code),
        "key_features": body.key_features,
        "keywords": body.keywords or [],
    }
    if rejected := budget_exceeded(request):
        return rejected
    return start_job(
        background_tasks,
        IMAGE_JOB_TYPE,
        image_draft_graph,
        graph_input,
        request_id_of(request),
    )


@app.post(
    "/ai/v1/idea-analyses/{job_id}/naver-results", status_code=202, response_model=None
)
async def submit_naver_results(
    job_id: str,
    body: NaverResults,
    request: Request,
    background_tasks: BackgroundTasks,
) -> dict | JSONResponse:
    """AI 작업 2(ROC-88): 멈춰 있는(WAITING) 1차 분석에 백엔드가 조회한 네이버 값을 넣고 트렌드 해석을 이어 간다.

    본문은 형식만 검사한다. 1차 결과(요소·합성어 후보)와 맞는지는 보지 않는다(백엔드 결과를 믿는다, 2026-11-04 결정).
    한 줄 소개·카테고리는 그래프 상태에서 붙인다.
    """
    job = jobs.get(job_id)
    if job is None or job["type"] != "idea_analysis":
        return error_response(request, 404, *JOB_NOT_FOUND)
    if body.period.start_date > body.period.end_date:
        return error_response(request, 400, *INVALID_RANGE)
    state = (await idea_analysis_graph.aget_state(thread_config(job_id))).values
    # 아래부터 resume_job까지는 await가 없다. 같은 작업에 두 요청이 와도 한쪽만 RUNNING으로 바꾼다.
    if expire_if_due(job):
        return error_response(request, 409, *JOB_EXPIRED)
    if job["status"] != "WAITING" or not state:
        return error_response(request, 409, *JOB_NOT_WAITING, {"status": job["status"]})
    try:
        trend_request = TrendRequest.model_validate(
            {
                **body.model_dump(mode="json", by_alias=True),
                "oneLiner": state["one_liner"],
                "category": {"path": state["category"]["path"]},
            }
        )
    except ValidationError:
        # 1차 분석 접수 때 같은 규칙으로 검사했으므로 정상이면 오지 않는다.
        return error_response(request, 400, *INVALID_INPUT)
    if rejected := budget_exceeded(request):
        return rejected
    return resume_job(
        background_tasks,
        job,
        idea_analysis_graph,
        trend_request.model_dump(mode="json", by_alias=True),
        request_id_of(request),
    )


INTERNAL_JOB_FIELDS = frozenset(
    {"requestId", "resumeRequestId", "usage", "resultExpiresAt"}
)


@app.get("/ai/v1/jobs/{job_id}", response_model=None)
async def get_job(job_id: str, request: Request) -> dict | JSONResponse:
    job = jobs.get(job_id)
    if job is None:
        return error_response(request, 404, *JOB_NOT_FOUND)
    expire_if_due(job)
    # requestId·resumeRequestId·usage(작업 LLM 사용량, ROC-77)는 내부 추적용이라 작업 조회 응답(명세 §7)에 넣지 않는다(ROC-83).
    return {key: value for key, value in job.items() if key not in INTERNAL_JOB_FIELDS}
