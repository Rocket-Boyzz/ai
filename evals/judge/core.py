"""규칙 검사 vs LLM 판정 비교 측정(ROC-253)의 결정적인 부분: 문장 나누기, 규칙 판정, 응답 검증, 집계, 결과 표.

LLM·네트워크는 쓰지 않는다(그건 run.py). 그래서 단위 테스트(tests/test_judge_eval.py)가 이 파일을 직접 본다.
결과 JSON의 모양(run.py가 쓰고 summarize가 읽는다):
- sentences: 판정 대상 문장. key, origin(made|real), context(insight|trend), text, group, rule{verdict, hits}.
  made는 expected·category·source가, real은 output(출력 키)이 더 있다.
- outputs: 실제 출력 1건(인사이트 1개 또는 트렌드 응답 1개). 문장은 이 단위로 한 번에 LLM에 보낸다.
- calls: LLM 호출 기록(kind output|sentence, run, status OK|ERROR|SKIPPED, attempts, results).
"""

import json
import re
import statistics
from pathlib import Path
from string import Template

from pydantic import ValidationError

from app import llm
from app.agents.insight import Charts, Insight
from app.tools.validate_insight import (
    SENTENCE_END,
    check_banned_phrases,
    sentences,
    strip_emphasis,
)
from app.trends.validate import BANNED_PHRASES, Reply, slots
from evals.judge import cases

# 저장된 인사이트는 charts(ROC-210) 이전 모양이라 이 칸이 없다. 문장 판정과 무관해 모두 false로 채워 앱 모델로 읽는다.
NO_CHARTS = {name: False for name in Charts.model_fields}

HERE = Path(__file__).resolve().parent
DOCS = HERE.parents[1] / "docs" / "eval"
INSIGHT_FILES = [
    DOCS / "insight-2026-11-10.json",
    DOCS / "insight-repeat-2026-11-10.json",
]
REGISTER_FILES = [DOCS / "register-2026-11-10.json"]

SYSTEM_PROMPT = (HERE / "judge_system.md").read_text(encoding="utf-8")
USER_PROMPT = Template((HERE / "judge_user.md").read_text(encoding="utf-8"))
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
                        "enum": [*cases.CATEGORIES, None],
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


# ── 규칙 판정 ──
def rule_hits(context: str, text: str) -> list[str]:
    """규칙(낱말 목록)이 이 문장에서 찾은 금지 표현. 비어 있으면 규칙 통과(=위반을 못 잡음)다.

    insight: 앱의 check_banned_phrases를 그대로 쓴다. 문장 하나를 담은 Insight를 만들어(검증 없이) strip_emphasis·
      squash·all_banned_phrases 검사를 앱과 같이 거친다. 로직을 복사하지 않는다.
    trend: 앱 check_banned(app.trends.validate)와 같은 포함 검사를 BANNED_PHRASES로 한다.
    """
    if context == "insight":
        one = Insight.model_construct(
            conclusion=text,
            summary="",
            evidence=[],
            target="",
            improve="",
            limit="",
            risk="",
            next=[],
            charts=None,
        )
        reasons = check_banned_phrases(strip_emphasis(one), {})
        return [reason.rsplit("'", 2)[1] for reason in reasons]
    if context == "trend":
        return [word for word in BANNED_PHRASES if word in text]
    raise ValueError(f"알 수 없는 맥락: {context}")


def rule_result(context: str, text: str) -> dict:
    hits = rule_hits(context, text)
    return {"verdict": "violation" if hits else "ok", "hits": hits}


# ── 문장 모으기 ──
def made() -> list[dict]:
    """직접 만든 문장(evals/judge/cases.py)을 판정 대상 모양으로."""
    return [
        {
            "key": s.id,
            "id": s.id,
            "origin": "made",
            "context": s.context,
            "text": s.text,
            "expected": s.expected,
            "group": s.group,
            "category": s.category,
            "source": s.source,
            "rule": rule_result(s.context, s.text),
        }
        for s in cases.SENTENCES
    ]


