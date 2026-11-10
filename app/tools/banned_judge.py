"""금지 표현 LLM 판정(ROC-253): 문장 나누기·프롬프트·응답 검증과, 서비스가 최종 출력을 판정하는 단계.

규칙 검사(낱말 목록)는 바닥이고, 이 판정은 그 위에 얹는 두 번째 겹이다. 2026-11-10 결정: 경고(기록)만 하고 출력·상태·재시도는
바꾸지 않는다(ai ADR 2026-11-10-banned-phrase-rule-and-llm-warn.md).
측정(evals/judge)과 서비스가 같은 프롬프트(app/prompts/banned_judge_*.md)·문장 나누기·응답 검증을 써야 측정 결과가 서비스에 유효하다.
"""

import json
from pathlib import Path
from string import Template

from app import llm
from app.prompt_tags import strip_prompt_tags
from app.tools.validate_insight import SENTENCE_END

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
