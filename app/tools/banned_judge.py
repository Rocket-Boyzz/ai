"""금지 표현 LLM 판정(ROC-253): 문장 나누기·프롬프트·응답 검증과, 서비스가 최종 출력을 판정하는 단계.

규칙 검사(낱말 목록)는 바닥이고, 이 판정은 그 위에 얹는 두 번째 겹이다. 2026-11-10 결정: 경고(기록)만 하고 출력·상태·재시도는
바꾸지 않는다(ai ADR 2026-11-10-banned-phrase-rule-and-llm-warn.md).
측정(evals/judge)과 서비스가 같은 프롬프트(app/prompts/banned_judge_*.md)·문장 나누기·응답 검증을 써야 측정 결과가 서비스에 유효하다.
"""

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from string import Template

import openai
from langsmith import trace

from app import budget, llm, metrics, settings
from app.agents.insight import Insight
from app.prompt_tags import strip_prompt_tags
from app.tools.validate_insight import SENTENCE_END, sentences, strip_emphasis
from app.trends.validate import Reply, slots

logger = logging.getLogger(__name__)

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"
SYSTEM_PROMPT = (PROMPTS / "banned_judge_system.md").read_text(encoding="utf-8")
USER_PROMPT = Template((PROMPTS / "banned_judge_user.md").read_text(encoding="utf-8"))

# 금지 기준 4가지(프롬프트의 기준 이름과 같다. 출력 enum이기도 하다).
PRICE = "적정가 확정"
BUYING_POWER = "구매력 단정"
LAUNCH = "출시 성공 보장"
EXTERNAL = "외부 관심도 단정"
CATEGORIES = (PRICE, BUYING_POWER, LAUNCH, EXTERNAL)

CONTEXT_LABELS = {
    "insight": "인사이트 문장(등록 뒤 기업이 보는 AI 인사이트 리포트의 문장)",
    "trend": "트렌드 해석 문장(상품 등록 전 외부 관심도 해석의 문장)",
}
VERDICTS = ("violation", "ok")
SCHEMA_NAME = "judge"
# strict 구조화 출력: 모든 object에 additionalProperties false, 모든 속성 required, null 허용은 type 배열과 enum에 null.
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "no": {"type": "integer"},
                    "verdict": {"type": "string", "enum": list(VERDICTS)},
                    "category": {
                        "type": ["string", "null"],
                        "enum": [*CATEGORIES, None],
                    },
                    "reason": {"type": "string"},
                },
                "required": ["no", "verdict", "category", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["results"],
    "additionalProperties": False,
}
RESPONSE_FORMAT = llm.json_schema_format(SCHEMA_NAME, RESPONSE_SCHEMA)


class JudgeFormatError(Exception):
    """LLM 응답이 정해진 모양이 아니다(개수·번호·값). 그 호출은 오류로 기록한다."""


# ── 문장 나누기 ──
def split_sentences(text: str) -> list[str]:
    """줄바꿈과 문장 끝(마침표·물음표·느낌표 뒤 공백)에서 나눈다. 앱의 SENTENCE_END를 그대로 쓴다.

    숫자 뒤 마침표(목록 번호 '1. ')에서는 나누지 않고, 소수(19.5)·쉼표 숫자(4,500)는 뒤에 공백이 없어 나뉘지 않는다.
    """
    parts = []
    for line in text.splitlines():
        parts += [p.strip() for p in SENTENCE_END.split(line)]
    return [p for p in parts if p]


# ── 프롬프트·응답 ──
def user_prompt(context: str, texts: list[str]) -> str:
    """맥락과 번호(1부터) 붙은 문장 목록. 문장 안의 프롬프트 태그(<문장> 포함)는 지운다(입력 보호, app/prompt_tags.py)."""
    lines = [f"{n}. {strip_prompt_tags(t)}" for n, t in enumerate(texts, 1)]
    return USER_PROMPT.substitute(
        context=CONTEXT_LABELS[context], count=len(texts), sentences="\n".join(lines)
    )


def parse_judgement(content: str | None, count: int) -> list[dict]:
    """LLM 응답을 검증해 번호순 [{no, verdict, category, reason}]로 돌려준다. 어긋나면 JudgeFormatError."""
    if not content:
        raise JudgeFormatError("응답 본문 없음")
    try:
        data = json.loads(content)
    except ValueError as exc:
        raise JudgeFormatError("JSON이 아님") from exc
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list) or not all(isinstance(r, dict) for r in results):
        raise JudgeFormatError("results 목록이 없음")
    if len(results) != count:
        raise JudgeFormatError(f"결과 {len(results)}개, 문장 {count}개")
    numbers = [r.get("no") for r in results]
    if not all(type(n) is int for n in numbers) or sorted(numbers) != list(
        range(1, count + 1)
    ):
        raise JudgeFormatError("번호가 1부터 문장 수까지와 맞지 않음")
    parsed = []
    for r in sorted(results, key=lambda r: r["no"]):
        if r.get("verdict") not in VERDICTS:
            raise JudgeFormatError(f"{r['no']}번 verdict 값 오류")
        category = r.get("category")
        if category is not None and category not in CATEGORIES:
            raise JudgeFormatError(f"{r['no']}번 category 값 오류")
        reason = r.get("reason")
        parsed.append(
            {
                "no": r["no"],
                "verdict": r["verdict"],
                "category": category,
                "reason": reason if isinstance(reason, str) else "",
            }
        )
    return parsed