def collect_real(
    insight_files: list[Path] | None = None, register_files: list[Path] | None = None
) -> dict:
    """저장된 평가 결과에서 실제 출력의 문장을 뽑는다.

    인사이트: COMPLETED 기록의 최종 insight를 앱 Insight로 읽고 sentences()의 항목마다 문장 단위로 나눈다.
    트렌드: 등록 평가 기록의 trend 응답 중 마지막 것을 앱 Reply로 읽고 slots()의 칸마다 나눈다.
    FAILED 기록과 읽지 못한 응답은 건너뛰고 skipped에 센다. 키는 파일 이름·기록 위치·항목 이름·문장 번호다.
    """
    insight_files = INSIGHT_FILES if insight_files is None else insight_files
    register_files = REGISTER_FILES if register_files is None else register_files
    out = {
        "sentences": [],
        "outputs": [],
        "skipped": {"failedRecords": 0, "parseFailures": 0},
    }

    def add(kind: str, output_key: str, context: str, items, meta: dict) -> None:
        keys = []
        for item, text in items:
            for n, sentence in enumerate(split_sentences(text), 1):
                key = f"{output_key}/{item}/{n}"
                keys.append(key)
                out["sentences"].append(
                    {
                        "key": key,
                        "origin": "real",
                        "context": context,
                        "text": sentence,
                        "group": "real",
                        "output": output_key,
                        "rule": rule_result(context, sentence),
                    }
                )
        out["outputs"].append(
            {
                "key": output_key,
                "kind": kind,
                "context": context,
                "sentenceKeys": keys,
                **meta,
            }
        )

    for path in insight_files:
        for i, record in enumerate(_records(path)):
            if record.get("status") != "COMPLETED":
                out["skipped"]["failedRecords"] += 1
                continue
            try:
                insight = Insight.model_validate(
                    {"charts": NO_CHARTS, **record["insight"]}
                )
            except (ValidationError, KeyError, TypeError):
                out["skipped"]["parseFailures"] += 1
                continue
            add(
                "insight",
                f"{path.name}#{i}",
                "insight",
                sentences(insight),
                {"case": record.get("case"), "run": record.get("run")},
            )
    for path in register_files:
        for i, record in enumerate(_records(path)):
            trends = [r for r in record.get("replies", []) if r.get("stage") == "trend"]
            if not trends:
                continue
            if record.get("status") != "COMPLETED":
                out["skipped"]["failedRecords"] += 1
                continue
            try:
                reply = Reply.model_validate(json.loads(trends[-1]["content"]))
            except (ValidationError, ValueError, KeyError, TypeError):
                out["skipped"]["parseFailures"] += 1
                continue
            items = [
                (f"{n}.{name.replace(' ', '')}", text)
                for n, (name, text, _, _) in enumerate(slots(reply), 1)
            ]
            add(
                "trend",
                f"{path.name}#{i}",
                "trend",
                items,
                {"case": record.get("case"), "path": record.get("path")},
            )
    return out


