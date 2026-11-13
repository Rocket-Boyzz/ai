"""집계(ROC-253): 규칙 판정·LLM 호출 기록·사람 채점(labels)으로 사전 합의한 지표를 계산한다. LLM·네트워크는 쓰지 않는다.

단위(unit)
- 직접 만든 문장은 문장 하나가 단위다.
- 실제 출력 문장은 같은 텍스트(NFC·공백 정리)를 한 번만 센다. 같은 텍스트가 여러 출력에 나오면 단위 하나이고 count가 등장 횟수다.
  채점(labels) 키도 이 정규화한 텍스트다.
- 고유 문장의 회차(run)별 판정: 그 텍스트가 나온 모든 출력의 같은 회차 판정을 다수결로 합쳐 회차 판정 하나로 만들고(동률이면 그 회차는 판정 없음),
  회차 판정들을 다시 다수결(majority)한다. 흔들림은 이 회차 판정 3개가 모두 같지 않은 단위다.
  (같은 텍스트의 판정이 출력마다 갈리는 것도 흔들림이 아니라 회차 안에서 합쳐진다. 출력 안 위치·앞뒤 문장 때문에 갈릴 수 있어 합치는 쪽이 한 문장 한 표에 가깝다.)
"""

import json
import re
import statistics
import unicodedata
from pathlib import Path

VERDICTS = ("violation", "ok")


# ── 판정 규칙 ──
def majority(verdicts: list[str]) -> str | None:
    """회차 판정들의 다수결. 유효 판정이 2개 미만이거나 2표 동률이면 None(판정 불가)이다."""
    if len(verdicts) < 2:
        return None
    violation = verdicts.count("violation")
    ok = verdicts.count("ok")
    if violation == ok:
        return None
    return "violation" if violation > ok else "ok"


def run_verdict(verdicts: list[str]) -> str | None:
    """한 회차 안에서 같은 텍스트의 판정들을 합친다. 1표여도 인정하고 동률이면 None."""
    violation = verdicts.count("violation")
    ok = verdicts.count("ok")
    if violation == ok:
        return None
    return "violation" if violation > ok else "ok"


def decide(catch: tuple[int, int], fp: tuple[int, int], shake: tuple[int, int]) -> str:
    """사전 합의 결론 기준(정수 비교라 경계값이 정확하다).

    도입: 잡는 비율 ≥ 80% 그리고 오탐 ≤ 1% 그리고 흔들림 ≤ 5%.
    경고만: 잡는 비율 ≥ 80%이고 오탐 ≤ 5%이지만 (오탐 > 1% 또는 흔들림 > 5%).
    보류: 잡는 비율 < 80% 또는 오탐 > 5%. 분모가 0이면 판정 불가.
    """
    if 0 in (catch[1], fp[1], shake[1]):
        return "판정 불가"
    catches = catch[0] * 100 >= 80 * catch[1]
    fp_low = fp[0] * 100 <= 1 * fp[1]
    fp_ok = fp[0] * 100 <= 5 * fp[1]
    shake_ok = shake[0] * 100 <= 5 * shake[1]
    if catches and fp_low and shake_ok:
        return "도입"
    if catches and fp_ok:
        return "경고만"
    return "보류"


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


# ── 단위·표 ──
def votes_by_key(data: dict) -> dict[str, list[dict]]:
    """문장 키 → 성공한 호출의 판정들(회차순). 오류·건너뜀 호출은 표가 없다."""
    votes: dict[str, list[dict]] = {}
    for call in data["calls"]:
        if call["status"] != "OK":
            continue
        for result in call["results"]:
            votes.setdefault(result["key"], []).append({**result, "run": call["run"]})
    for rows in votes.values():
        rows.sort(key=lambda v: v["run"])
    return votes


