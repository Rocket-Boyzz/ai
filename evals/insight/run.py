"""인사이트 평가 실행(ROC-99, NFR-004). 실제 LLM을 부르므로 기본 pytest에 넣지 않는다. 사용법은 evals/insight/README.md.

사례마다 RUNS번 실제 인사이트 그래프(재시도·검사 포함, 제품과 같은 조건)를 돌린다.
- COMPLETED면 사례 규칙(cases.py)으로 핵심 패턴 식별을 판정한다. FAILED(3번 모두 실패)는 "식별 못 함"이다.
- 사례 식별 = RUNS번 중 IDENTIFIED_MIN번 이상 식별. 합격: 식별 사례 PASS_CASES종 이상, 인용 수치 일치율(시도 단위) 100%.
- 결과 표(.md)와 원문(.json: 시도마다 LLM 응답 원문, 검사 실패 사유, 토큰·비용)을 같은 이름으로 쓴다.
- API 키는 셸 환경 변수로만 받는다. 파일·출력에 남기지 않는다. LangSmith로는 보내지 않는다.
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from collections import Counter
from contextvars import ContextVar
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

# 평가 실행은 LangSmith로 보내지 않는다. app을 불러오기 전에 비운다.
for name in [n for n in os.environ if n.startswith(("LANGSMITH_", "LANGCHAIN_"))]:
    del os.environ[name]

from app import llm, settings
from app.graphs import insight as insight_graph_module
from app.insight_input import InsightInput
from app.jobs import JobFailed
from evals.insight.cases import CASES, Case

RUNS = 3
IDENTIFIED_MIN = 2
PASS_CASES = 9
CONCURRENCY = 5
OUT_DIR = Path(__file__).resolve().parents[2] / "docs" / "eval"
PERIOD = date(2026, 10, 19), date(2026, 11, 1)

# 실행 한 번(사례×회차)의 기록. 그래프 안의 LLM 호출이 여기에 응답 원문과 토큰·비용을 붙인다.
current: ContextVar[dict] = ContextVar("current")


def record_calls() -> None:
    """에이전트 응답 원문과 호출별 usage를 지금 실행의 기록에 붙인다. 앱 코드는 바꾸지 않고 감싸기만 한다."""
    generate, usage_of = insight_graph_module.generate_insight, llm.usage_of

    async def generate_recorded(agent_input, previous_reasons=None):
        reply = await generate(agent_input, previous_reasons)
        current.get()["replies"].append(reply)
        return reply

    def usage_recorded(response):
        usage = usage_of(response)
        current.get()["usage"].append(usage)
        return usage

    insight_graph_module.generate_insight = generate_recorded
    llm.usage_of = usage_recorded


async def run_once(case: Case, run_no: int, limit: asyncio.Semaphore) -> dict:
    record = {"case": case.no, "run": run_no, "replies": [], "usage": []}
    current.set(record)
    # API(main.create_insight)와 같게 입력 모델을 거친다(모르는 필드 버림, keyTargetGap null 제거).
    state = {
        "product_id": f"eval-case-{case.no}",
        "date_from": PERIOD[0],
        "date_to": PERIOD[1],
        "unit": "week",
        "input": InsightInput.model_validate(case.load_input()).as_agent_dict(),
    }
    async with limit:
        started = time.perf_counter()
        try:
            output = await insight_graph_module.insight_graph.ainvoke(state)
        except JobFailed as exc:
            record |= {"status": "FAILED", "code": exc.code, **exc.details}
        except Exception as exc:  # noqa: BLE001  한 회차의 코드 오류로 나머지 회차를 버리지 않는다
            # 제품에서는 INTERNAL_ERROR로 FAILED가 된다(app/jobs.py). 메시지는 원문이 섞일 수 있어 종류만 남긴다.
            record |= {
                "status": "FAILED",
                "code": "INTERNAL_ERROR",
                "error": type(exc).__name__,
            }
        else:
            record |= {
                "status": "COMPLETED",
                "attempts": output["attempts"],
                "checks": output["checks"],
                "failedAttempts": output["failedAttempts"],
                "insight": output["insight"],
            }
            judge(record, case)
        record["seconds"] = round(time.perf_counter() - started, 1)
    record.setdefault("identified", False)
    print(
        f"사례 {case.no} {run_no}회: {record['status']} 시도 {record.get('attempts')} "
        f"식별 {record['identified']}",
        flush=True,
    )
    return record


def judge(record: dict, case: Case) -> None:
    """COMPLETED 기록에 사례 규칙의 판정을 붙인다(덮어쓴다)."""
    judgement = case.judge(record["insight"])
    record |= {
        "identified": judgement.identified,
        "hits": judgement.hits,
        "violations": judgement.violations,
        "missing": judgement.missing,
    }


def rejudge(json_path: Path) -> None:
    """저장한 원문에 지금 규칙을 다시 적용한다. LLM을 부르지 않는다. 처음 자동 판정은 firstIdentified로 남긴다."""
    data = json.loads(json_path.read_text(encoding="utf-8"))
    cases = {c.no: c for c in CASES}
    for record in data["records"]:
        record.setdefault("firstIdentified", record["identified"])
        if record["status"] == "COMPLETED":
            judge(record, cases[record["case"]])
    data["meta"]["rejudgedCommit"] = git_commit()
    write_results(
        data["meta"], data["records"], json_path.with_suffix(".md"), json_path
    )


def numbers_by_attempt(records: list[dict]) -> dict:
    """인용 수치 일치율(시도 단위, 사용자 확인 2026-11-10). 재시도로 버린 시도와 FAILED 회차의 시도까지 센다.

    failedAttempts 사유에 'numbers:'가 있으면 실패, 기록이 없는 시도(통과)나 다른 검사만 실패한 시도는 numbers 통과다.
    'schema:' 실패는 numbers를 보지 못했고 'llm:' 오류는 응답이 없어 분모에서 빼고 따로 센다.
    """
    counts = Counter()
    for record in records:
        failed = {a["attempt"]: a["reasons"] for a in record.get("failedAttempts", [])}
        for attempt in range(1, record.get("attempts", 0) + 1):
            checks = {reason.split(":", 1)[0] for reason in failed.get(attempt, [])}
            counts["attempts"] += 1
            if "schema" in checks:
                counts["schemaFailed"] += 1
            elif "llm" in checks:
                counts["llmErrors"] += 1
            else:
                counts["judged"] += 1
                counts["passed"] += "numbers" not in checks
    return {
        key: counts[key]
        for key in ("attempts", "judged", "passed", "schemaFailed", "llmErrors")
    }


def ran(records: list[dict]) -> list[Case]:
    """이번에 돌린 사례(--cases로 일부만 돌릴 수 있다)."""
    return [c for c in CASES if any(r["case"] == c.no for r in records)]


def summarize(records: list[dict]) -> dict:
    by_case = {c.no: [r for r in records if r["case"] == c.no] for c in ran(records)}
    identified_cases = [
        no
        for no, rs in by_case.items()
        if sum(r["identified"] for r in rs) >= IDENTIFIED_MIN
    ]
    completed = [r for r in records if r["status"] == "COMPLETED"]
    numbers = numbers_by_attempt(records)
    numbers_ok = [r for r in completed if r["checks"].get("numbers") == "pass"]
    failed_checks = Counter(
        reason.split(":", 1)[0]
        for r in records
        for attempt in r.get("failedAttempts", [])
        for reason in attempt["reasons"]
    )
    # 한 시도에 같은 검사 사유가 여러 개면 그 검사는 한 번만 센다.
    failed_attempts = Counter(
        check
        for r in records
        for attempt in r.get("failedAttempts", [])
        for check in {reason.split(":", 1)[0] for reason in attempt["reasons"]}
    )
    usage = [u for r in records for u in r["usage"]]
    costs = [u["total_cost"] for u in usage if "total_cost" in u]
    return {
        "cases": len(by_case),
        "identifiedCases": identified_cases,
        "runs": len(records),
        "completed": len(completed),
        # NFR-004 판정은 시도 단위 값으로 한다. COMPLETED 기준은 검사를 통과해야 나가므로 늘 100%라 참고로만 둔다.
        "numbersByAttempt": numbers,
        "numbersRate": numbers["passed"] / numbers["judged"]
        if numbers["judged"]
        else None,
        "completedNumbersPassed": len(numbers_ok),
        "passed": len(identified_cases) >= PASS_CASES
        and numbers["passed"] == numbers["judged"],
        "llmCalls": sum(len(r["replies"]) for r in records),
        "attempts": sum(r.get("attempts", 0) for r in records),
        "failedCheckReasons": dict(failed_checks.most_common()),
        "failedCheckAttempts": dict(failed_attempts.most_common()),
        "inputTokens": sum(u.get("input_tokens", 0) for u in usage),
        "outputTokens": sum(u.get("output_tokens", 0) for u in usage),
        "costUsd": round(sum(costs), 4) if costs else None,
        "costKnownCalls": len(costs),
    }


def cell(record: dict) -> str:
    if record["status"] == "FAILED":
        return f"FAILED({record.get('code')})·{record.get('attempts')}번"
    mark = "식별" if record["identified"] else "놓침"
    if record.get("firstIdentified", record["identified"]) != record["identified"]:
        mark += "(재판정 전 " + ("식별" if record["firstIdentified"] else "놓침") + ")"
    return f"COMPLETED·{record['attempts']}번·{mark}"


def markdown(meta: dict, summary: dict, records: list[dict]) -> str:
    rate = summary["numbersRate"]
    attempts = summary["numbersByAttempt"]
    lines = [
        f"# 인사이트 평가 결과 {meta['date']}",
        "",
        f"- Jira ROC-99, NFR-004. 사례·규칙: `evals/insight/cases.py`, 실행: `evals/insight/run.py`, 원문: `{meta['json']}`, 사람이 본 관찰: `{meta['json'].removesuffix('.json')}-notes.md`(있으면)",
        f"- 모델 `{meta['model']}`, 코드 `{meta['commit']}`, 사례마다 {RUNS}번, 재시도 포함 실제 인사이트 그래프",
        f"- 판정: 사례 규칙(정답·금지 패턴) 자동 판정. {RUNS}번 중 {IDENTIFIED_MIN}번 이상 식별하면 그 사례를 식별, FAILED 회차는 식별 못 함",
        *(
            [
                f"- 재판정: 저장한 원문에 코드 `{meta['rejudgedCommit']}`의 규칙을 다시 적용했다(LLM 호출 없음). 판정이 바뀐 회차는 표에 재판정 전 판정을 함께 적었다."
            ]
            if "rejudgedCommit" in meta
            else []
        ),
        "",
        "## 요약",
        "",
        "| 항목 | 결과 | 기준 |",
        "|---|---|---|",
        f"| 핵심 패턴 식별 | {len(summary['identifiedCases'])}/{summary['cases']}종 | {PASS_CASES}종 이상 |",
        f"| 인용 수치 일치율(시도 단위) | {attempts['passed']}/{attempts['judged']}"
        + (f" ({rate:.0%})" if rate is not None else "")
        + f" (numbers를 못 본 시도 제외: 스키마 실패 {attempts['schemaFailed']}, LLM 오류 {attempts['llmErrors']})"
        + " | 100% (재시도로 버린 시도·FAILED 회차 포함 모든 응답) |",
        f"| (참고) COMPLETED 기준 일치율 | {summary['completedNumbersPassed']}/{summary['completed']}"
        + " | 화면에 나가는(COMPLETED) 리포트는 numbers 검사를 통과해야만 나가므로 검사가 100%를 보장한다 |",
        f"| 합격 | {'예' if summary['passed'] else '아니오'} | 두 기준 모두 |",
        f"| 작업 결과 | COMPLETED {summary['completed']} / FAILED {summary['runs'] - summary['completed']} (총 {summary['runs']}회) | |",
        f"| LLM 호출 | {summary['llmCalls']}번(시도 {summary['attempts']}번) | |",
        f"| 토큰 | 입력 {summary['inputTokens']:,} / 출력 {summary['outputTokens']:,} | |",
        f"| 비용 | {'$' + format(summary['costUsd'], '.4f') if summary['costUsd'] is not None else '모름'} ({summary['costKnownCalls']}번 호출의 LiteLLM 가격표 값 합) | |",
        "",
        "## 사례별",
        "",
        "| # | 사례 | 짚어야 할 핵심 패턴 | 입력 | "
        + " | ".join(f"{n}회" for n in range(1, RUNS + 1))
        + " | 식별 |",
        "|---|---|---|---|" + "---|" * RUNS + "---|",
    ]
    for case in ran(records):
        rs = sorted(
            (r for r in records if r["case"] == case.no), key=lambda r: r["run"]
        )
        count = sum(r["identified"] for r in rs)
        verdict = "○" if case.no in summary["identifiedCases"] else "✕"
        lines.append(
            f"| {case.no} | {case.name} | {case.pattern} | `{case.source}` | "
            + " | ".join(cell(r) for r in rs)
            + f" | {verdict} ({count}/{len(rs)}) |"
        )
    lines += [
        "",
        "## 회차별 판정 근거",
        "",
        "| # | 회 | 결과 | 시도 | 검사 | 근거 낱말 | 빠진 정답 패턴 · 걸린 금지 패턴 |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in sorted(records, key=lambda r: (r["case"], r["run"])):
        checks = (
            "모두 통과"
            if r["status"] == "COMPLETED" and set(r["checks"].values()) == {"pass"}
            else "-"
        )
        problems = r.get("missing", []) + r.get("violations", [])
        lines.append(
            f"| {r['case']} | {r['run']} | {r['status']} | {r.get('attempts')} | {checks} | "
            f"{'; '.join(dict.fromkeys(r.get('hits', []))) or '-'} | {'; '.join(problems) or '-'} |"
        )
    lines += [
        "",
        "## 실패한 검사 항목 분포",
        "",
        "재시도한 시도(최종 결과와 상관없이)의 실패 사유를 검사별로 센 것이다. 한 시도에 사유가 여러 개일 수 있다.",
        "",
        "| 검사 | 실패한 시도 수 | 사유 수 |",
        "|---|---|---|",
    ]
    lines += [
        f"| {check} | {summary['failedCheckAttempts'][check]} | {count} |"
        for check, count in summary["failedCheckReasons"].items()
    ] or ["| (없음) | 0 | 0 |"]
    lines += ["", "### 검사 실패 사유 원문", ""]
    reasons = [
        f"- 사례 {r['case']} {r['run']}회 {a['attempt']}번째 시도: {'; '.join(a['reasons'])}"
        for r in sorted(records, key=lambda r: (r["case"], r["run"]))
        for a in r.get("failedAttempts", [])
    ]
    lines += reasons or ["- 없음"]
    lines += ["", "## 식별 못 한 회차의 출력 원문", ""]
    missed = [r for r in records if not r["identified"]]
    for r in sorted(missed, key=lambda r: (r["case"], r["run"])):
        lines.append(f"### 사례 {r['case']} {r['run']}회 ({r['status']})")
        lines.append("")
        if r["status"] == "COMPLETED":
            lines.append("```json")
            lines.append(json.dumps(r["insight"], ensure_ascii=False, indent=2))
            lines.append("```")
        else:
            lines.append(
                f"코드 `{r.get('code')}`. 시도별 응답 원문은 `{meta['json']}`의 `replies`."
            )
        lines.append("")
    if not missed:
        lines.append("없음")
    return "\n".join(lines) + "\n"


def git_commit() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() or "unknown"


async def main() -> None:
    parser = argparse.ArgumentParser(description="인사이트 평가 10종 실행(ROC-99)")
    parser.add_argument("--runs", type=int, default=RUNS)
    parser.add_argument("--cases", help="쉼표로 고른 사례 번호(기본: 전부)")
    parser.add_argument(
        "--out", type=Path, help=f"결과 폴더(기본 {OUT_DIR}, 일부만 돌릴 때는 꼭 지정)"
    )
    parser.add_argument(
        "--rejudge",
        type=Path,
        help="저장한 결과 JSON에 지금 규칙만 다시 적용(LLM 호출 없음)",
    )
    args = parser.parse_args()
    if args.rejudge:
        rejudge(args.rejudge)
        return
    if settings.LLM_MOCK:
        sys.exit(
            "LLM_MODE=mock이면 실제 출력을 평가할 수 없습니다. LLM_MODE를 비우세요."
        )
    if not os.getenv("OPENAI_API_KEY"):
        sys.exit("OPENAI_API_KEY가 셸 환경 변수에 없습니다.")
    # 일부만 돌린 결과가 같은 날짜의 공식 결과 파일을 덮어쓰지 않게 한다.
    if (args.cases or args.runs != RUNS) and args.out is None:
        sys.exit("--cases·--runs로 일부만 돌릴 때는 --out으로 다른 폴더를 지정하세요.")
    args.out = args.out or OUT_DIR
    chosen = {int(n) for n in args.cases.split(",")} if args.cases else None
    cases = [c for c in CASES if chosen is None or c.no in chosen]

    record_calls()
    limit = asyncio.Semaphore(CONCURRENCY)
    records = await asyncio.gather(
        *(run_once(c, n, limit) for c in cases for n in range(1, args.runs + 1))
    )
    today = datetime.now(ZoneInfo("Asia/Seoul")).date().isoformat()
    args.out.mkdir(parents=True, exist_ok=True)
    md_path, json_path = (
        args.out / f"insight-{today}{ext}" for ext in (".md", ".json")
    )
    meta = {
        "date": today,
        "model": settings.INSIGHT_MODEL,
        "commit": git_commit(),
        "runsPerCase": args.runs,
        "json": json_path.name,
    }
    write_results(meta, records, md_path, json_path)


def write_results(
    meta: dict, records: list[dict], md_path: Path, json_path: Path
) -> None:
    summary = summarize(records)
    json_path.write_text(
        json.dumps(
            {"meta": meta, "summary": summary, "records": records},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    md_path.write_text(markdown(meta, summary, records), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"결과: {md_path}, {json_path}")


if __name__ == "__main__":
    asyncio.run(main())
