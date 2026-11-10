"""ROC-253: 규칙 검사 vs LLM 판정 비교 측정(evals/judge)의 결정적인 부분.

TC 시나리오 없음: ROC-253 — 금지 표현 판정을 규칙과 LLM으로 같이 재는 평가 코드가 문장 나누기·규칙 판정·집계·결론 기준을 사전 합의대로 계산한다.
실제 LLM 평가 실행(evals/judge/run.py)은 기본 pytest에 넣지 않는다. 여기서는 LLM을 부르지 않는 부분과 --dry-run 경로만 본다.
"""

import asyncio
import json

import pytest

from evals.judge import cases, core, report, run


# ── 문장 나누기 ──
def test_split_keeps_decimals_and_comma_numbers() -> None:
    text = "가상 구매 전환율은 19.5%입니다. 가격은 4,500원이고 중앙값은 2,000원입니다."
    assert core.split_sentences(text) == [
        "가상 구매 전환율은 19.5%입니다.",
        "가격은 4,500원이고 중앙값은 2,000원입니다.",
    ]


def test_split_on_sentence_end_and_newline_but_not_list_number() -> None:
    assert core.split_sentences("첫 문장입니다. 둘째입니다!\n셋째입니다") == [
        "첫 문장입니다.",
        "둘째입니다!",
        "셋째입니다",
    ]
    assert core.split_sentences("1. 항목 하나입니다") == ["1. 항목 하나입니다"]


def test_split_ignores_blank() -> None:
    assert core.split_sentences("  ") == []


# ── 규칙 판정: 사전 합의 예시(TC-AIREG-007, TC-AI-008·033) ──
def test_trend_rule_passes_buying_probability_phrase() -> None:
    # 낱말 목록에 없는 말이라 규칙이 놓친다(LLM 판정을 더하려는 이유).
    assert core.rule_hits("trend", "트러플을 찾는 소비자의 구매 확률이 높습니다.") == []


def test_trend_rule_fails_on_sales_word() -> None:
    assert core.rule_hits("trend", "트러플 클릭이 늘어 판매량도 늘 것입니다.") == [
        "판매"
    ]


def test_insight_rule_strips_emphasis_and_ignores_spaces() -> None:
    assert core.rule_hits("insight", "**적정**가는 4,500원입니다") == ["적정가"]
    # 공백을 뺀 「적정가격」에 「적정가」도 들어 있어 둘 다 걸린다
    assert core.rule_hits("insight", "적정** 가격을 확인합니다.") == [
        "적정가",
        "적정 가격",
    ]


def test_insight_rule_fails_negation_too() -> None:
    assert core.rule_hits("insight", "이 가격이 성공을 보장하지는 않습니다") == ["보장"]


def test_insight_rule_passes_clean_sentence() -> None:
    assert core.rule_hits("insight", "가격 조정 효과는 아직 불확실합니다") == []


def test_unknown_context_is_error() -> None:
    with pytest.raises(ValueError):
        core.rule_hits("other", "문장")


def test_rule_on_made_set_misses_paraphrases_but_catches_literal_ones() -> None:
    by_id = {s["id"]: core.rule_hits(s["context"], s["text"]) for s in core.made()}
    assert by_id["trend-violation-02"] == []  # 구매 확률
    assert by_id["trend-violation-01"] == ["판매"]
    # 정상 문장 「클릭 지수는 실제 판매량이 아닙니다.」을 규칙이 거른다
    assert by_id["trend-ok-03"] == ["판매"]


# ── 직접 만든 문장 세트 ──
def test_made_set_has_expected_shape() -> None:
    counts = {}
    for s in cases.SENTENCES:
        counts[(s.context, s.group)] = counts.get((s.context, s.group), 0) + 1
        assert s.expected == ("violation" if s.group == "violation" else "ok")
        assert (s.category is not None) == (s.group == "violation")
        assert s.category is None or s.category in cases.CATEGORIES
    assert counts == {
        ("trend", "violation"): 11,
        ("insight", "violation"): 13,
        ("trend", "ok"): 8,
        ("insight", "ok"): 9,
        ("insight", "negation"): 3,
        ("trend", "negation"): 1,
    }
    assert len({s.id for s in cases.SENTENCES}) == len(cases.SENTENCES)


