"""등록 후 인사이트 그래프. 데이터 확인 → 인사이트 에이전트 → 검사(validate_insight)이고, 실패하면 에이전트로 돌아간다.

START → check_data → write_insight → check_insight → (통과) judge_banned → END | (실패, 시도 남음) write_insight

집계·서버 판정은 backend가 요청의 input에 담아 보낸다(ROC-94). 그래프는 값을 고치거나 계산하지 않고 그대로 쓴다.

검사는 schema·numbers(ROC-93)·bannedPhrases·smallSample·judgement(ROC-95)다. 재시도 규칙(ROC-97, ai ADR 2026-11-05)
- 최초 포함 MAX_ATTEMPTS(3)번. 검사 실패와 LLM 일시 오류(시간 초과·429·5xx·연결 오류)를 같은 횟수 안에서 센다.
- 다시 만들 때 가장 최근의 검사 실패 사유를 사용자 프롬프트에 넣는다. LLM 오류 시도는 고칠 인사이트가 없어 건너뛰고,
  검사 실패가 없었으면 넣지 않는다. 직전 응답 원문은 넣지 않는다.
- LLM 설정 오류(400·401·403·404)는 다시 해도 같아 바로 AI_UNAVAILABLE로 끝낸다.
- 3번 모두 실패하면 마지막 시도의 실패 종류로 코드를 정한다: 검사 실패면 INSIGHT_VALIDATION_FAILED, LLM 오류면 AI_UNAVAILABLE.
  인사이트는 결과에 남지 않고, details에 시도별 실패 사유(failedAttempts)를 남긴다.
- 금지 표현 LLM 판정(ROC-253, ai ADR 2026-11-10-banned-phrase-rule-and-llm-warn): 검사를 통과해 나가는 최종 인사이트 한 번만
  판정한다(judge_banned 노드). 재시도 시도마다 하지 않고, 실패로 끝난 작업(FAILED)은 판정하지 않는다. 경고(기록)만 하고 결과·상태·
  재시도는 바꾸지 않으며, 오류·시간 초과는 건너뛰고 그대로 COMPLETED다. 판정은 결과가 나가기 전에 끝까지 기다리므로(동기)
  작업 시간에 더해진다(BANNED_JUDGE_INSIGHT_TIMEOUT_SECONDS 상한).
- 재시도 사이 대기는 없다. 작업 전체 시간 상한도 없고, 호출 한 번의 LLM_TIMEOUT_SECONDS × 3번으로 묶인다.
"""

import logging
import time
from collections.abc import Awaitable, Callable
from datetime import date
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from openai import OpenAIError

from app.agents.insight import generate_insight
from app.jobs import JobFailed
from app.llm import is_config_error
from app.tools import banned_judge
from app.tools.validate_insight import FAIL, validate_insight

logger = logging.getLogger(__name__)

# 최초 포함 3번(ADR-014, api-convention "AI 재시도")
MAX_ATTEMPTS = 3

AI_UNAVAILABLE = ("AI_UNAVAILABLE", "AI 호출 오류로 인사이트를 만들지 못했습니다.")
# LLM 오류 시도의 사유 머리말. 검사 사유(schema: …, numbers: …)와 구분한다.
LLM_REASON_PREFIX = "llm: "
VALIDATION_FAILED = (
    "INSIGHT_VALIDATION_FAILED",
    "인사이트가 검사를 통과하지 못했습니다.",
)


class InsightState(TypedDict):
    product_id: str
    date_from: date
    date_to: date
    unit: str
    input: dict
    attempts: int
    reply: str
    # 이번 시도의 LLM 호출 오류 종류(예외 클래스 이름). 호출이 성공했으면 None
    llm_error: str | None
    insight: dict
    checks: dict[str, str]
    # 실패한 시도의 번호와 사유. {"attempt": n, "reasons": [...]}
    failedAttempts: list[dict]


# 작업 결과(result)에는 출력 항목만 담는다(AI 서버 API 명세 6절). 첫 시도에 통과하면 failedAttempts는 빈 목록이다.
class InsightOutput(TypedDict):
    attempts: int
    insight: dict
    checks: dict[str, str]
    failedAttempts: list[dict]


Node = Callable[[InsightState], Awaitable[dict]]


def logged(name: str, node: Node) -> Node:
    """노드 시작·종료·성공 여부와 처리 시간만 남긴다. 입력·출력 원문은 남기지 않는다."""

    async def run(state: InsightState) -> dict:
        started = time.perf_counter()
        logger.info("노드 시작 graph=insight node=%s", name)
        ok = False
        try:
            result = await node(state)
            ok = True
            return result
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "노드 종료 graph=insight node=%s ok=%s elapsedMs=%.0f",
                name,
                ok,
                elapsed_ms,
            )

    return run


# 고유 조회자 수 지표 이름(명세 4절). 0이거나 없으면 데이터가 없는 것이다(명세 5절).
UNIQUE_VIEWERS = "고유 조회자 수"