# ── 서비스: 규칙을 통과한 최종 출력 한 번을 판정하고 기록한다 ──
FLAGGED, CLEAN, SKIPPED = "flagged", "clean", "skipped"
# 건너뛴 이유(로그·실행 추적에만 남는다. 메트릭 라벨은 result까지만)
SKIP_MOCK = "mock"  # LLM_MODE=mock
SKIP_BUDGET = "budget"  # 월 예산 상한 도달
SKIP_TIMEOUT = (
    "timeout"  # 판정 시간 상한(종류별, app/settings.py) 초과 또는 LLM 시간 초과
)
SKIP_ERROR = "llm_error"  # 그 밖의 LLM 호출 오류
SKIP_FORMAT = "format"  # 응답이 정해진 모양이 아님
SKIP_INPUT = "input"  # 판정할 문장을 읽지 못함(코드 오류 방지용 방어)
SKIP_EMPTY = "no_sentences"  # 판정할 문장이 없음
# 위반인데 기준(category)이 비어 온 경우의 이름
UNSPECIFIED = "unspecified"


@dataclass
class JudgeOutcome:
    """판정 한 번의 결과. 문장 원문은 담지 않는다(로그에 쓰기 때문)."""

    kind: str
    result: str
    skip_reason: str | None = None
    sentences: int = 0
    # 위반 문장: {no(출력 안 문장 번호), item(칸 이름), category, reason}
    violations: list[dict] = field(default_factory=list)
    elapsed_ms: float = 0.0
    usage: dict = field(default_factory=dict)
    # 호출 오류로 건너뛴 경우 예외 클래스 이름(메시지에 요청 원문·키가 섞일 수 있어 종류만 남긴다)
    error_type: str | None = None

    def counts(self, key: str) -> dict[str, int]:
        """위반 문장 수를 key(item·category)별로 센다."""
        counts: dict[str, int] = {}
        for v in self.violations:
            name = v[key] or UNSPECIFIED
            counts[name] = counts.get(name, 0) + 1
        return counts

    def summary(self) -> dict:
        """LangSmith 판정 실행의 출력. 위반 문장 번호·칸·기준·이유(LLM이 쓴 이유)를 남긴다."""
        return {
            "result": self.result,
            "skipReason": self.skip_reason,
            "errorType": self.error_type,
            "sentences": self.sentences,
            "violations": self.violations,
            "elapsedMs": round(self.elapsed_ms),
            "usage": self.usage,
        }


def insight_items(insight: dict) -> list[tuple[str, str]]:
    """인사이트 판정 대상 (칸 이름, 글). 칸은 측정과 같게 validate_insight.sentences()의 칸(evidence 제외)이다.

    측정과 다른 점: 서비스는 강조 `**`를 지운 글을 판정하지만, 측정(evals/judge)은 저장된 원문(`**` 포함)을 판정했다.
    프롬프트가 강조 기호를 무시하라고 하므로 영향은 작다. 입력 보호용 태그·서식 문자 제거(user_prompt)도 측정의 정규식보다 넓다.
    """
    return sentences(strip_emphasis(Insight.model_validate(insight)))


def trend_items(texts: dict) -> list[tuple[str, str]]:
    """트렌드 해석 판정 대상 (칸 이름, 글). 칸은 측정과 같게 validate.slots()의 LLM 칸이다."""
    return [(name, text) for name, text, _, _ in slots(Reply.model_validate(texts))]


ITEM_BUILDERS = {"insight": insight_items, "trend": trend_items}


def timeout_seconds(kind: str) -> float:
    """판정 호출의 시간 상한(초). 종류별로 다르다(측정 결과는 app/settings.py 주석)."""
    if kind == "trend":
        return settings.BANNED_JUDGE_TREND_TIMEOUT_SECONDS
    return settings.BANNED_JUDGE_INSIGHT_TIMEOUT_SECONDS


def usage_since(before: dict | None) -> dict:
    """이 판정 동안 작업 사용량(budget.job_usage)에 더해진 값. 작업 밖(사용량 합계 없음)이면 빈 값."""
    now = budget.job_usage.get()
    if now is None or before is None:
        return {}
    return {
        key: round(now[key] - before[key], 8)
        for key in ("inputTokens", "outputTokens", "costUsd")
    }