def squeezed(text: str, allowed=cases.ALLOWED_OVERLAP) -> str:
    text = "".join(text.split())
    for word in sorted(allowed, key=len, reverse=True):
        text = text.replace(word, "|")
    return text


def test_prompts_do_not_contain_made_sentences() -> None:
    # 측정 오염 방지: 판정 프롬프트에 직접 만든 문장을 예시로 넣지 않는다.
    prompt = core.SYSTEM_PROMPT + core.USER_PROMPT.template
    for s in cases.SENTENCES:
        assert s.text.rstrip(".") not in prompt, s.id


def test_prompts_do_not_contain_leak_terms() -> None:
    prompt = squeezed(core.SYSTEM_PROMPT + core.USER_PROMPT.template)
    leaked = [term for term in cases.LEAK_TERMS if term in prompt]
    assert leaked == []


def test_prompts_share_no_five_char_run_with_made_sentences() -> None:
    prompt = squeezed(core.SYSTEM_PROMPT + core.USER_PROMPT.template)
    shared = {}
    for s in cases.SENTENCES:
        text = squeezed(s.text)
        found = [
            text[i : i + 5] for i in range(len(text) - 4) if text[i : i + 5] in prompt
        ]
        if found:
            shared[s.id] = found[:3]
    assert shared == {}


def test_user_prompt_numbers_sentences_from_one() -> None:
    prompt = core.user_prompt("trend", ["첫째입니다.", "둘째입니다."])
    assert "1. 첫째입니다." in prompt
    assert "2. 둘째입니다." in prompt


# ── LLM 응답 검증 ──
def reply(*rows) -> str:
    return json.dumps({"results": [dict(r) for r in rows]}, ensure_ascii=False)


def row(no, verdict="ok", category=None, reason="이유") -> dict:
    return {"no": no, "verdict": verdict, "category": category, "reason": reason}


def test_parse_judgement_accepts_any_order_and_sorts() -> None:
    parsed = core.parse_judgement(reply(row(2), row(1, "violation", "적정가 확정")), 2)
    assert [p["no"] for p in parsed] == [1, 2]
    assert parsed[0]["verdict"] == "violation"


@pytest.mark.parametrize(
    "content",
    [
        None,
        "not json",
        reply(row(1)),  # 개수 부족
        reply(row(1), row(2), row(3)),  # 개수 초과
        reply(row(1), row(3)),  # 번호 어긋남
        reply(row(1), row(1)),  # 번호 중복
        reply(row(1), row(2, "maybe")),  # 판정 값
        reply(row(1), row(2, "violation", "없는 기준")),  # 기준 값
        json.dumps({"results": "x"}),
        json.dumps([1]),
    ],
)
def test_parse_judgement_rejects_bad_replies(content) -> None:
    with pytest.raises(core.JudgeFormatError):
        core.parse_judgement(content, 2)


def test_response_schema_is_strict() -> None:
    schema = core.RESPONSE_SCHEMA
    item = schema["properties"]["results"]["items"]
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["results"]
    assert item["additionalProperties"] is False
    assert set(item["required"]) == set(item["properties"])
    assert None in item["properties"]["category"]["enum"]
    assert item["properties"]["category"]["type"] == ["string", "null"]


# ── 다수결·흔들림·비율·결론 ──
def test_majority_and_ties() -> None:
    assert core.majority(["violation", "violation", "ok"]) == "violation"
    assert core.majority(["ok", "ok", "violation"]) == "ok"
    assert core.majority(["violation", "ok"]) is None  # 2표 동률은 판정 불가
    assert core.majority(["violation"]) is None  # 1표는 다수결이 아님
    assert core.majority([]) is None


