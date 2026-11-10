"""인사이트 반복 실행(ROC-225). 대표 입력 4종을 각각 N번 돌려 최종 실패율·원인 분포·비용을 잰다.

run.py의 run_once(실제 인사이트 그래프, 재시도·검사 포함)를 그대로 쓴다. 한 회차 = 그래프 1번 실행.
누적 비용이 상한(기본 $2)을 넘으면 남은 회차를 시작하지 않고 그때까지 결과를 쓴다.
결과는 docs/eval/insight-repeat-YYYY-MM-DD.md·.json (공식 결과 insight-YYYY-MM-DD.*는 덮어쓰지 않는다).
키는 셸 환경 변수로만 받는다. 사용법은 evals/insight/README.md.
"""

import argparse
import asyncio
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

# 순수 집계 함수만 tests가 불러오므로, app을 쓰는 run은 main() 안에서 불러온다.
OUT_DIR = Path(__file__).resolve().parents[2] / "docs" / "eval"
# cases.py 번호. 근거는 README의 "반복 실행" 절.
CASE_NOS = (1, 2, 6, 5)
RUNS = 25
MAX_COST_USD = 2.0

CAUSE_LLM = "LLM 호출"
CAUSE_VALIDATION = "검증"
CAUSE_SMALL_SAMPLE = "표본 부족"
CAUSE_OTHER = "기타"


def check_names(reasons: list[str]) -> set[str]:
    """실패 사유 접두어(schema·numbers·bannedPhrases·smallSample·judgement, LLM 오류는 llm)."""
    return {reason.split(":", 1)[0] for reason in reasons}


def failure_cause(record: dict) -> str | None:
    """최종 실패 원인(ROC-211 코드 기준). 성공이면 None.

    AI_UNAVAILABLE는 LLM 호출, INSIGHT_VALIDATION_FAILED는 검증, NO_DATA는 표본 부족이다.
    소표본 인용(smallSample 검사 실패)은 검증 실패이며 NO_DATA로 보지 않는다(ADR 2026-11-09 결정 1). 검사 항목 표로만 드러난다.
    """
    if record["status"] == "COMPLETED":
        return None
    code = record.get("code")
    if code == "AI_UNAVAILABLE":
        return CAUSE_LLM
    if code == "NO_DATA":
        return CAUSE_SMALL_SAMPLE
    if code == "INSIGHT_VALIDATION_FAILED":
        return CAUSE_VALIDATION
    return CAUSE_OTHER


def summarize_repeat(records: list[dict]) -> dict:
    """회차 기록 → 총 실패율, 원인 분포, 검사 항목별 실패 시도 수, 입력별 집계, 토큰·비용."""
    failed = [r for r in records if r["status"] == "FAILED"]
    causes = Counter(failure_cause(r) for r in failed)
    # 한 시도에 같은 검사 사유가 여러 개여도 한 번만 센다(재시도로 버린 시도 포함).
    check_attempts = Counter(
        check
        for r in records
        for a in r.get("failedAttempts", [])
        for check in check_names(a["reasons"])
    )
    usage = [u for r in records for u in r["usage"]]
    costs = [u["total_cost"] for u in usage if "total_cost" in u]
    by_case = {}
    for no in dict.fromkeys(r["case"] for r in records):
        rs = [r for r in records if r["case"] == no]
        by_case[no] = {
            "runs": len(rs),
            "failed": sum(r["status"] == "FAILED" for r in rs),
            "retried": sum(r.get("attempts", 0) > 1 for r in rs),
            "attempts": sum(r.get("attempts", 0) for r in rs),
            "failedChecks": dict(
                Counter(
                    check
                    for r in rs
                    for a in r.get("failedAttempts", [])
                    for check in check_names(a["reasons"])
                ).most_common()
            ),
        }
    return {
        "runs": len(records),
        "failed": len(failed),
        "failRate": len(failed) / len(records) if records else None,
        "firstTryPassed": sum(
            r["status"] == "COMPLETED" and r["attempts"] == 1 for r in records
        ),
        "attempts": sum(r.get("attempts", 0) for r in records),
        "causes": dict(causes.most_common()),
        "failedCheckAttempts": dict(check_attempts.most_common()),
        "byCase": by_case,
        "llmCalls": sum(len(r["replies"]) for r in records),
        "inputTokens": sum(u.get("input_tokens", 0) for u in usage),
        "outputTokens": sum(u.get("output_tokens", 0) for u in usage),
        "costUsd": round(sum(costs), 4) if costs else None,
    }