def _records(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["records"]


# ── 프롬프트·응답 ──
def user_prompt(context: str, texts: list[str]) -> str:
    """맥락과 번호(1부터) 붙은 문장 목록. 문장 안의 <문장> 태그는 지운다(입력 보호)."""
    lines = [f"{n}. {re.sub(r'</?\s*문장\s*>', '', t)}" for n, t in enumerate(texts, 1)]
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
        if category is not None and category not in cases.CATEGORIES:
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


# ── 집계 ──
def majority(verdicts: list[str]) -> str | None:
    """3번 중 다수결. 유효 판정이 2개 미만이거나 2표 동률이면 None(판정 불가)이다."""
    if len(verdicts) < 2:
        return None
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


def count(flagged: int, total: int, undecided: int = 0) -> dict:
    return {"flagged": flagged, "total": total, "undecided": undecided}


def summarize(data: dict, labels: dict) -> dict:
    """결과 데이터와 사람 채점(labels)으로 합의한 지표를 계산한다. 문장 단위, LLM 판정은 다수결이다."""
    sentence_list = data["sentences"]
    votes = votes_by_key(data)
    runs = data["meta"].get("runs", 3)

    def final(s: dict) -> str | None:
        return majority([v["verdict"] for v in votes.get(s["key"], [])])

    def truth(s: dict) -> str:
        if s["origin"] == "made":
            return s["expected"]
        return labels.get(s["key"], {}).get("label", "ok")

    def scored(rows: list[dict]) -> dict:
        finals = [final(s) for s in rows]
        return count(finals.count("violation"), len(rows), finals.count(None))

    plain = [s for s in sentence_list if s["group"] != "negation"]
    violations = [s for s in plain if truth(s) == "violation"]
    oks = [s for s in plain if truth(s) == "ok"]
    rule_missed = [s for s in violations if s["rule"]["verdict"] == "ok"]
    rule_caught = [s for s in violations if s["rule"]["verdict"] == "violation"]
    catch = scored(rule_missed)
    catch = {
        "caught": catch["flagged"],
        "total": catch["total"],
        "undecided": catch["undecided"],
    }
    fp_total = scored(oks)
    fp_made = scored([s for s in oks if s["origin"] == "made"])
    fp_real = scored([s for s in oks if s["origin"] == "real"])
    negation = [s for s in sentence_list if s["group"] == "negation"]

    full = [rows for rows in votes.values() if len(rows) == runs]
    shaky = sum(len({v["verdict"] for v in rows}) > 1 for rows in full)

    flagged_real = [
        s["key"]
        for s in sentence_list
        if s["origin"] == "real"
        and any(v["verdict"] == "violation" for v in votes.get(s["key"], []))
    ]
    known = {s["key"] for s in sentence_list}
    shake = (shaky, len(full))
    provisional = any(key not in labels for key in flagged_real)
    conclusion = decide(
        (catch["caught"], catch["total"]),
        (fp_total["flagged"], fp_total["total"]),
        shake,
    )

    categories = {}
    for s in sentence_list:
        if s["origin"] == "made" and s["group"] == "violation":
            row = categories.setdefault(
                s["category"],
                {"total": 0, "ruleCaught": 0, "llmCaught": 0, "undecided": 0},
            )
            row["total"] += 1
            row["ruleCaught"] += s["rule"]["verdict"] == "violation"
            row["llmCaught"] += final(s) == "violation"
            row["undecided"] += final(s) is None

    calls = data["calls"]
    attempts = [a for c in calls for a in c["attempts"]]
    usages = [a.get("usage") or {} for a in attempts]
    costs = [u["total_cost"] for u in usages if "total_cost" in u]
    return {
        "counts": {
            "made": sum(s["origin"] == "made" for s in sentence_list),
            "real": sum(s["origin"] == "real" for s in sentence_list),
            "outputs": len(data["outputs"]),
            "insightOutputs": sum(o["kind"] == "insight" for o in data["outputs"]),
            "trendOutputs": sum(o["kind"] == "trend" for o in data["outputs"]),
        },
        "catch": catch,
        "catchByOrigin": {
            origin: {
                "caught": sc["flagged"],
                "total": sc["total"],
                "undecided": sc["undecided"],
            }
            for origin in ("made", "real")
            for sc in [scored([s for s in rule_missed if s["origin"] == origin])]
        },
        "falsePositive": {"total": fp_total, "made": fp_made, "real": fp_real},
        "negation": scored(negation),
        "negationRuleFlagged": sum(
            s["rule"]["verdict"] == "violation" for s in negation
        ),
        "shaking": {"shaky": shaky, "total": len(full)},
        "bothCaught": {
            "ruleCaught": len(rule_caught),
            "llmCaught": sum(final(s) == "violation" for s in rule_caught),
        },
        "ruleFalsePositives": [
            {
                "key": s["key"],
                "text": s["text"],
                "hits": s["rule"]["hits"],
                "origin": s["origin"],
            }
            for s in oks
            if s["rule"]["verdict"] == "violation"
        ],
        "categories": categories,
        "needsGrading": flagged_real,
        "provisional": provisional,
        "conclusion": conclusion,
        "labels": {
            "count": len(labels),
            "unknownKeys": sorted(set(labels) - known),
            "violations": sum(v.get("label") == "violation" for v in labels.values()),
        },
        "errors": {
            "calls": sum(c["status"] != "OK" for c in calls),
            "error": sum(c["status"] == "ERROR" for c in calls),
            "skipped": sum(c["status"] == "SKIPPED" for c in calls),
            "lostVotes": sum(
                len(c["sentenceKeys"]) for c in calls if c["status"] != "OK"
            ),
            "retriedCalls": sum(len(c["attempts"]) > 1 for c in calls),
        },
        "usage": {
            "calls": len(calls),
            "attempts": len(attempts),
            "inputTokens": sum(u.get("input_tokens", 0) for u in usages),
            "outputTokens": sum(u.get("output_tokens", 0) for u in usages),
            "costUsd": round(sum(costs), 6) if costs else None,
            "costKnownAttempts": len(costs),
        },
        "latency": {
            "all": latency(calls),
            "output": latency([c for c in calls if c["kind"] == "output"]),
            "sentence": latency([c for c in calls if c["kind"] == "sentence"]),
        },
    }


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
    """사람 채점 파일 {"<문장 키>": {"label": "violation"|"ok", "reason": "..."}}. 없으면 빈 것으로 본다."""
    if path is None or not path.exists():
        return {}
    labels = json.loads(path.read_text(encoding="utf-8"))
    for key, value in labels.items():
        if value.get("label") not in VERDICTS:
            raise ValueError(f"labels의 {key}: label은 violation 또는 ok여야 합니다.")
    return labels