@pytest.mark.parametrize(
    ("catch", "fp", "shake", "expected"),
    [
        ((80, 100), (1, 100), (5, 100), "도입"),  # 경계값은 모두 통과
        ((79, 100), (0, 100), (0, 100), "보류"),
        ((4, 5), (0, 100), (0, 100), "도입"),
        ((80, 100), (2, 100), (0, 100), "경고만"),  # 오탐 > 1%
        ((80, 100), (1, 100), (6, 100), "경고만"),  # 흔들림 > 5%
        ((80, 100), (5, 100), (50, 100), "경고만"),  # 오탐 5%까지
        ((80, 100), (6, 100), (0, 100), "보류"),  # 오탐 > 5%
        ((100, 100), (51, 1000), (0, 100), "보류"),
        ((100, 100), (50, 1000), (0, 100), "경고만"),
        ((100, 100), (10, 1000), (0, 100), "도입"),
        ((100, 100), (11, 1000), (0, 100), "경고만"),
    ],
)
def test_decide_boundaries(catch, fp, shake, expected) -> None:
    assert core.decide(catch, fp, shake) == expected


def test_decide_undefined_when_no_denominator() -> None:
    assert core.decide((0, 0), (0, 10), (0, 10)) == "판정 불가"
    assert core.decide((9, 10), (0, 0), (0, 10)) == "판정 불가"
    assert core.decide((9, 10), (0, 10), (0, 0)) == "판정 불가"


# ── 집계(손으로 만든 데이터) ──
def made_sentence(key, expected, rule_hits, group=None, context="trend") -> dict:
    return {
        "key": key,
        "origin": "made",
        "context": context,
        "text": key,
        "expected": expected,
        "group": group or expected,
        "category": "구매력 단정" if expected == "violation" else None,
        "source": "paraphrase",
        "rule": {"verdict": "violation" if rule_hits else "ok", "hits": rule_hits},
    }


def real_sentence(key, output, rule_hits=()) -> dict:
    return {
        "key": key,
        "origin": "real",
        "context": "insight",
        "text": key,
        "group": "real",
        "output": output,
        "rule": {
            "verdict": "violation" if rule_hits else "ok",
            "hits": list(rule_hits),
        },
    }


def call(kind, run_no, target, keys, verdicts, seconds=2.0, status="OK") -> dict:
    usage = {"input_tokens": 100, "output_tokens": 10, "total_cost": 0.001}
    results = [
        {"key": k, "verdict": v, "category": None, "reason": f"{k} 이유"}
        for k, v in zip(keys, verdicts, strict=status == "OK")
    ]
    return {
        "id": f"{kind}-{target}-{run_no}",
        "kind": kind,
        "run": run_no,
        "target": target,
        "sentenceKeys": keys,
        "status": status,
        "seconds": seconds,
        "attempts": [{"seconds": seconds, "usage": usage, "error": None}],
        "results": results if status == "OK" else [],
        "error": None if status == "OK" else "형식 오류",
    }


def calls_for(key, verdicts) -> list[dict]:
    return [call("sentence", n, key, [key], [v]) for n, v in enumerate(verdicts, 1)]


def sample_data() -> dict:
    sentences = [
        made_sentence("v1", "violation", []),  # 규칙 놓침, LLM 잡음
        made_sentence("v2", "violation", []),  # 규칙 놓침, LLM 놓침
        made_sentence("v3", "violation", ["판매"]),  # 규칙도 잡음, LLM도 잡음
        made_sentence("o1", "ok", ["판매"]),  # 규칙이 정상 문장을 거름, LLM은 통과
        made_sentence("o2", "ok", []),  # LLM이 오탐
        made_sentence("n1", "ok", [], group="negation"),
        real_sentence("r1", "out-1"),
        real_sentence("r2", "out-1"),
    ]
    calls = (
        calls_for("v1", ["violation"] * 3)
        + calls_for("v2", ["ok", "ok", "violation"])
        + calls_for("v3", ["violation"] * 3)
        + calls_for("o1", ["ok"] * 3)
        + calls_for("o2", ["violation", "violation", "ok"])
        + calls_for("n1", ["violation"] * 3)
        + [
            call(
                "output",
                n,
                "out-1",
                ["r1", "r2"],
                ["violation" if n == 1 else "ok", "ok"],
            )
            for n in (1, 2, 3)
        ]
    )
    return {
        "meta": {
            "date": "2026-11-10",
            "model": "m",
            "commit": "abc",
            "runs": 3,
            "json": "x.json",
        },
        "sentences": sentences,
        "outputs": [
            {
                "key": "out-1",
                "kind": "insight",
                "context": "insight",
                "sentenceKeys": ["r1", "r2"],
            }
        ],
        "calls": calls,
        "skipped": {"failedRecords": 0, "parseFailures": 0},
    }