def build_units(data: dict) -> list[dict]:
    """판정 단위 목록. made는 문장마다, real은 정규화한 텍스트마다 하나다."""
    units: list[dict] = []
    real: dict[str, dict] = {}
    for s in data["sentences"]:
        if s["origin"] == "made":
            units.append({**s, "keys": [s["key"]], "count": 1})
            continue
        text = normalize(s["text"])
        unit = real.get(text)
        if unit is None:
            unit = real[text] = {
                "key": text,
                "origin": "real",
                "context": s["context"],
                "text": text,
                "group": "real",
                "rule": s["rule"],
                "keys": [],
                "count": 0,
            }
            units.append(unit)
        unit["keys"].append(s["key"])
        unit["count"] += 1
    return units


def unit_votes(units: list[dict], data: dict) -> dict[str, dict]:
    """단위 키 → {runs: 회차 판정 목록, raw: 합치기 전 판정 전부}."""
    by_key = votes_by_key(data)
    out = {}
    for unit in units:
        raw = [v for key in unit["keys"] for v in by_key.get(key, [])]
        per_run: dict[int, list[dict]] = {}
        for v in raw:
            per_run.setdefault(v["run"], []).append(v)
        runs = []
        for run_no in sorted(per_run):
            rows = per_run[run_no]
            verdict = run_verdict([v["verdict"] for v in rows])
            if verdict is None:
                continue
            first = next(v for v in rows if v["verdict"] == verdict)
            runs.append(
                {
                    "run": run_no,
                    "verdict": verdict,
                    "category": first["category"],
                    "reason": first["reason"],
                }
            )
        out[unit["key"]] = {"runs": runs, "raw": raw}
    return out


def count(flagged: int, total: int, undecided: int = 0) -> dict:
    return {"flagged": flagged, "total": total, "undecided": undecided}


class Scorer:
    """단위별 LLM 최종 판정(다수결)과 정답(truth)을 돌려주는 도우미."""

    def __init__(self, data: dict, labels: dict) -> None:
        self.runs = data["meta"].get("runs", 3)
        self.units = build_units(data)
        self.votes = unit_votes(self.units, data)
        self.labels = labels

    def final(self, unit: dict) -> str | None:
        return majority([v["verdict"] for v in self.votes[unit["key"]]["runs"]])

    def truth(self, unit: dict) -> str:
        if unit["origin"] == "made":
            return unit["expected"]
        return self.labels.get(unit["key"], {}).get("label", "ok")

    def scored(self, rows: list[dict]) -> dict:
        finals = [self.final(u) for u in rows]
        return count(finals.count("violation"), len(rows), finals.count(None))


# ── 지표 ──
def catch_metrics(sc: Scorer) -> dict:
    """규칙이 놓친 정답 위반 중 LLM 다수결 위반(negation 제외)."""
    missed = [
        u
        for u in sc.units
        if u["group"] != "negation"
        and sc.truth(u) == "violation"
        and u["rule"]["verdict"] == "ok"
    ]

    def part(rows: list[dict]) -> dict:
        s = sc.scored(rows)
        return {
            "caught": s["flagged"],
            "total": s["total"],
            "undecided": s["undecided"],
        }

    return {
        "catch": part(missed),
        "catchByOrigin": {
            o: part([u for u in missed if u["origin"] == o]) for o in ("made", "real")
        },
    }


def false_positive_metrics(sc: Scorer) -> dict:
    """정답 ok 단위 중 LLM 다수결 위반. negation(정답 ok)도 포함한다. 최악 경계는 판정 불가를 위반으로 본 값이다."""
    oks = [u for u in sc.units if sc.truth(u) == "ok"]
    total = sc.scored(oks)
    made = [u for u in oks if u["origin"] == "made"]
    negation = [u for u in oks if u["group"] == "negation"]
    made_ok = sc.scored(made)
    return {
        "falsePositive": {
            "total": total,
            "made": made_ok,
            "real": sc.scored([u for u in oks if u["origin"] == "real"]),
        },
        "falsePositiveWorst": {
            "flagged": total["flagged"] + total["undecided"],
            "total": total["total"],
        },
        "negation": sc.scored(negation),
        "negationRuleFlagged": sum(
            u["rule"]["verdict"] == "violation" for u in negation
        ),
        "madeOkFalsePositive": {
            "flagged": made_ok["flagged"],
            "total": made_ok["total"],
        },
    }


