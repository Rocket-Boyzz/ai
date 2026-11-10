"""규칙 검사 vs LLM 판정 비교 측정 실행(ROC-253). 실제 LLM을 부르므로 기본 pytest에 넣지 않는다. 사용법은 evals/judge/README.md.

금지 표현 검사를 지금의 낱말 목록(규칙)만으로 할지, LLM 판정을 더할지 정하려고 둘을 같은 문장에 적용해 비교한다.
- 서비스 코드(app/)에 LLM 판정을 연결하지 않고 규칙 목록도 바꾸지 않는다. 평가 코드만 evals/judge에 있다.
- 문장: 직접 만든 문장(cases.py, 문장 하나씩 호출)과 저장된 실제 출력(출력 1건의 문장을 한 번에 호출). 같은 입력을 RUNS번 부른다.
- 결과 표(.md)와 원문(.json: 문장·규칙 판정·호출별 LLM 원문 판정·usage·시간)을 같은 이름으로 쓴다. 같은 날짜 결과가 있으면 거부한다.
- API 키는 셸 환경 변수로만 받는다. 파일·출력에 남기지 않는다. LangSmith로는 보내지 않는다.
- --dry-run: LLM 대신 고정 가짜 판정으로 전체 경로를 돈다(키·비용 없음, --out 필수).
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path

# 평가 실행은 LangSmith로 보내지 않는다. app을 불러오기 전에 비운다.
for name in [n for n in os.environ if n.startswith(("LANGSMITH_", "LANGCHAIN_"))]:
    del os.environ[name]

from app import budget, llm, settings
from app.tools import banned_judge
from evals.insight.repeat import BudgetGate, OverBudget
from evals.judge import cases, core, report, summary

RUNS = 3
CONCURRENCY = 5
MAX_COST_USD = 3.0
ATTEMPTS = 3  # 호출 하나당 최대 시도(최초 포함 3번, ai-agent-rules). 응답이 어긋나거나 일시 오류면 다시 부른다
# 비용을 모르는 시도(가격표에 없는 모델 등)는 토큰 수에 보수적(비싼) 단가를 곱한 값으로 상한 게이트를 올린다.
EST_INPUT_USD_PER_TOKEN = 5e-6
EST_OUTPUT_USD_PER_TOKEN = 1.5e-5
OUT_DIR = core.DOCS
USAGE_KEYS = ("input_tokens", "output_tokens", "total_tokens", "total_cost")

# 지금 시도에서 llm.complete_json이 남긴 usage들. 앱 코드는 바꾸지 않고 usage_of를 감싸 모은다.
current_usage: ContextVar[list] = ContextVar("current_usage")


def record_usage() -> None:
    usage_of = llm.usage_of

    def usage_recorded(response):
        usage = usage_of(response)
        current_usage.get().append(usage)
        return usage

    llm.usage_of = usage_recorded


async def real_complete(context: str, texts: list[str], run_no: int) -> str | None:
    # 생각 정도(reasoning_effort)는 보내지 않는다(모델 기본값).
    return await llm.complete_json(
        settings.BANNED_JUDGE_MODEL,
        banned_judge.SYSTEM_PROMPT,
        banned_judge.user_prompt(context, texts),
        banned_judge.RESPONSE_FORMAT,
    )


async def fake_complete(context: str, texts: list[str], run_no: int) -> str:
    """--dry-run의 고정 가짜 판정. LLM을 부르지 않는다.

    '것입니다'나 '후보'가 있으면 위반, 아니면 ok. 마지막 회차는 '타깃'이 있는 문장을 ok로 바꿔 흔들림 집계 경로도 돈다.
    """
    current_usage.get().append(
        {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "total_cost": 0.0}
    )
    results = []
    for no, text in enumerate(texts, 1):
        violation = ("것입니다" in text or "후보" in text) and not (
            run_no == RUNS and "타깃" in text
        )
        results.append(
            {
                "no": no,
                "verdict": "violation" if violation else "ok",
                "category": cases.LAUNCH if violation else None,
                "reason": "dry-run 가짜 판정",
            }
        )
    return json.dumps({"results": results}, ensure_ascii=False)


def estimated_cost(usages: list[dict]) -> tuple[float, bool]:
    """시도의 비용(USD)과 추정을 섞었는지. 비용을 아는 usage는 그 값, 모르면 토큰×보수적 단가다."""
    cost, estimated = 0.0, False
    for u in usages:
        if "total_cost" in u:
            cost += u["total_cost"]
        else:
            estimated = True
            cost += (
                u.get("input_tokens", 0) * EST_INPUT_USD_PER_TOKEN
                + u.get("output_tokens", 0) * EST_OUTPUT_USD_PER_TOKEN
            )
    return cost, estimated


def sum_usage(usages: list[dict]) -> dict:
    return {
        key: round(sum(u[key] for u in usages if key in u), 8)
        if key == "total_cost"
        else sum(u[key] for u in usages if key in u)
        for key in USAGE_KEYS
        if any(key in u for u in usages)
    }


async def judge_call(target: dict, run_no: int, gate: BudgetGate, complete) -> dict:
    """호출 하나(출력 1건의 문장 전부, 또는 직접 만든 문장 1개)를 부르고 검증한다.

    응답이 어긋나거나(개수·번호·값) 일시 오류면 최초 포함 ATTEMPTS번까지 부른다(재시도도 비용 상한 게이트를 거친다). 시도마다 시간·usage·오류·원문을 남긴다.
    설정 오류(400·401·403·404)는 다시 해도 같아서 다시 부르지 않는다. 끝까지 실패하면 status ERROR다.
    """
    keys = target["sentenceKeys"]
    record = {
        "id": f"{target['kind']}:{target['key']}:{run_no}",
        "kind": target["kind"],
        "run": run_no,
        "target": target["key"],
        "context": target["context"],
        "sentenceKeys": keys,
        "status": "OK",
        "seconds": 0.0,
        "attempts": [],
        "results": [],
        "error": None,
    }
    try:
        async with gate:
            for attempt_no in range(ATTEMPTS):
                if attempt_no and gate.spent > gate.max_cost:
                    record["error"] = "비용 상한 초과로 다시 부르지 않음"
                    break
                usages: list[dict] = []
                current_usage.set(usages)
                started = time.perf_counter()
                content, error, retry = None, None, True
                try:
                    content = await complete(target["context"], target["texts"], run_no)
                    parsed = banned_judge.parse_judgement(content, len(keys))
                except banned_judge.JudgeFormatError as exc:
                    error = str(exc)
                except Exception as exc:  # noqa: BLE001  호출 하나의 오류로 나머지 호출을 버리지 않는다
                    # 메시지에 프롬프트·응답 원문이 섞일 수 있어 종류만 남긴다.
                    error = type(exc).__name__
                    retry = not llm.is_config_error(exc)
                seconds = round(time.perf_counter() - started, 2)
                cost, estimated = estimated_cost(usages)
                record["attempts"].append(
                    {
                        "seconds": seconds,
                        "usage": sum_usage(usages),
                        "costEstimated": estimated,
                        "error": error,
                        "content": content,
                    }
                )
                record["seconds"] = round(record["seconds"] + seconds, 2)
                gate.spent += cost
                if error is None:
                    record["results"] = [
                        {
                            "key": key,
                            **{k: p[k] for k in ("verdict", "category", "reason")},
                        }
                        for key, p in zip(keys, parsed, strict=True)
                    ]
                    break
                record["error"] = error
                if not retry:
                    break
            if not record["results"]:
                record["status"] = "ERROR"
            else:
                record["error"] = None
    except OverBudget:
        record["status"] = "SKIPPED"
        record["error"] = "비용 상한 초과로 시작하지 않음"
    print(
        f"{record['kind']} {target['key']} {run_no}회: {record['status']}"
        + (f"({record['error']})" if record["error"] else ""),
        flush=True,
    )
    return record


def build_targets(sentences: list[dict], outputs: list[dict]) -> list[dict]:
    """호출 대상: 실제 출력은 출력 1건(문장 전부), 직접 만든 문장은 문장 1개."""
    by_key = {s["key"]: s for s in sentences}
    targets = [
        {
            "kind": "output",
            "key": o["key"],
            "context": o["context"],
            "sentenceKeys": o["sentenceKeys"],
            "texts": [by_key[k]["text"] for k in o["sentenceKeys"]],
        }
        for o in outputs
        if o["sentenceKeys"]
    ]
    targets += [
        {
            "kind": "sentence",
            "key": s["key"],
            "context": s["context"],
            "sentenceKeys": [s["key"]],
            "texts": [s["text"]],
        }
        for s in sentences
        if s["origin"] == "made"
    ]
    return targets


def git_commit() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() or "unknown"


def write_results(data: dict, labels: dict, md_path: Path, json_path: Path) -> None:
    result = summary.summarize(data, labels)
    out = {"meta": data["meta"], "summary": result} | {
        key: data[key] for key in ("skipped", "sentences", "outputs", "calls")
    }
    json_path.write_text(
        json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    md_path.write_text(
        report.markdown(data["meta"], result, data, labels), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                key: result[key]
                for key in ("catch", "falsePositive", "shaking", "errors", "usage")
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    print(f"결론: {report.conclusion_text(result)}")
    print(f"결과: {md_path}, {json_path}")


def rejudge(json_path: Path, labels_path: Path | None) -> None:
    """저장한 원문에 집계·채점만 다시 적용한다. LLM을 부르지 않는다."""
    data = json.loads(json_path.read_text(encoding="utf-8"))
    data["meta"]["rejudgedCommit"] = git_commit()
    labels = summary.load_labels(
        labels_path or json_path.with_name(json_path.stem + "-labels.json")
    )
    write_results(data, labels, json_path.with_suffix(".md"), json_path)


async def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="규칙 vs LLM 금지 표현 판정 비교(ROC-253)"
    )
    parser.add_argument(
        "--out", type=Path, help=f"결과 폴더(기본 {OUT_DIR}, --dry-run은 꼭 지정)"
    )
    parser.add_argument(
        "--max-cost",
        type=float,
        default=MAX_COST_USD,
        help="누적 비용 상한(USD). 넘으면 새 호출을 시작하지 않는다",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="LLM 대신 고정 가짜 판정으로 전체 경로만 돈다(--out 필수)",
    )
    parser.add_argument(
        "--rejudge",
        type=Path,
        help="저장한 결과 JSON에 집계·채점만 다시 적용(LLM 호출 없음)",
    )
    parser.add_argument(
        "--labels",
        type=Path,
        help="사람 채점 파일(기본: 결과 옆 judge-YYYY-MM-DD-labels.json, 없으면 빈 것)",
    )
    args = parser.parse_args(argv)
    if args.rejudge:
        rejudge(args.rejudge, args.labels)
        return
    if args.dry_run:
        if args.out is None:
            sys.exit(
                "--dry-run은 실제 결과를 덮어쓰지 않게 --out으로 폴더를 지정하세요."
            )
        complete = fake_complete
    else:
        if settings.LLM_MOCK:
            sys.exit(
                "LLM_MODE=mock이면 실제 판정을 잴 수 없습니다. LLM_MODE를 비우세요."
            )
        if not os.getenv("OPENAI_API_KEY"):
            sys.exit("OPENAI_API_KEY가 셸 환경 변수에 없습니다.")
        complete = real_complete
        record_usage()
    out = args.out or OUT_DIR
    today = datetime.now(budget.KST).date().isoformat()
    md_path, json_path = (out / f"judge-{today}{ext}" for ext in (".md", ".json"))
    # 비용을 쓰기 전에 거부한다. 기존 결과는 덮어쓰지 않는다.
    if md_path.exists() or json_path.exists():
        sys.exit(
            f"{md_path.name}·{json_path.name}가 이미 있습니다. --out으로 다른 폴더를 지정하세요."
        )

    real = core.collect_real()
    sentences = core.made() + real["sentences"]
    targets = build_targets(sentences, real["outputs"])
    gate = BudgetGate(CONCURRENCY, args.max_cost)
    started = time.perf_counter()
    # 회차 순서로 돌려 비용 상한에 걸려도 앞 회차가 먼저 채워진다.
    calls = await asyncio.gather(
        *(
            judge_call(t, run_no, gate, complete)
            for run_no in range(1, RUNS + 1)
            for t in targets
        )
    )
    out.mkdir(parents=True, exist_ok=True)
    data = {
        "meta": {
            "date": today,
            "model": settings.BANNED_JUDGE_MODEL,
            "commit": git_commit(),
            "runs": RUNS,
            "maxCostUsd": args.max_cost,
            "stoppedByBudget": any(c["status"] == "SKIPPED" for c in calls),
            "dryRun": args.dry_run,
            "seconds": round(time.perf_counter() - started),
            "concurrency": CONCURRENCY,
            "json": json_path.name,
        },
        "skipped": real["skipped"],
        "sentences": sentences,
        "outputs": real["outputs"],
        "calls": list(calls),
    }
    labels = summary.load_labels(args.labels or out / f"judge-{today}-labels.json")
    write_results(data, labels, md_path, json_path)


if __name__ == "__main__":
    asyncio.run(main())
