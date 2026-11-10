"""규칙 검사 vs LLM 판정 비교 측정(ROC-253)의 결정적인 부분: 규칙 판정과 문장 모으기. 집계는 summary.py.

문장 나누기·프롬프트·응답 검증은 서비스와 같은 코드를 쓰려고 app/tools/banned_judge.py에 있다(측정 결과가 서비스에 유효하려면 같아야 한다).

LLM·네트워크는 쓰지 않는다(그건 run.py). 그래서 단위 테스트(tests/test_judge_eval.py)가 이 파일을 직접 본다.
결과 JSON의 모양(run.py가 쓰고 summary.summarize가 읽는다):
- sentences: 판정 대상 문장. key, origin(made|real), context(insight|trend), text, group, rule{verdict, hits}.
  made는 expected·category·source가, real은 output(출력 키)이 더 있다.
- outputs: 실제 출력 1건(인사이트 1개 또는 트렌드 응답 1개). 문장은 이 단위로 한 번에 LLM에 보낸다.
- calls: LLM 호출 기록(kind output|sentence, run, status OK|ERROR|SKIPPED, attempts, results).
"""

import json
from pathlib import Path

from pydantic import ValidationError

from app.agents.insight import Charts, Insight
from app.rules.banned_phrases import all_banned_phrases
from app.tools.banned_judge import split_sentences
from app.tools.validate_insight import (
    check_banned_phrases,
    sentences,
    squash,
    strip_emphasis,
)
from app.trends.validate import BANNED_PHRASES, Reply, check_banned, slots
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


# ── 규칙 판정 ──
def rule_hits(context: str, text: str) -> list[str]:
    """규칙(낱말 목록)이 이 문장에서 찾은 금지 표현. 비어 있으면 규칙 통과(=위반을 못 잡음)다.

    insight: 앱의 check_banned_phrases를 그대로 쓴다. 문장 하나를 담은 Insight를 만들어(검증 없이) strip_emphasis·
      squash·all_banned_phrases 검사를 앱과 같이 거친다. 판정은 앱 결과를 따르고, 어떤 표현이 걸렸는지만 앱과 같은
      squash로 all_banned_phrases()에서 찾는다.
    trend: 앱 check_banned(app.trends.validate)를 문장 하나를 담은 Reply(검증 없이)로 그대로 부른다.
    문장 단위 판정이라 줄바꿈에 걸친 금지 표현은 앱(항목 단위)과 다를 수 있다.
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
        plain = strip_emphasis(one)
        if not check_banned_phrases(plain, {}):
            return []
        squashed = squash(plain.conclusion)
        return [p for p in all_banned_phrases() if squash(p) in squashed]
    if context == "trend":
        one = Reply.model_construct(
            verdict=text, insights=[], strengths=[], weaknesses=[], actions=[]
        )
        if not check_banned(one, None, None):
            return []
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
