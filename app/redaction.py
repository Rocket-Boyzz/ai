"""비밀값·개인정보 가리기(ROC-84, ADR-018). 로그와 LangSmith 추적에 같은 규칙을 쓴다.

가리는 것
- 비밀값: LangSmith 기본 비밀값 규칙(OpenAI·LangSmith·GitHub·AWS 키, Bearer 토큰, JWT, 개인 키 등),
  일부가 가려진 OpenAI 키 모양(`sk-proj-****abcd`, LLM 오류 메시지에 섞임),
  설정된 키·토큰의 실제 값(OPENAI_API_KEY·LANGSMITH_API_KEY·AI_SERVICE_TOKEN).
- 개인정보(2026-11-09 사용자 결정): 이메일, 휴대전화 번호. 기업이 상품 정보에 적은 연락처도 가린다.
  소비자 개인정보는 애초에 프롬프트에 넣지 않는다(ROC-96).

LLM에 보내는 실제 프롬프트는 바꾸지 않는다. 기록(로그·추적)에 남는 값만 가린다.
"""

import os
import re
from collections.abc import Callable
from typing import Any

from langsmith.anonymizer import DEFAULT_SECRET_RULES, create_anonymizer

MASK = "[가림]"
# 기본 규칙 뒤에 더하는 규칙
EXTRA_RULES = [
    # LLM 오류 메시지 속 일부가 가려진 OpenAI 키(sk-proj-*****abcd)나 짧은 키
    re.compile(r"\bsk-[A-Za-z0-9_\-\*]{8,}"),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),  # 이메일
    re.compile(r"(?<!\d)01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)"),  # 휴대전화
]
SECRET_ENV_NAMES = ("OPENAI_API_KEY", "LANGSMITH_API_KEY", "AI_SERVICE_TOKEN")
# 이보다 짧은 값은 흔한 낱말과 겹칠 수 있어 실제 값 일치로는 가리지 않는다.
MIN_SECRET_LENGTH = 8


def _secret_values() -> list[str]:
    values = [(os.environ.get(name) or "").strip() for name in SECRET_ENV_NAMES]
    return sorted(
        {v for v in values if len(v) >= MIN_SECRET_LENGTH}, key=len, reverse=True
    )


def redact(text: str) -> str:
    """문자열 안의 비밀값·이메일·휴대전화를 가린다."""
    if not text:
        return text
    # 실제 키 값은 규칙보다 먼저 지운다(규칙이 키의 일부만 가리면 나머지가 남을 수 있다).
    for value in _secret_values():
        text = text.replace(value, MASK)
    for rule in DEFAULT_SECRET_RULES:
        replace = (rule.get("replace") or MASK).replace("[SECRET_DETECTED]", MASK)
        text = rule["pattern"].sub(replace, text)
    for pattern in EXTRA_RULES:
        text = pattern.sub(MASK, text)
    return text


def redact_node(text: str, path: list[str | int]) -> str:
    """LangSmith anonymizer가 부르는 모양(문자열, 경로)."""
    return redact(text)


def langsmith_anonymizer() -> Callable[[Any], Any]:
    """LangSmith Client(anonymizer=…)에 넘기는 함수. 입력·출력·메타데이터·오류 문자열에 적용된다.

    추적 값은 messages[].content[].data처럼 깊게 중첩되므로 깊이 24까지 본다(LangSmith 비밀값 가리기 기본값).
    """
    return create_anonymizer(redact_node, max_depth=24)