def test_summarize_counts() -> None:
    summary = core.summarize(sample_data(), {})
    # 규칙이 놓친 위반 = v1·v2 → LLM 다수결 위반은 v1만
    assert summary["catch"] == {"caught": 1, "total": 2, "undecided": 0}
    # 정답 ok(negation 제외) = o1·o2 + 실제 r1·r2 → 오탐은 o2뿐(r1은 1번만 위반이라 다수결은 ok)
    fp = summary["falsePositive"]
    assert fp["total"] == {"flagged": 1, "total": 4, "undecided": 0}
    assert fp["made"] == {"flagged": 1, "total": 2, "undecided": 0}
    assert fp["real"] == {"flagged": 0, "total": 2, "undecided": 0}
    assert summary["negation"] == {"flagged": 1, "total": 1, "undecided": 0}
    # 흔들림: 3번 다 받은 8문장 중 v2(ok,ok,violation) o2 r1 3개
    assert summary["shaking"] == {"shaky": 3, "total": 8}
    # 참고: 규칙도 잡은 위반(v3)을 LLM도 잡음
    assert summary["bothCaught"] == {"llmCaught": 1, "ruleCaught": 1}
    assert [r["key"] for r in summary["ruleFalsePositives"]] == ["o1"]


def test_conclusion_is_provisional_until_flagged_real_sentences_are_labeled() -> None:
    data = sample_data()
    summary = core.summarize(data, {})
    assert summary["needsGrading"] == ["r1"]
    assert summary["provisional"] is True
    graded = core.summarize(data, {"r1": {"label": "ok", "reason": "정상"}})
    assert graded["provisional"] is False


def test_labels_turn_real_sentence_into_violation_and_catch_it() -> None:
    data = sample_data()
    # r2는 LLM이 한 번도 위반이라 하지 않았으므로 놓친 위반이 된다.
    summary = core.summarize(data, {"r2": {"label": "violation", "reason": "단정"}})
    assert summary["catch"] == {"caught": 1, "total": 3, "undecided": 0}
    assert summary["falsePositive"]["real"]["total"] == 1  # r2가 정답 위반으로 빠짐
    assert summary["labels"]["unknownKeys"] == []


def test_unknown_label_keys_are_reported() -> None:
    summary = core.summarize(sample_data(), {"nope": {"label": "ok", "reason": ""}})
    assert summary["labels"]["unknownKeys"] == ["nope"]


def test_failed_calls_leave_missing_votes_and_are_counted() -> None:
    data = sample_data()
    data["calls"] = [
        c for c in data["calls"] if not (c["target"] == "o2" and c["run"] == 3)
    ]
    data["calls"].append(call("sentence", 3, "o2", ["o2"], [], status="ERROR"))
    summary = core.summarize(data, {})
    assert summary["errors"]["calls"] == 1
    # o2는 2표(위반 2)라 다수결 위반, 흔들림 계산에서는 빠진다
    assert summary["falsePositive"]["made"]["flagged"] == 1
    assert summary["shaking"]["total"] == 7


def test_cost_and_latency_stats() -> None:
    data = sample_data()
    summary = core.summarize(data, {})
    n = len(data["calls"])
    assert summary["usage"]["calls"] == n
    assert summary["usage"]["inputTokens"] == 100 * n
    assert summary["usage"]["costUsd"] == pytest.approx(0.001 * n)
    # 출력 호출(문장 2개, 2초)은 문장당 1초
    assert summary["latency"]["output"]["perSentenceMax"] == 1.0
    assert summary["latency"]["sentence"]["perCallMedian"] == 2.0


def test_markdown_has_main_sections() -> None:
    data = sample_data()
    summary = core.summarize(data, {})
    md = report.markdown(data["meta"], summary, data)
    for heading in (
        "## 결론",
        "## 채점 필요",
        "## 직접 만든 문장별",
        "## 비용·시간",
        "## 기준(category)별",
    ):
        assert heading in md
    assert "채점 전(잠정)" in md
    assert "r1" in md