class OverBudget(Exception):
    """누적 비용이 상한을 넘어 이 회차를 시작하지 않는다."""


class BudgetGate:
    """run_once가 얻는 세마포어. 실제 실행 직전에 누적 비용을 확인해 상한을 넘었으면 들어가지 못하게 한다."""

    def __init__(self, concurrency: int, max_cost: float) -> None:
        self.sem = asyncio.Semaphore(concurrency)
        self.max_cost = max_cost
        self.spent = 0.0

    async def __aenter__(self) -> None:
        await self.sem.acquire()
        if self.spent > self.max_cost:
            self.sem.release()
            raise OverBudget

    async def __aexit__(self, *exc) -> None:
        self.sem.release()


async def run_all(run_once, cases, runs: int, max_cost: float, concurrency: int):
    """회차를 번호순으로 돌린다(입력별 회차 수가 고르게 쌓인다). (기록, 비용 상한으로 멈췄는지)를 돌려준다.

    이미 시작한 동시 실행은 끝까지 가므로 상한을 동시 실행 수만큼은 넘을 수 있다.
    """
    gate = BudgetGate(concurrency, max_cost)
    records: list[dict] = []
    stopped = False

    async def one(case, run_no: int) -> None:
        nonlocal stopped
        try:
            record = await run_once(case, run_no, gate)
        except OverBudget:
            stopped = True
            return
        gate.spent += sum(u.get("total_cost", 0) for u in record["usage"])
        records.append(record)

    await asyncio.gather(*(one(c, n) for n in range(1, runs + 1) for c in cases))
    return records, stopped


def pct(part: int, whole: int) -> str:
    return f"{part}/{whole} ({part / whole:.1%})" if whole else "-"


def markdown(meta: dict, summary: dict, names: dict[int, str]) -> str:
    runs, failed = summary["runs"], summary["failed"]
    cost = summary["costUsd"]
    lines = [
        f"# 인사이트 반복 실행 결과 {meta['date']}",
        "",
        f"- Jira ROC-225, NFR-004 관련. 실행: `evals/insight/repeat.py`, 원문: `{meta['json']}`",
        f"- 모델 `{meta['model']}`, 코드 `{meta['commit']}`, 입력 {len(names)}종 × {meta['runsPerCase']}회, 한 회차 = 재시도(최대 3번) 포함 실제 인사이트 그래프 1번",
        f"- 비용 상한 ${meta['maxCostUsd']}: {'도달해 남은 회차를 멈춤' if meta['stoppedByBudget'] else '도달하지 않음'}. 소요 {meta['seconds']}초, 동시 {meta['concurrency']}건",
        "",
        "## 요약",
        "",
        "| 항목 | 결과 |",
        "|---|---|",
        f"| 총 회차 | {runs} |",
        f"| 최종 실패(FAILED) | {pct(failed, runs)} |",
        f"| 첫 시도에 통과 | {pct(summary['firstTryPassed'], runs)} |",
        f"| 시도 합계(LLM 호출) | {summary['attempts']}번({summary['llmCalls']}번 응답 기록) |",
        f"| 토큰 | 입력 {summary['inputTokens']:,} / 출력 {summary['outputTokens']:,} |",
        f"| 비용 | {'$' + format(cost, '.4f') if cost is not None else '모름'} (LiteLLM 가격표 값 합) |",
        "",
        "## 최종 실패 원인 분포",
        "",
        "| 원인 | 횟수 | 실패 중 비율 |",
        "|---|---|---|",
    ]
    lines += [
        f"| {cause} | {n} | {pct(n, failed)} |"
        for cause, n in summary["causes"].items()
    ] or ["| (실패 없음) | 0 | - |"]
    lines += [
        "",
        "원인은 ROC-211 코드로 정했다: AI_UNAVAILABLE=LLM 호출, INSIGHT_VALIDATION_FAILED=검증, NO_DATA=표본 부족, 그 밖=기타.",
        "",
        "## 검사 항목별 실패 시도 수",
        "",
        "재시도로 버린 시도를 포함해 실패 사유 접두어별로 센 값이다(`llm`은 LLM 호출 오류).",
        "",
        "| 검사 | 실패한 시도 수 | 전체 시도 중 |",
        "|---|---|---|",
    ]
    lines += [
        f"| {check} | {n} | {pct(n, summary['attempts'])} |"
        for check, n in summary["failedCheckAttempts"].items()
    ] or ["| (없음) | 0 | - |"]
    lines += [
        "",
        "## 입력별",
        "",
        "| # | 입력 | 회차 | 최종 실패 | 재시도한 회차 | 시도 합계 | 실패한 검사(시도 수) |",
        "|---|---|---|---|---|---|---|",
    ]
    for no, c in summary["byCase"].items():
        checks = ", ".join(f"{k} {v}" for k, v in c["failedChecks"].items()) or "-"
        lines.append(
            f"| {no} | {names[no]} | {c['runs']} | {pct(c['failed'], c['runs'])} | "
            f"{c['retried']} | {c['attempts']} | {checks} |"
        )
    return "\n".join(lines) + "\n"


