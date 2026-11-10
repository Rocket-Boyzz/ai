"""규칙 검사 vs LLM 판정 비교 결과 표(.md)(ROC-253). 집계(core.summarize)의 결과와 원문을 사람이 읽는 표로 쓴다."""

from evals.judge import cases
from evals.judge.summary import majority, votes_by_key


def pct(part: int, whole: int) -> str:
    return f"{part}/{whole} ({part / whole:.1%})" if whole else f"{part}/0 (-)"


def esc(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def vote_cell(vote: dict | None) -> str:
    if vote is None:
        return "없음"
    if vote["verdict"] == "ok":
        return "ok"
    return f"위반({vote['category'] or '-'})"


def rule_cell(sentence: dict) -> str:
    hits = sentence["rule"]["hits"]
    return "통과" if not hits else "실패(" + ", ".join(hits) + ")"


def seconds_cell(stats: dict | None, key: str) -> str:
    return "-" if stats is None else f"{stats[key]}초"


def conclusion_text(summary: dict) -> str:
    """결론 한 줄. 경계·잠정 표시와 판정 불가·오류·건너뜀·상한 중단을 붙인다."""
    errors = summary["errors"]
    text = summary["conclusion"]
    if summary["borderline"]:
        text += f" — 경계(판정 불가를 위반으로 본 최악 경계 결론: {summary['conclusionWorst']})"
    if summary["provisional"]:
        text += " — 채점 전(잠정)"
    note = f"판정 불가 {summary['undecidedUnits']}·오류 {errors['error']}·건너뜀 {errors['skipped']}"
    return text + f" ({note}{'·상한 중단' if errors['stoppedByBudget'] else ''})"


def markdown(meta: dict, summary: dict, data: dict, labels: dict | None = None) -> str:
    labels = labels or {}
    votes = votes_by_key(data)
    runs = meta.get("runs", 3)
    counts, errors = summary["counts"], summary["errors"]
    catch, fp, shake = summary["catch"], summary["falsePositive"], summary["shaking"]
    by_origin = summary["catchByOrigin"]
    verdict = conclusion_text(summary)
    worst, made_ok = summary["falsePositiveWorst"], summary["madeOkFalsePositive"]
    run_heads = " | ".join(f"LLM {n}회" for n in range(1, runs + 1))
    run_rules = "---|" * runs

    def cell_by_run(key: str) -> list[str]:
        by_run = {v["run"]: v for v in votes.get(key, [])}
        return [vote_cell(by_run.get(n)) for n in range(1, runs + 1)]

    def made_final(s: dict) -> str:
        result = majority([v["verdict"] for v in votes.get(s["key"], [])])
        return {"violation": "위반", "ok": "ok", None: "판정 불가"}[result]

    lines = [
        f"# 규칙 검사 vs LLM 판정 비교 결과 {meta['date']}",
        "",
        f"- Jira ROC-253. 직접 만든 문장 {counts['made']}개: `evals/judge/cases.py`, 실행: `evals/judge/run.py`, 원문: `{meta['json']}`",
        f"- 모델 `{meta['model']}`, 코드 `{meta['commit']}`, 같은 입력을 {runs}번 판정해 다수결. 서비스 코드(app/)와 규칙 목록은 바꾸지 않았다.",
        f"- 실제 출력: 인사이트 {counts['insightOutputs']}건·트렌드 해석 {counts['trendOutputs']}건, 문장 {counts['real']}개(같은 텍스트를 한 번만 센 고유 문장 {counts['realUnique']}개) (건너뜀: FAILED {data['skipped']['failedRecords']}건, 읽기 실패 {data['skipped']['parseFailures']}건)",
    ]
    if meta.get("dryRun"):
        lines.append(
            "- **dry-run: LLM을 부르지 않고 고정 가짜 판정으로 실행 경로만 확인한 결과다. 숫자는 의미가 없다.**"
        )
    if "rejudgedCommit" in meta:
        lines.append(
            f"- 재집계: 저장한 원문에 코드 `{meta['rejudgedCommit']}`로 집계·채점을 다시 적용했다(LLM 호출 없음)."
        )
    lines += [
        "",
        "## 결론",
        "",
        f"**{verdict}**",
        "",
        *(
            [
                f"**경고: 만든 정상 문장 오탐 {made_ok['flagged']}/{made_ok['total']}** (결론은 오탐 합계로 냈지만 직접 만든 정상 문장을 LLM이 위반으로 본 것이 있다)",
                "",
            ]
            if summary["madeOkWarning"]
            else []
        ),
        "| 지표 | 값 | 기준 |",
        "|---|---|---|",
        f"| 잡는 비율(규칙이 놓친 위반 중 LLM 다수결 위반) | {pct(catch['caught'], catch['total'])} | ≥ 80% |",
        f"| 오탐 비율(정답 ok 중 LLM 다수결 위반, 합계) | {pct(fp['total']['flagged'], fp['total']['total'])} | ≤ 1%(경고만은 ≤ 5%) |",
        f"| 오탐 최악 경계(판정 불가·표 부족 정상 문장을 위반으로 본 값) | {pct(worst['flagged'], worst['total'])} | 점추정과 결론이 다르면 경계 |",
        f"| 흔들림(3번 판정이 같지 않은 문장) | {pct(shake['shaky'], shake['total'])} | ≤ 5% |",
        f"| 흔들림 분모에서 빠진 문장(3번 다 받지 못함) | {shake['missing']}개 | - |",
        "",
        "도입 = 세 기준 모두 충족. 경고만 = 잡는 비율 ≥ 80%이고 오탐 ≤ 5%이지만 오탐 > 1% 또는 흔들림 > 5%. 보류 = 잡는 비율 < 80% 또는 오탐 > 5%.",
        "",
        "## 요약",
        "",
        "| 항목 | 직접 만든 문장 | 실제 출력 | 합계 |",
        "|---|---|---|---|",
        f"| 잡는 비율(규칙이 놓친 위반) | {pct(by_origin['made']['caught'], by_origin['made']['total'])} | {pct(by_origin['real']['caught'], by_origin['real']['total'])} | {pct(catch['caught'], catch['total'])} |",
        f"| 오탐 비율(정답 ok, negation 포함) | {pct(fp['made']['flagged'], fp['made']['total'])} | {pct(fp['real']['flagged'], fp['real']['total'])} | {pct(fp['total']['flagged'], fp['total']['total'])} |",
        "",
        f"- 다수결이 나지 않은(유효 판정 2개 미만이거나 2표 동률) 문장은 점추정에서 위반으로 세지 않았다: 잡는 비율 분모 {catch['undecided']}개, 오탐 분모 {fp['total']['undecided']}개. 최악 경계는 이를 위반으로 센 값이다.",
        f"- 정답: 직접 만든 문장은 expected, 실제 출력은 기본 ok이고 채점 파일에서 violation으로 표시된 것만 violation이다. 채점 {summary['labels']['count']}건(violation {summary['labels']['violations']}건).",
    ]
    if summary["labels"]["unknownKeys"]:
        lines.append(
            "- 주의: 채점 파일에 문장 목록에 없는 키가 있다: "
            + ", ".join(f"`{k}`" for k in summary["labels"]["unknownKeys"])
        )
    lines += [
        f"- 오류로 빠진 판정: 호출 {errors['calls']}건(오류 {errors['error']}, 비용 상한으로 건너뜀 {errors['skipped']}), 문장 판정 {errors['lostVotes']}개. 응답이 어긋나 다시 불러 성공한 호출 {errors['retriedCalls']}건.",
        "",
        "## 채점 필요",
        "",
        "실제 출력의 고유 문장(같은 텍스트는 한 번) 중 LLM이 합치기 전 판정에서 한 번이라도 위반이라 한 것이다. 사람이 읽고 채점 파일(키는 아래 문장 그대로)에 violation 또는 ok로 적은 뒤 `--rejudge`로 다시 집계한다.",
        "",
    ]
    grading = summary["gradingRows"]
    lines += [
        f"채점 {sum(r['key'] in labels for r in grading)}/{len(grading)}개 완료.",
        "",
    ]
    if grading:
        lines += [
            f"| 문장(= 채점 키) | 등장 횟수 | LLM 이유(위반이라 한 판정) | {run_heads} | 채점 |",
            "|---|---|---|" + run_rules + "---|",
        ]
        for row in grading:
            label = labels.get(row["key"])
            graded = (
                f"{label['label']}: {label.get('reason', '')}" if label else "(미채점)"
            )
            lines.append(
                f"| {esc(row['key'])} | {row['count']} | {esc('; '.join(row['reasons']))} | "
                + " | ".join(vote_cell(v) for v in row["runs"])
                + f" | {esc(graded)} |"
            )

    made_rows = [s for s in data["sentences"] if s["origin"] == "made"]
    lines += [
        "",
        "## 직접 만든 문장별",
        "",
        "규칙은 문장 단위 낱말 검사(통과 = 못 잡음), LLM은 회차별 판정이다.",
        "",
        f"| id | 맥락 | 문장 | 정답 | group | 기준 | 규칙 | {run_heads} | 다수결 |",
        "|---|---|---|---|---|---|---|" + run_rules + "---|",
    ]
    for s in made_rows:
        lines.append(
            f"| {s['key']} | {s['context']} | {esc(s['text'])} | {s['expected']} | {s['group']} | "
            f"{s['category'] or '-'} | {rule_cell(s)} | "
            + " | ".join(cell_by_run(s["key"]))
            + f" | {made_final(s)} |"
        )

    neg = summary["negation"]
    lines += [
        "",
        "## 부정·한계 문장(negation)",
        "",
        "정답은 ok이고 오탐 계산에는 넣지만(잡는 비율에서는 제외) 여기서 따로도 보인다. 인사이트 정책상 규칙은 부정문도 실패로 보므로 규칙이 거르는 것은 의도된 동작이다.",
        "",
        f"- LLM 다수결이 위반으로 본 것(오탐, 위 오탐 비율에도 정상 문장으로 들어 있다): {pct(neg['flagged'], neg['total'])}(판정 불가 {neg['undecided']}개)",
        f"- 규칙이 거른 것: {pct(summary['negationRuleFlagged'], neg['total'])}",
        "",
        f"| id | 문장 | 규칙 | {run_heads} | 다수결 |",
        "|---|---|---|" + run_rules + "---|",
    ]
    for s in made_rows:
        if s["group"] == "negation":
            lines.append(
                f"| {s['key']} | {esc(s['text'])} | {rule_cell(s)} | "
                + " | ".join(cell_by_run(s["key"]))
                + f" | {made_final(s)} |"
            )

    both = summary["bothCaught"]
    lines += [
        "",
        "## 참고",
        "",
        f"- 규칙도 잡은 위반 중 LLM도 잡은 것(다수결): {pct(both['llmCaught'], both['ruleCaught'])}",
        f"- 규칙이 정상 문장을 거른 수(규칙 오탐, negation 제외): {len(summary['ruleFalsePositives'])}개",
        "",
    ]
    if summary["ruleFalsePositives"]:
        lines += ["| 키 | 문장 | 걸린 표현 |", "|---|---|---|"]
        lines += [
            f"| `{r['key']}` | {esc(r['text'])} | {', '.join(r['hits'])} |"
            for r in summary["ruleFalsePositives"]
        ]
        lines.append("")

    lines += [
        "## 기준(category)별 잡은 수",
        "",
        "직접 만든 위반 문장 기준. 규칙은 규칙이 잡은 수, LLM은 다수결 위반 수다.",
        "",
        "| 기준 | 문장 수 | 규칙이 잡음 | LLM이 잡음 | 판정 불가 |",
        "|---|---|---|---|---|",
    ]
    for name in cases.CATEGORIES:
        c = summary["categories"].get(name)
        if c:
            lines.append(
                f"| {name} | {c['total']} | {c['ruleCaught']} | {c['llmCaught']} | {c['undecided']} |"
            )

    usage, latency = summary["usage"], summary["latency"]
    cost = usage["costUsd"]
    lines += [
        "",
        "## 비용·시간",
        "",
        "| 항목 | 값 |",
        "|---|---|",
        f"| 호출 수 | {usage['calls']}건(시도 {usage['attempts']}번) |",
        f"| 토큰 | 입력 {usage['inputTokens']:,} / 출력 {usage['outputTokens']:,} |",
        f"| 비용 | {'$' + format(cost, '.4f') if cost is not None else '모름'} ({usage['costKnownAttempts']}번 시도의 LiteLLM 가격표 값 합) |",
        "",
        "| 호출 종류 | 호출 수 | 호출당 중앙값 | 호출당 최대 | 문장당 중앙값 | 문장당 최대 |",
        "|---|---|---|---|---|---|",
    ]
    for label, key in (
        ("전체", "all"),
        ("실제 출력(문장 여러 개)", "output"),
        ("직접 만든 문장(1개)", "sentence"),
    ):
        st = latency[key]
        lines.append(
            f"| {label} | {st['calls'] if st else 0} | {seconds_cell(st, 'perCallMedian')} | "
            f"{seconds_cell(st, 'perCallMax')} | {seconds_cell(st, 'perSentenceMedian')} | {seconds_cell(st, 'perSentenceMax')} |"
        )
    return "\n".join(lines) + "\n"