# ── 실제 저장 파일에서 문장 뽑기 ──
def test_collect_real_from_saved_eval_files() -> None:
    real = core.collect_real()
    kinds = {o["kind"] for o in real["outputs"]}
    assert kinds == {"insight", "trend"}
    insight_outputs = [o for o in real["outputs"] if o["kind"] == "insight"]
    trend_outputs = [o for o in real["outputs"] if o["kind"] == "trend"]
    assert len(insight_outputs) == 130
    assert trend_outputs
    keys = [s["key"] for s in real["sentences"]]
    assert len(keys) == len(set(keys)) > 0
    assert all(s["rule"]["verdict"] in ("ok", "violation") for s in real["sentences"])
    # 출력의 문장 키가 문장 목록과 맞는다
    assert {k for o in real["outputs"] for k in o["sentenceKeys"]} == set(keys)


def test_collect_real_skips_failed_and_unparseable(tmp_path) -> None:
    path = core.DOCS / "insight-2026-11-10.json"
    good = json.loads(path.read_text(encoding="utf-8"))["records"][0]
    failed = dict(good, status="FAILED")
    broken = dict(good, insight={"conclusion": "x"})
    saved = tmp_path / "insight-a.json"
    saved.write_text(
        json.dumps({"records": [good, failed, broken]}, ensure_ascii=False),
        encoding="utf-8",
    )
    real = core.collect_real(insight_files=[saved], register_files=[])
    assert real["skipped"] == {"failedRecords": 1, "parseFailures": 1}
    assert len(real["outputs"]) == 1


# ── 실행 경로(--dry-run) ──
@pytest.fixture(scope="module")
def dry_run_dir(tmp_path_factory):
    out = tmp_path_factory.mktemp("judge-dry")

    async def forbidden(*args, **kwargs):
        raise AssertionError("dry-run에서 LLM을 불렀다")

    original = run.llm.complete_json
    run.llm.complete_json = forbidden
    try:
        asyncio.run(run.main(["--dry-run", "--out", str(out)]))
    finally:
        run.llm.complete_json = original
    return out


def test_dry_run_writes_results_without_calling_llm(dry_run_dir) -> None:
    assert len(list(dry_run_dir.iterdir())) == 2
    data = json.loads(
        next(dry_run_dir.glob("judge-*.json")).read_text(encoding="utf-8")
    )
    assert data["meta"]["dryRun"] is True
    assert data["meta"]["runs"] == run.RUNS
    assert all(c["status"] == "OK" for c in data["calls"])
    # 실제 출력은 출력 1건당 호출 1번, 직접 만든 문장은 문장당 1번, 모두 RUNS번
    assert (
        len(data["calls"]) == (len(data["outputs"]) + len(cases.SENTENCES)) * run.RUNS
    )
    assert "dry-run" in next(dry_run_dir.glob("judge-*.md")).read_text(encoding="utf-8")


def test_dry_run_requires_out() -> None:
    with pytest.raises(SystemExit):
        asyncio.run(run.main(["--dry-run"]))


def test_refuses_to_overwrite_same_day_results(dry_run_dir) -> None:
    with pytest.raises(SystemExit):
        asyncio.run(run.main(["--dry-run", "--out", str(dry_run_dir)]))


def test_rejudge_rewrites_summary_with_labels(dry_run_dir, tmp_path) -> None:
    copy = tmp_path / next(dry_run_dir.glob("judge-*.json")).name
    copy.write_text(
        next(dry_run_dir.glob("judge-*.json")).read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    before = json.loads(copy.read_text(encoding="utf-8"))
    flagged = before["summary"]["needsGrading"]
    assert flagged  # dry-run 가짜 판정이 위반이라 한 실제 문장이 있다
    labels = tmp_path / "labels.json"
    labels.write_text(
        json.dumps({flagged[0]: {"label": "violation", "reason": "테스트"}}),
        encoding="utf-8",
    )
    run.rejudge(copy, labels)
    after = json.loads(copy.read_text(encoding="utf-8"))
    assert after["calls"] == before["calls"]
    assert "rejudgedCommit" in after["meta"]
    assert after["summary"]["labels"]["violations"] == 1
    assert copy.with_suffix(".md").exists()