async def main() -> None:
    parser = argparse.ArgumentParser(description="인사이트 반복 실행(ROC-225)")
    parser.add_argument("--runs", type=int, default=RUNS, help="입력마다 회차 수")
    parser.add_argument(
        "--cases", default=",".join(map(str, CASE_NOS)), help="cases.py 번호"
    )
    parser.add_argument("--max-cost", type=float, default=MAX_COST_USD)
    parser.add_argument(
        "--out", type=Path, help=f"결과 폴더(기본 {OUT_DIR}, 시범 실행은 꼭 지정)"
    )
    args = parser.parse_args()

    from evals.insight import run
    from evals.insight.cases import CASES

    if run.settings.LLM_MOCK:
        sys.exit(
            "LLM_MODE=mock이면 실제 출력을 평가할 수 없습니다. LLM_MODE를 비우세요."
        )
    if not os.getenv("OPENAI_API_KEY"):
        sys.exit("OPENAI_API_KEY가 셸 환경 변수에 없습니다.")
    if args.runs != RUNS and args.out is None:
        sys.exit("--runs를 바꿔 돌릴 때는 --out으로 다른 폴더를 지정하세요.")
    out = args.out or OUT_DIR
    chosen = [int(n) for n in args.cases.split(",")]
    unknown = set(chosen) - {c.no for c in CASES}
    if unknown:
        sys.exit(f"cases.py에 없는 사례 번호: {sorted(unknown)}")
    cases = [c for c in CASES if c.no in chosen]

    today = datetime.now(ZoneInfo("Asia/Seoul")).date().isoformat()
    md_path, json_path = (out / f"insight-repeat-{today}{e}" for e in (".md", ".json"))
    # 비용을 쓰기 전에 거부한다. 기존 결과는 덮어쓰지 않는다.
    if md_path.exists() or json_path.exists():
        sys.exit(
            f"{md_path.name}·{json_path.name}가 이미 있습니다. --out으로 다른 폴더를 지정하세요."
        )
    run.record_calls()
    started = time.perf_counter()
    records, stopped = await run_all(
        run.run_once, cases, args.runs, args.max_cost, run.CONCURRENCY
    )
    out.mkdir(parents=True, exist_ok=True)
    meta = {
        "date": today,
        "model": run.settings.INSIGHT_MODEL,
        "commit": run.git_commit(),
        "runsPerCase": args.runs,
        "maxCostUsd": args.max_cost,
        "stoppedByBudget": stopped,
        "seconds": round(time.perf_counter() - started),
        "concurrency": run.CONCURRENCY,
        "json": json_path.name,
    }
    records.sort(key=lambda r: (r["case"], r["run"]))
    summary = summarize_repeat(records)
    json_path.write_text(
        json.dumps(
            {"meta": meta, "summary": summary, "records": records},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    md_path.write_text(
        markdown(meta, summary, {c.no: c.name for c in cases}), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"결과: {md_path}, {json_path}")


if __name__ == "__main__":
    asyncio.run(main())