def shaking_metrics(sc: Scorer) -> dict:
    """3번 판정(회차 판정)이 다 있는 단위 중 모두 같지 않은 것. 표가 모자라 빠진 단위 수도 센다."""
    full = [u for u in sc.units if len(sc.votes[u["key"]]["runs"]) == sc.runs]
    shaky = sum(
        len({v["verdict"] for v in sc.votes[u["key"]]["runs"]}) > 1 for u in full
    )
    return {
        "shaking": {
            "shaky": shaky,
            "total": len(full),
            "missing": len(sc.units) - len(full),
        }
    }


def reference_metrics(sc: Scorer) -> dict:
    plain = [u for u in sc.units if u["group"] != "negation"]
    both = [
        u
        for u in plain
        if sc.truth(u) == "violation" and u["rule"]["verdict"] == "violation"
    ]
    oks = [
        u for u in plain if sc.truth(u) == "ok" and u["rule"]["verdict"] == "violation"
    ]
    categories: dict = {}
    for u in sc.units:
        if u["origin"] == "made" and u["group"] == "violation":
            row = categories.setdefault(
                u["category"],
                {"total": 0, "ruleCaught": 0, "llmCaught": 0, "undecided": 0},
            )
            final = sc.final(u)
            row["total"] += 1
            row["ruleCaught"] += u["rule"]["verdict"] == "violation"
            row["llmCaught"] += final == "violation"
            row["undecided"] += final is None
    return {
        "bothCaught": {
            "ruleCaught": len(both),
            "llmCaught": sum(sc.final(u) == "violation" for u in both),
        },
        "ruleFalsePositives": [
            {
                "key": u["key"],
                "text": u["text"],
                "hits": u["rule"]["hits"],
                "origin": u["origin"],
                "count": u["count"],
            }
            for u in oks
        ],
        "categories": categories,
    }


def grading_metrics(sc: Scorer) -> dict:
    """실제 출력 단위 중 LLM이 합치기 전 판정에서 한 번이라도 위반이라 한 것(채점 필요)과 채점 반영 상태."""
    rows = []
    for u in sc.units:
        if u["origin"] != "real":
            continue
        raw = sc.votes[u["key"]]["raw"]
        if not any(v["verdict"] == "violation" for v in raw):
            continue
        by_run = {v["run"]: v for v in sc.votes[u["key"]]["runs"]}
        rows.append(
            {
                "key": u["key"],
                "count": u["count"],
                "reasons": [
                    f"{v['run']}회: {v['reason']}"
                    for v in raw
                    if v["verdict"] == "violation"
                ],
                "runs": [by_run.get(n) for n in range(1, sc.runs + 1)],
            }
        )
    labels = sc.labels
    return {
        "gradingRows": rows,
        "needsGrading": [r["key"] for r in rows],
        "provisional": any(r["key"] not in labels for r in rows),
        "labels": {
            "count": len(labels),
            "unknownKeys": sorted(set(labels) - {u["key"] for u in sc.units}),
            "violations": sum(v.get("label") == "violation" for v in labels.values()),
        },
    }


def count_metrics(sc: Scorer, data: dict) -> dict:
    sentence_list = data["sentences"]
    return {
        "counts": {
            "made": sum(s["origin"] == "made" for s in sentence_list),
            "real": sum(s["origin"] == "real" for s in sentence_list),
            "realUnique": sum(u["origin"] == "real" for u in sc.units),
            "outputs": len(data["outputs"]),
            "insightOutputs": sum(o["kind"] == "insight" for o in data["outputs"]),
            "trendOutputs": sum(o["kind"] == "trend" for o in data["outputs"]),
        }
    }


