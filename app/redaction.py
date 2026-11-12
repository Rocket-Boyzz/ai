"""비밀값·개인정보 가리기(ROC-84, ADR-018). 로그와 LangSmith 추적에 같은 규칙을 쓴다.

가리는 것
- 비밀값: LangSmith 기본 비밀값 규칙(OpenAI·LangSmith·GitHub·AWS 키, Bearer 토큰, JWT, 개인 키 등),
  일부가 가려진 OpenAI 키 모양(`sk-proj-****abcd`, LLM 오류 메시지에 섞임),
  설정된 키·토큰의 실제 값(OPENAI_API_KEY·LANGSMITH_API_KEY·AI_SERVICE_TOKEN).
- 개인정보(2026-11-09 사용자 결정): 이메일, 휴대전화 번호. 기업이 상품 정보에 적은 연락처도 가린다.
  소비자 개인정보는 애초에 프롬프트에 넣지 않는다(ROC-96).
- 이미지 데이터(ROC-302): 대표 이미지의 base64(data URL 포함). 크기만 남기고 본문은 지운다. 작업 결과·그래프 상태·
  비전 검사 입력에 실리는 값이 로그와 LangSmith에 그대로 나가지 않게 한다.

LLM에 보내는 실제 프롬프트는 바꾸지 않는다. 기록(로그·추적)에 남는 값만 가린다.
"""

import os
import re
from collections.abc import Callable
from functools import cache
from typing import Any

from langsmith.anonymizer import DEFAULT_SECRET_RULES, create_anonymizer

MASK = "[가림]"
# 기본 규칙 뒤에 더하는 규칙
EXTRA_RULES = [
    # LLM 오류 메시지 속 일부가 가려진 OpenAI 키(sk-proj-*****abcd)나 짧은 키
    re.compile(r"\bsk-[A-Za-z0-9_\-\*]{8,}"),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),  # 이메일
    # 휴대전화(국내 010-…, 국제 +82-10-…). 유선전화(02-, 031-)는 가리지 않는다(2026-11-09 결정 범위).
    # 앞이 영문·숫자면(ab01012345678, 바코드 안) 휴대전화로 보지 않는다.
    re.compile(
        r"(?<![\w+])(?:\+?82[-.\s]?1[016789]|01[016789])[-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)"
    ),
]
# 이미지 base64: data URL 전체, 또는 공백 없이 이어지는 base64 글자가 길게(200자 이상) 이어진 구간. 내용 없이 길이만 남긴다.
# 한계: 공백 없는 200자 이상 URL·식별자도 가려질 수 있고, 줄바꿈으로 끊긴 base64는 가려지지 않는다(길이 200자 미만 조각).
# LONG_BASE64는 비밀값·이메일·전화 규칙을 모두 적용한 뒤에 쓴다. 먼저 쓰면 긴 JWT payload만 가려지고 header·signature가 남는다.
IMAGE_DATA_URL = re.compile(r"data:image/[A-Za-z0-9.+-]+;base64,[A-Za-z0-9+/_=-]*")
LONG_BASE64 = re.compile(r"[A-Za-z0-9+/_-]{200,}={0,2}")
# 가릴 것이 있을 수 있는 문자열인지 빠르게 거른다(로그마다 규칙 전부를 돌리지 않으려고).
# 기본 비밀값 규칙·추가 규칙이 잡는 모양의 공통 조각이다. 놓치면 가리지 않으므로 넓게 둔다.
MAYBE_SENSITIVE = re.compile(
    r"@|sk-|lsv2_|ls__|gh[pousr]_|github_pat_|glpat-|AKIA|ASIA|ABIA|ACCA|A3T|AIza|ya29\.|xox|xapp-|"
    r"hooks\.slack|_live_|_test_|npm_|pypi-|SG\.|eyJ|PRIVATE KEY|bearer|token|secret|passw|key|auth|"
    r"01[016789]|82",
    re.IGNORECASE,
)
SECRET_ENV_NAMES = ("OPENAI_API_KEY", "LANGSMITH_API_KEY", "AI_SERVICE_TOKEN")
# 이보다 짧은 값은 흔한 낱말과 겹칠 수 있어 실제 값 일치로는 가리지 않는다.
MIN_SECRET_LENGTH = 8


def _secret_values() -> tuple[str, ...]:
    """설정된 키·토큰 값(8자 이상). 8자 미만 값은 실제 값 일치로 가리지 않는다(모양 규칙에는 걸릴 수 있다)."""
    return _sorted_secrets(
        tuple((os.environ.get(name) or "").strip() for name in SECRET_ENV_NAMES)
    )


@cache
def _sorted_secrets(values: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(
        sorted(
            {v for v in values if len(v) >= MIN_SECRET_LENGTH}, key=len, reverse=True
        )
    )


def _image_mask(match: re.Match[str]) -> str:
    return f"[이미지 데이터 {len(match.group(0))}자]"


def mask_data_url(text: str) -> str:
    """`data:image/…;base64,…` 전체를 `[이미지 데이터 N자]`로 바꾼다. 모양이 정해져 있어 다른 규칙보다 먼저 써도 된다."""
    return IMAGE_DATA_URL.sub(_image_mask, text) if "data:image/" in text else text


def mask_long_base64(text: str) -> str:
    """공백 없이 이어진 base64 글자 200자 이상 구간을 가린다. 다른 비밀값 규칙을 모두 적용한 뒤에 부른다."""
    return LONG_BASE64.sub(_image_mask, text) if len(text) >= 200 else text


def redact(text: str) -> str:
    """문자열 안의 비밀값·이메일·휴대전화·이미지 base64를 가린다."""
    if not text:
        return text
    text = mask_data_url(text)
    # 실제 키 값은 규칙보다 먼저 지운다(규칙이 키의 일부만 가리면 나머지가 남을 수 있다).
    secrets = _secret_values()
    for value in secrets:
        text = text.replace(value, MASK)
    if MAYBE_SENSITIVE.search(text):
        for rule in DEFAULT_SECRET_RULES:
            replace = (rule.get("replace") or MASK).replace("[SECRET_DETECTED]", MASK)
            text = rule["pattern"].sub(replace, text)
        for pattern in EXTRA_RULES:
            text = pattern.sub(MASK, text)
    # 이미지 base64는 마지막에 가린다(위 규칙이 긴 JWT 등을 통째로 먼저 가리도록).
    return mask_long_base64(text)


def redact_node(text: str, path: list[str | int]) -> str:
    """LangSmith anonymizer가 부르는 모양(문자열, 경로)."""
    return redact(text)


def langsmith_anonymizer() -> Callable[[Any], Any]:
    """LangSmith Client(anonymizer=…)에 넘기는 함수. 입력·출력·메타데이터·오류 문자열에 적용된다.

    추적 값은 messages[].content[].data처럼 깊게 중첩되므로 깊이 24까지 본다(LangSmith 비밀값 가리기 기본값).
    """
    return create_anonymizer(redact_node, max_depth=24)
