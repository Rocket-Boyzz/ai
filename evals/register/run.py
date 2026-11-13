"""상품 등록 평가 실행(ROC-98, NFR-005). 실제 LLM을 부르므로 기본 pytest에 넣지 않는다. 사용법은 evals/register/README.md.

사례 30건을 두 경로로 한 번씩 실제 그래프로 돌린다(제품과 같은 조건).
- 아이디어 분석부터: 1차 분석 그래프(분류·요소 분해) → 고정 네이버 값으로 이어 가 트렌드 해석 → 설명 초안 그래프(카테고리·키워드는 1차 결과)
- 상품 페이지 바로 만들기: 설명 초안 그래프(기업이 고른 카테고리)
- 판정은 규칙(cases.py)으로 한다. LLM 판정은 쓰지 않는다. 합격: 전체 충족률 90% 이상(27/30). 경로별 충족률도 적는다.
- 누적 비용이 COST_LIMIT_USD를 넘으면 남은 사례를 시작하지 않고 멈춘다.
- API 키는 셸 환경 변수로만 받는다. 파일·출력에 남기지 않는다. LangSmith로는 보내지 않는다.
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
from collections import Counter
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

# 평가 실행은 LangSmith로 보내지 않는다. app을 불러오기 전에 비운다.
for name in [n for n in os.environ if n.startswith(("LANGSMITH_", "LANGCHAIN_"))]:
    del os.environ[name]

from langgraph.types import Command

from app import llm, settings
from app.agents import elements as elements_agent
from app.agents import intro_check as intro_check_agent
from app.agents import intro_draft as intro_draft_agent
from app.agents import trend as trend_agent
from app.classification import decisions
from app.graphs.idea_analysis import idea_analysis_graph
from app.graphs.intro_draft import intro_draft_graph
from app.jobs import JobFailed, thread_config
from evals.register.cases import (
    CASES,
    DIRECT,
    IDEA,
    PATH_NAMES,
    SERVICE_CATEGORIES,
    Case,
    judge,
    synthetic_naver_body,
)

PASS_RATE = 0.9
CONCURRENCY = 5
COST_LIMIT_USD = 2.0
OUT_DIR = Path(__file__).resolve().parents[2] / "docs" / "eval"

current: ContextVar[dict] = ContextVar("current")
spent = [0.0]  # 누적 비용(USD). 사례 시작 전에 상한을 확인한다.


def record_calls() -> None:
    """LLM 응답 원문과 호출별 usage를 지금 실행의 기록에 붙인다. 앱 코드는 바꾸지 않고 감싸기만 한다."""

    def wrap_complete(stage: str, module) -> None:
        original = module.complete_json

        async def recorded(*args, **kwargs):
            content = await original(*args, **kwargs)
            current.get()["replies"].append({"stage": stage, "content": content})
            return content

        module.complete_json = recorded

    for stage, module in (
        ("elements", elements_agent),
        ("trend", trend_agent),
        ("draft", intro_draft_agent),
        ("check", intro_check_agent),
    ):
        wrap_complete(stage, module)

    def wrap_usage(owner, attr: str) -> None:
        original = getattr(owner, attr)

        def recorded(*args):
            usage = original(*args)
            current.get()["usage"].append(usage)
            spent[0] += usage.get("total_cost", 0)
            return usage

        setattr(owner, attr, recorded)

    wrap_usage(llm, "usage_of")
    wrap_usage(decisions, "decision_usage")


async def run_draft(case: Case, category_name: str, keywords: list[str]) -> dict:
    return await intro_draft_graph.ainvoke(
        {
            "name": case.name,
            "category_name": category_name,
            "unit_label": case.unit_label,
            "key_features": case.key_features,
            "keywords": keywords,
        }
    )


async def run_idea(case: Case) -> dict:
    state = {"one_liner": case.one_liner, "categories": SERVICE_CATEGORIES}
    config = thread_config(f"register-eval-{case.no}-{uuid.uuid4()}")
    stage = "phase_one"
    try:
        first = await idea_analysis_graph.ainvoke(state, config)
        waiting = first.pop("__interrupt__", None)
        result = waiting[0].value if waiting else first
        if waiting:
            stage = "trend"
            naver = synthetic_naver_body(result["elements"]) | {
                "oneLiner": case.one_liner,
                "category": {"path": result["category"]["path"]},
            }
            result = await idea_analysis_graph.ainvoke(Command(resume=naver), config)
        stage = "draft"
        draft = await run_draft(
            case, result["category"]["path"][-1], result["keywords"]
        )
    except JobFailed as exc:
        return {"status": "FAILED", "code": exc.code, "stage": stage, **exc.details}
    return {
        "status": "COMPLETED",
        "category": result["category"],
        "elements": result["elements"],
        "elementSource": result["elementSource"],
        "keywords": result["keywords"],
        "trend": bool(result.get("trend")),
        "draft": draft,
    }


async def run_direct(case: Case) -> dict:
    try:
        draft = await run_draft(case, case.category["path"][-1], [])
    except JobFailed as exc:
        return {"status": "FAILED", "code": exc.code, "stage": "draft", **exc.details}
    return {"status": "COMPLETED", "draft": draft}


async def run_once(case: Case, limit: asyncio.Semaphore) -> dict:
    record = {"case": case.no, "path": case.path, "replies": [], "usage": []}
    current.set(record)
    async with limit:
        if spent[0] > COST_LIMIT_USD:
            record |= {"status": "SKIPPED", "code": "COST_LIMIT", "stage": ""}
        else:
            started = time.perf_counter()
            try:
                run = run_idea if case.path == IDEA else run_direct
                record |= await run(case)
            except Exception as exc:  # noqa: BLE001  한 사례의 코드 오류로 나머지를 버리지 않는다(메시지에 원문이 섞일 수 있어 종류만)
                record |= {
                    "status": "FAILED",
                    "code": "INTERNAL_ERROR",
                    "stage": type(exc).__name__,
                }
            record["seconds"] = round(time.perf_counter() - started, 1)
    apply_judgement(record, case)
    print(
        f"사례 {case.no}({PATH_NAMES[case.path]}): {record['status']} 충족 {record['met']}"
        f" 누적 ${spent[0]:.4f}",
        flush=True,
    )
    return record


def apply_judgement(record: dict, case: Case) -> None:
    problems = judge(case, record)
    record |= {"met": not problems, "problems": problems}


def rejudge(json_path: Path) -> None:
    """저장한 원문에 지금 규칙을 다시 적용한다. LLM을 부르지 않는다."""
    data = json.loads(json_path.read_text(encoding="utf-8"))
    cases = {c.no: c for c in CASES}
    for record in data["records"]:
        record.setdefault("firstMet", record["met"])
        apply_judgement(record, cases[record["case"]])
    data["meta"]["rejudgedCommit"] = git_commit()
    write_results(
        data["meta"], data["records"], json_path.with_suffix(".md"), json_path
    )


def summarize(records: list[dict]) -> dict:
    paths = {}
    for path in (IDEA, DIRECT):
        rs = [r for r in records if r["path"] == path]
        if rs:
            paths[path] = {"total": len(rs), "met": sum(r["met"] for r in rs)}
    total = len(records)
    met = sum(r["met"] for r in records)
    usage = [u for r in records for u in r["usage"]]
    costs = [u["total_cost"] for u in usage if "total_cost" in u]
    kinds = Counter(
        p.split(":")[0].split(" (")[0] for r in records for p in r["problems"]
    )
    return {
        "total": total,
        "met": met,
        "rate": met / total if total else None,
        "passed": total == len(CASES) and met / total >= PASS_RATE,
        "paths": paths,
        "problemKinds": dict(kinds.most_common()),
        "skipped": sum(r["status"] == "SKIPPED" for r in records),
        "llmCalls": sum(len(r["replies"]) for r in records),
        "inputTokens": sum(u.get("input_tokens", 0) for u in usage),
        "outputTokens": sum(u.get("output_tokens", 0) for u in usage),
        "costUsd": round(sum(costs), 4) if costs else None,
        "costKnownCalls": len(costs),
        "seconds": round(sum(r.get("seconds", 0) for r in records), 1),
    }


def pct(part: int, whole: int) -> str:
    return f"{part}/{whole} ({part / whole:.0%})" if whole else "-"


def markdown(meta: dict, summary: dict, records: list[dict]) -> str:
    cases = {c.no: c for c in CASES}
    s = summary
    cost = "모름" if s["costUsd"] is None else f"${s['costUsd']:.4f}"
    lines = [
        f"# 상품 등록 평가 결과 {meta['date']}",
        "",
        f"- Jira ROC-98, NFR-005. 사례·규칙: `evals/register/cases.py`, 실행: `evals/register/run.py`, 원문: `{meta['json']}`",
        f"- 모델 `{meta['model']}`(분류 `{meta['decisionModel']}`), 코드 `{meta['commit']}`, 사례마다 1번, 실제 그래프. 네이버 값은 고정 합성값(외부 호출 없음)",
        "- 판정: 규칙 자동 판정. 정의는 ADR 2026-11-10-register-eval-scenarios(제안, 팀 확인 필요)",
        *(
            [
                f"- 재판정: 저장한 원문에 코드 `{meta['rejudgedCommit']}`의 규칙을 다시 적용했다(LLM 호출 없음)."
            ]
            if "rejudgedCommit" in meta
            else []
        ),
        "",
        "## 요약",
        "",
        "| 항목 | 결과 | 기준 |",
        "|---|---|---|",
        f"| 필수항목 충족(전체) | {pct(s['met'], s['total'])} | 90% 이상(30건 중 27건) |",
    ]
    lines += [
        f"| 필수항목 충족({PATH_NAMES[p]}) | {pct(v['met'], v['total'])} | 참고(경로별 90%는 제안) |"
        for p, v in s["paths"].items()
    ]
    lines += [
        f"| 합격 | {'예' if s['passed'] else '아니오'} | 전체 기준 |",
        f"| 중단(비용 상한) | {s['skipped']}건 | |",
        f"| LLM 호출(분류 제외) | {s['llmCalls']}번 | |",
        f"| 토큰 | 입력 {s['inputTokens']:,} / 출력 {s['outputTokens']:,} | |",
        f"| 비용 | {cost} ({s['costKnownCalls']}번 호출의 LiteLLM 가격표 값 합) | 상한 ${COST_LIMIT_USD} |",
        f"| 처리 시간 합 | {s['seconds']}초(동시 {CONCURRENCY}건씩 돌려 실제 경과는 더 짧다) | |",
        "",
        "## 사례별",
        "",
        "| # | 경로 | 입력 | 결과 | 충족 | 실패 사유 |",
        "|---|---|---|---|---|---|",
    ]
    for r in sorted(records, key=lambda r: r["case"]):
        c = cases[r["case"]]
        mark = "○" if r["met"] else "✕"
        first = r.get("firstMet", r["met"])
        if first != r["met"]:
            mark += f"(재판정 전 {'○' if first else '✕'})"
        problems = "; ".join(r["problems"]) or "-"
        lines.append(
            f"| {c.no} | {PATH_NAMES[c.path]} | {c.one_liner or c.name} | {r['status']} | {mark} | {problems} |"
        )
    lines += ["", "## 실패 사유 종류", ""]
    lines += [f"- {k}: {v}건" for k, v in s["problemKinds"].items()] or ["- 없음"]
    lines += ["", "## 설명 초안 원문", ""]
    for r in sorted(records, key=lambda r: r["case"]):
        draft = (r.get("draft") or {}).get("description")
        if draft:
            lines.append(f"- 사례 {r['case']}: {draft}")
    return "\n".join(lines) + "\n"


def git_commit() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() or "unknown"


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


async def main() -> None:
    parser = argparse.ArgumentParser(description="상품 등록 평가 30건 실행(ROC-98)")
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
    if args.cases and args.out is None:
        sys.exit("--cases로 일부만 돌릴 때는 --out으로 다른 폴더를 지정하세요.")
    args.out = args.out or OUT_DIR
    chosen = {int(n) for n in args.cases.split(",")} if args.cases else None
    cases = [c for c in CASES if chosen is None or c.no in chosen]

    record_calls()
    limit = asyncio.Semaphore(CONCURRENCY)
    records = await asyncio.gather(*(run_once(c, limit) for c in cases))
    today = datetime.now(ZoneInfo("Asia/Seoul")).date().isoformat()
    args.out.mkdir(parents=True, exist_ok=True)
    md_path, json_path = (
        args.out / f"register-{today}{ext}" for ext in (".md", ".json")
    )
    meta = {
        "date": today,
        "model": settings.INTRO_DRAFT_MODEL,
        "decisionModel": decisions.decision_model(),
        "commit": git_commit(),
        "json": json_path.name,
    }
    write_results(meta, records, md_path, json_path)


if __name__ == "__main__":
    asyncio.run(main())