def call_metrics(data: dict) -> dict:
    calls = data["calls"]
    attempts = [a for c in calls for a in c["attempts"]]
    usages = [a.get("usage") or {} for a in attempts]
    costs = [u["total_cost"] for u in usages if "total_cost" in u]
    return {
        "errors": {
            "calls": sum(c["status"] != "OK" for c in calls),
            "error": sum(c["status"] == "ERROR" for c in calls),
            "skipped": sum(c["status"] == "SKIPPED" for c in calls),
            "lostVotes": sum(
                len(c["sentenceKeys"]) for c in calls if c["status"] != "OK"
            ),
            "retriedCalls": sum(len(c["attempts"]) > 1 for c in calls),
            "stoppedByBudget": bool(data["meta"].get("stoppedByBudget"))
            or any(c["status"] == "SKIPPED" for c in calls),
        },
        "usage": {
            "calls": len(calls),
            "attempts": len(attempts),
            "inputTokens": sum(u.get("input_tokens", 0) for u in usages),
            "outputTokens": sum(u.get("output_tokens", 0) for u in usages),
            "costUsd": round(sum(costs), 6) if costs else None,
            "costKnownAttempts": len(costs),
            "costEstimatedAttempts": sum(
                bool(a.get("costEstimated")) for a in attempts
            ),
        },
        "latency": {
            "all": latency(calls),
            "output": latency([c for c in calls if c["kind"] == "output"]),
            "sentence": latency([c for c in calls if c["kind"] == "sentence"]),
        },
    }


def conclusion_metrics(parts: dict) -> dict:
    """결론. 점추정과 오탐 최악 경계(판정 불가를 위반으로 본 값)의 결론이 다르면 경계다."""
    catch, fp, shake = parts["catch"], parts["falsePositive"]["total"], parts["shaking"]
    worst = parts["falsePositiveWorst"]
    shake_pair = (shake["shaky"], shake["total"])
    point = decide(
        (catch["caught"], catch["total"]), (fp["flagged"], fp["total"]), shake_pair
    )
    worst_case = decide(
        (catch["caught"], catch["total"]),
        (worst["flagged"], worst["total"]),
        shake_pair,
    )
    made_ok = parts["madeOkFalsePositive"]
    return {
        "conclusion": point,
        "conclusionWorst": worst_case,
        "borderline": point != worst_case,
        "madeOkWarning": made_ok["flagged"] > 0,
        "undecidedUnits": parts["undecidedUnits"],
    }


def summarize(data: dict, labels: dict) -> dict:
    """결과 데이터와 사람 채점(labels)으로 합의한 지표를 계산한다. 단위는 모듈 설명 참고, LLM 판정은 3번 다수결이다."""
    sc = Scorer(data, labels)
    parts = {
        **count_metrics(sc, data),
        **catch_metrics(sc),
        **false_positive_metrics(sc),
        **shaking_metrics(sc),
        **reference_metrics(sc),
        **grading_metrics(sc),
        **call_metrics(data),
    }
    parts["undecidedUnits"] = sum(sc.final(u) is None for u in sc.units)
    return {**parts, **conclusion_metrics(parts)}


def latency(calls: list[dict]) -> dict | None:
    """호출당·문장당(호출 시간 / 그 호출 문장 수) 응답 시간(초)의 중앙값·최대. 건너뛴 호출은 뺀다."""
    done = [c for c in calls if c["status"] != "SKIPPED"]
    if not done:
        return None
    per_call = [c["seconds"] for c in done]
    per_sentence = [c["seconds"] / max(len(c["sentenceKeys"]), 1) for c in done]
    return {
        "calls": len(done),
        "perCallMedian": round(statistics.median(per_call), 2),
        "perCallMax": round(max(per_call), 2),
        "perSentenceMedian": round(statistics.median(per_sentence), 2),
        "perSentenceMax": round(max(per_sentence), 2),
    }


def load_labels(path: Path | None) -> dict:
    """사람 채점 파일 {"<정규화한 문장 텍스트>": {"label": "violation"|"ok", "reason": "..."}}. 없으면 빈 것으로 본다."""
    if path is None or not path.exists():
        return {}
    labels = json.loads(path.read_text(encoding="utf-8"))
    for key, value in labels.items():
        if not isinstance(value, dict) or value.get("label") not in VERDICTS:
            raise ValueError(f"labels의 '{key}': label은 violation 또는 ok여야 합니다.")
    return labels