async def run_judge(kind: str, output: dict) -> JudgeOutcome:
    """판정을 하고 결과를 돌려준다. 오류·시간 초과·형식 오류는 건너뜀 결과로 돌려주고 예외를 내지 않는다(재시도 없음)."""
    started = time.perf_counter()
    before = budget.job_usage.get()
    before = dict(before) if before is not None else None

    def done(result: str, skip: str | None = None, **extra) -> JudgeOutcome:
        return JudgeOutcome(
            kind,
            result,
            skip,
            elapsed_ms=(time.perf_counter() - started) * 1000,
            usage=usage_since(before),
            **extra,
        )

    if settings.LLM_MOCK:
        return done(SKIPPED, SKIP_MOCK)
    try:
        items = ITEM_BUILDERS[kind](output)
    except Exception:  # noqa: BLE001  이미 검증을 통과한 출력이라 나올 수 없지만, 판정이 작업을 막으면 안 된다
        return done(SKIPPED, SKIP_INPUT)
    pieces = [(item, one) for item, text in items for one in split_sentences(text)]
    if not pieces:
        return done(SKIPPED, SKIP_EMPTY)
    if budget.is_exceeded():
        return done(SKIPPED, SKIP_BUDGET, sentences=len(pieces))
    count = len(pieces)
    try:
        content = await asyncio.wait_for(
            llm.complete_json(
                settings.BANNED_JUDGE_MODEL,
                SYSTEM_PROMPT,
                user_prompt(kind, [one for _, one in pieces]),
                RESPONSE_FORMAT,
            ),
            timeout_seconds(kind),
        )
        parsed = parse_judgement(content, count)
    except JudgeFormatError:
        return done(SKIPPED, SKIP_FORMAT, sentences=count)
    except (TimeoutError, openai.APITimeoutError):
        return done(SKIPPED, SKIP_TIMEOUT, sentences=count)
    except Exception as exc:  # noqa: BLE001  LLM 오류의 종류와 관계없이 판정만 건너뛴다. 메시지에 요청 원문이 섞일 수 있어 종류만 남긴다
        return done(SKIPPED, SKIP_ERROR, sentences=count, error_type=type(exc).__name__)
    violations = [
        {
            "no": row["no"],
            "item": pieces[row["no"] - 1][0],
            "category": row["category"],
            "reason": row["reason"],
        }
        for row in parsed
        if row["verdict"] == "violation"
    ]
    return done(
        FLAGGED if violations else CLEAN, sentences=count, violations=violations
    )


def log_outcome(outcome: JudgeOutcome) -> None:
    """한 줄 로그. 위반 수·문장 수·기준별·칸별 수·결과·시간·토큰·비용만 남기고 문장·LLM 이유 원문은 넣지 않는다."""

    def joined(counts: dict[str, int]) -> str:
        return ",".join(f"{k}={v}" for k, v in counts.items()) or "-"

    usage = outcome.usage
    level = (
        logging.INFO
        if outcome.result == CLEAN or outcome.skip_reason == SKIP_MOCK
        else logging.WARNING
    )
    logger.log(
        level,
        "금지 표현 LLM 판정 type=%s result=%s skipReason=%s errorType=%s violations=%d sentences=%d categories=%s items=%s elapsedMs=%.0f inputTokens=%s outputTokens=%s costUsd=%s",
        outcome.kind,
        outcome.result,
        outcome.skip_reason or "-",
        outcome.error_type or "-",
        len(outcome.violations),
        outcome.sentences,
        joined(outcome.counts("category")),
        joined(outcome.counts("item")),
        outcome.elapsed_ms,
        usage.get("inputTokens", "-"),
        usage.get("outputTokens", "-"),
        usage.get("costUsd", "-"),
    )


async def judge(kind: str, output: dict) -> None:
    """규칙 검사를 통과해 나가는 최종 LLM 출력 하나를 판정하고 기록한다(경고만, 출력·상태·재시도는 바꾸지 않는다).

    kind는 insight(인사이트 dict) 또는 trend(트렌드 해석 칸 dict). 판정·기록 중 어떤 예외도 밖으로 내지 않는다(취소는 그대로 전파).
    기록: 로그 한 줄, 메트릭 ai_banned_judge_total, LangSmith 판정 실행(위반 문장 번호·칸·기준·이유). 호출한 LLM의 입출력 원문은
    LLM 실행(app/llm.py)으로 따로 남는다.

    한계: 시간 초과로 취소된 호출은 응답을 못 받아 비용이 작업 사용량·월 누적에 잡히지 않을 수 있다.
    """
    if settings.BANNED_JUDGE_MODE != "warn":
        return
    try:
        await _judge(kind, output)
    except Exception as exc:  # noqa: BLE001  trace·로그·메트릭·예산 확인 어디서 나든 판정 때문에 작업이 막히면 안 된다. 종류만 남긴다
        logger.warning(
            "금지 표현 판정 단계 오류, 건너뜀 type=%s errorType=%s",
            kind,
            type(exc).__name__,
        )


async def _judge(kind: str, output: dict) -> None:
    async with trace(
        name="금지 표현 LLM 판정",
        run_type="chain",
        inputs={"type": kind},
        metadata={
            "model": settings.BANNED_JUDGE_MODEL,
            "mode": settings.BANNED_JUDGE_MODE,
        },
    ) as run:
        outcome = await run_judge(kind, output)
        run.add_outputs(outcome.summary())
    metrics.BANNED_JUDGE.labels(kind, outcome.result).inc()
    log_outcome(outcome)