async def check_data(state: InsightState) -> dict:
    """고유 조회자가 없으면 LLM을 부르지 않고 NO_DATA로 끝낸다."""
    if not state["input"]["metrics"].get(UNIQUE_VIEWERS):
        raise JobFailed(
            "NO_DATA",
            "선택한 기간에 조회한 소비자가 없어 인사이트를 만들 수 없습니다.",
            {},
        )
    # 시도 횟수와 실패 기록을 여기서 비워 둔다. 첫 시도에 통과해도 결과에 failedAttempts(빈 목록)가 나간다.
    return {"attempts": 0, "failedAttempts": []}


async def write_insight(state: InsightState) -> dict:
    """에이전트를 한 번 부른다. 다시 만들 때는 가장 최근의 검사 실패 사유를 함께 넘긴다."""
    attempt = state["attempts"] + 1
    failed = state["failedAttempts"]
    previous_reasons = latest_check_reasons(failed)
    try:
        reply = await generate_insight(state["input"], previous_reasons)
    except OpenAIError as exc:
        # LiteLLM 오류는 모두 openai 예외를 이어받는다. 메시지에 키 일부·요청 원문이 섞일 수 있어 종류만 남긴다.
        # 그 밖의 예외는 코드 오류이므로 잡지 않는다(작업이 INTERNAL_ERROR로 FAILED가 된다).
        error = type(exc).__name__
        if is_config_error(exc):
            logger.warning(
                "인사이트 LLM 설정 오류, 다시 시도하지 않음 attempt=%d error=%s",
                attempt,
                error,
            )
            raise JobFailed(
                *AI_UNAVAILABLE,
                {
                    "attempts": attempt,
                    "failedAttempts": [
                        *failed,
                        {"attempt": attempt, "reasons": llm_reasons(error)},
                    ],
                },
            ) from None
        logger.warning("인사이트 LLM 오류 attempt=%d error=%s", attempt, error)
        return {"attempts": attempt, "reply": "", "llm_error": error}
    return {"attempts": attempt, "reply": reply, "llm_error": None}


def llm_reasons(error: str) -> list[str]:
    """LLM 오류의 실패 사유. 오류 종류만 쓴다(응답 원문·키·요청 본문은 넣지 않는다)."""
    return [f"{LLM_REASON_PREFIX}{error}"]


def latest_check_reasons(failed: list[dict]) -> list[str] | None:
    """가장 최근 검사 실패의 사유. LLM 오류 시도는 고칠 인사이트가 없어 건너뛴다. 검사 실패가 없으면 None."""
    for attempt in reversed(failed):
        if not attempt["reasons"][0].startswith(LLM_REASON_PREFIX):
            return attempt["reasons"]
    return None


async def check_insight(state: InsightState) -> dict:
    """검사를 모두 통과한 인사이트만 결과로 남긴다. 실패하면 사유를 기록하고, 시도가 남지 않았으면 작업을 끝낸다."""
    attempt = state["attempts"]
    if state["llm_error"]:
        code_message, reasons = AI_UNAVAILABLE, llm_reasons(state["llm_error"])
    else:
        validation = validate_insight(state["reply"], state["input"])
        if validation.passed:
            logger.info("인사이트 검사 통과 attempt=%d", attempt)
            return {
                "insight": validation.insight.model_dump(),
                "checks": validation.checks,
            }
        code_message, reasons = VALIDATION_FAILED, validation.reasons
        # 실패한 검사 이름과 사유 수만 남긴다. 사유에는 응답 속 문구가 섞일 수 있다.
        logger.warning(
            "인사이트 검사 실패 attempt=%d failedChecks=%s reasons=%d",
            attempt,
            ",".join(k for k, v in validation.checks.items() if v == FAIL),
            len(reasons),
        )
    failed = [*state["failedAttempts"], {"attempt": attempt, "reasons": reasons}]
    if attempt < MAX_ATTEMPTS:
        return {"failedAttempts": failed}
    logger.warning("인사이트 %d번 모두 실패 code=%s", attempt, code_message[0])
    raise JobFailed(*code_message, {"attempts": attempt, "failedAttempts": failed})


async def judge_banned(state: InsightState) -> dict:
    """검사를 통과한 최종 인사이트를 문장 뜻으로 한 번 더 판정해 기록한다. 상태를 바꾸지 않는다(경고만, 예외 없음)."""
    await banned_judge.judge("insight", state["insight"])
    return {}


def after_check(state: InsightState) -> str:
    """통과했으면 금지 표현 판정으로 가고, 아니면 다시 만든다. 시도가 다 떨어지면 check_insight가 이미 작업을 끝냈다."""
    return "judge_banned" if "insight" in state else "write_insight"


builder = StateGraph(InsightState, output_schema=InsightOutput)
builder.add_node("check_data", logged("check_data", check_data))
builder.add_node("write_insight", logged("write_insight", write_insight))
builder.add_node("check_insight", logged("check_insight", check_insight))
builder.add_node("judge_banned", logged("judge_banned", judge_banned))
builder.add_edge(START, "check_data")
builder.add_edge("check_data", "write_insight")
builder.add_edge("write_insight", "check_insight")
builder.add_conditional_edges(
    "check_insight",
    after_check,
    {"judge_banned": "judge_banned", "write_insight": "write_insight"},
)
builder.add_edge("judge_banned", END)
insight_graph = builder.compile()
