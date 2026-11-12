"""ROC-84: 실행 기록에서 비밀값·개인정보 가리기.

TC 시나리오 없음(.feature에 해당 TC가 없다). 여기서 단위 테스트로 본다.
- 모든 로그(라이브러리 로그 포함)의 메시지와 예외 traceback에서 비밀값·이메일·휴대전화를 가린다.
- LangSmith로 보내는 입력·출력·메타데이터·오류에도 같은 규칙을 적용한다(2026-11-09: 이메일·전화도 가림).
- LLM에 보내는 실제 프롬프트는 바꾸지 않는다.
실제 LangSmith로는 아무것도 보내지 않는다.
"""

import asyncio
import json
import logging
import uuid
from types import SimpleNamespace

import litellm
import pytest
from fastapi.testclient import TestClient
from langsmith import Client, run_trees
from langsmith.schemas import LangSmithInfo

from app import tracing
from app.jobs import run_job
from app.main import app
from app.redaction import MASK, langsmith_anonymizer, redact
from app.tracing import install_redacting_client

client = TestClient(app)


def offline_client(**kwargs) -> Client:
    """접속하지 않는 LangSmith Client. info를 미리 주면 /info를 묻지 않고, 배치 전송 스레드도 띄우지 않는다.

    실제 Client()는 만들 때 api.smith.langchain.com에 접속을 시도해, 뒤에 도는 "키 없으면 외부 접속 없음"
    테스트(tests/test_tracing.py)에 잡힌다.
    """
    return Client(
        api_key="test-key-not-used",
        info=LangSmithInfo(),
        auto_batch_tracing=False,
        **kwargs,
    )


OPENAI_KEY = "sk-proj-" + "A1b2C3d4" * 6
LANGSMITH_KEY = "lsv2_pt_" + "a1b2c3d4" * 5 + "_0123456789"
MASKED_OPENAI_KEY = (
    "sk-proj-********************abcd"  # OpenAI 오류 메시지가 보여 주는 모양
)


# ---------- 규칙 ----------


@pytest.mark.parametrize(
    "secret",
    [
        OPENAI_KEY,
        MASKED_OPENAI_KEY,
        LANGSMITH_KEY,
        "Bearer abcdefghijklmnop.qrstuv",
        "kim.seller@example.co.kr",
        "010-1234-5678",
        "01012345678",
        "+82-10-1234-5678",
        "82 10 1234 5678",
    ],
)
def test_secrets_and_contacts_are_masked(secret) -> None:
    masked = redact(f"앞 {secret} 뒤")

    assert secret not in masked
    assert masked.startswith("앞 ") and masked.endswith(" 뒤")


def test_configured_secret_values_are_masked_even_without_known_shape(
    monkeypatch,
) -> None:
    monkeypatch.setenv("AI_SERVICE_TOKEN", "plain-service-token-value")

    assert redact("token plain-service-token-value end") == f"token {MASK} end"


# 긴 payload(200자 이상)를 가진 JWT. 이미지 base64 규칙이 payload만 먼저 가리고 header·signature를 남기면 안 된다(ROC-302 리뷰).
JWT_HEADER = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
JWT_PAYLOAD = "eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6" + "QUJDREVGR0hJSktMTU5PUA" * 14
JWT_SIGNATURE = "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJVadQssw5c"
LONG_JWT = f"{JWT_HEADER}.{JWT_PAYLOAD}.{JWT_SIGNATURE}"


@pytest.mark.parametrize(
    "template",
    [
        "{jwt}",
        "Authorization: Bearer {jwt}",
        "요청 token={jwt} 끝",
        "access_token: {jwt}",
    ],
)
def test_long_jwt_is_masked_whole_without_leaving_header_or_signature(template) -> None:
    assert len(JWT_PAYLOAD) > 200

    masked = redact(template.format(jwt=LONG_JWT))

    for part in (JWT_HEADER, JWT_PAYLOAD[:40], JWT_SIGNATURE):
        assert part not in masked
    assert (
        "이미지 데이터" not in masked
    )  # JWT는 비밀값으로 가려지고 이미지 base64로 취급되지 않는다


def test_image_base64_is_still_masked_after_secret_rules() -> None:
    blob = "QUJD" * 200
    masked = redact(f"결과 {blob} 끝")

    assert blob[:100] not in masked
    assert masked == f"결과 [이미지 데이터 {len(blob)}자] 끝"


@pytest.mark.parametrize(
    "text",
    [
        "2026-11-02 주 조회수 12",
        "가격 3900원 120g×5",
        "연령대 20대 여 전환율 14.6%",
        "jobId=3f2b8c1e-7d4a-4c9e-9b1a-2e6f5d8c0a17",
        "요소 term=단호박 skip",
        "바코드 8801012345678 상품",
        "상품 ID OS8801045570419",
        "사용자ab01012345678",
        "유선 02-123-4567",
        "inputTokens=1234567 costUsd=0.00082",
    ],
)
def test_ordinary_text_is_unchanged(text) -> None:
    assert redact(text) == text


# ---------- 로그 ----------


def test_log_with_dict_args_and_percent_is_kept(caplog) -> None:
    with caplog.at_level(logging.INFO, logger="app"):
        logging.getLogger("app.test").info("%(who)s 100%%", {"who": "판매자"})
        logging.getLogger("app.test").info("전환율 14.6% 그대로")

    assert [r.getMessage() for r in caplog.records[-2:]] == [
        "판매자 100%",
        "전환율 14.6% 그대로",
    ]


def test_log_message_and_args_are_masked(caplog) -> None:
    with caplog.at_level(logging.INFO, logger="app"):
        logging.getLogger("app.test").info(
            "키=%s 연락처=%s", OPENAI_KEY, "010-1234-5678"
        )

    assert caplog.records[-1].getMessage() == f"키={MASK} 연락처={MASK}"


def test_library_logs_are_masked_too(caplog) -> None:
    with caplog.at_level(logging.WARNING, logger="LiteLLM"):
        logging.getLogger("LiteLLM").warning(
            "Incorrect API key provided: %s", MASKED_OPENAI_KEY
        )

    assert MASKED_OPENAI_KEY not in caplog.text


def test_exception_traceback_is_masked(caplog) -> None:
    with caplog.at_level(logging.ERROR, logger="app"):
        try:
            raise RuntimeError(f"인증 실패 {OPENAI_KEY} 문의 seller@example.com")
        except RuntimeError:
            logging.getLogger("app.test").exception("작업 실패")

    assert OPENAI_KEY not in caplog.text and "seller@example.com" not in caplog.text
    assert "RuntimeError" in caplog.text  # 오류 종류와 위치는 남는다


def test_unexpected_job_failure_log_has_no_secret(caplog) -> None:
    # 작업 중 예상 못 한 예외(라이브러리 오류 메시지에 키가 섞인 경우)도 작업 실패 로그에서 가려진다.
    async def boom(*_args, **_kwargs):
        raise litellm.AuthenticationError(
            f"Incorrect API key provided: {MASKED_OPENAI_KEY}",
            llm_provider="openai",
            model="m",
        )

    graph = SimpleNamespace(ainvoke=boom, checkpointer=None)
    job = {
        "jobId": "job-r",
        "type": "ping",
        "status": "CREATED",
        "traceId": str(uuid.uuid4()),
    }
    with caplog.at_level(logging.INFO, logger="app"):
        asyncio.run(run_job(job, graph, {}, uuid.UUID(job["traceId"])))

    assert job["status"] == "FAILED"
    assert "작업 실패" in caplog.text
    assert MASKED_OPENAI_KEY not in caplog.text


def test_llm_still_receives_original_prompt(monkeypatch) -> None:
    # 기록만 가리고, LLM에 보내는 실제 입력은 바꾸지 않는다.
    seen = []

    async def fake_acompletion(**kwargs):
        seen.append(kwargs)
        message = SimpleNamespace(
            content=json.dumps({"description": "초안"}), tool_calls=None
        )
        return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)

    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)
    body = {
        "name": "단호박 아이스",
        "categoryName": "아이스크림",
        "price": 3900,
        "unitLabel": "1팩",
        "keyFeatures": "문의 010-1234-5678",
        "keywords": [],
    }

    client.post("/ai/v1/intro-drafts", json=body)

    assert "010-1234-5678" in seen[0]["messages"][1]["content"]


# ---------- LangSmith ----------


def test_langsmith_client_masks_inputs_outputs_metadata_and_error() -> None:
    ls = offline_client(anonymizer=langsmith_anonymizer())
    inputs = {
        "messages": [
            {
                "role": "user",
                "content": [{"data": {"keyFeatures": "문의 010-1234-5678"}}],
            }
        ]
    }

    # 실제 전송 직전 단계(Client 내부 가리기)를 직접 부른다.
    hidden_inputs = ls._hide_run_inputs(inputs)
    hidden_outputs = ls._hide_run_outputs({"content": f"키 {OPENAI_KEY}"})
    hidden_metadata = ls._hide_run_metadata({"note": "seller@example.com"})
    hidden_error = ls._hide_run_error(f"AuthenticationError: {MASKED_OPENAI_KEY}")

    assert "010-1234-5678" not in json.dumps(hidden_inputs, ensure_ascii=False)
    assert OPENAI_KEY not in json.dumps(hidden_outputs)
    assert "seller@example.com" not in json.dumps(hidden_metadata)
    assert MASKED_OPENAI_KEY not in hidden_error


def test_client_is_installed_once_with_anonymizer(monkeypatch) -> None:
    monkeypatch.setattr(run_trees, "_CLIENT", None)
    monkeypatch.setattr(tracing, "Client", offline_client)

    install_redacting_client()
    first = run_trees.get_cached_client()
    install_redacting_client()

    assert first._anonymizer is not None
    assert run_trees.get_cached_client() is first  # 두 번째에는 새로 만들지 않는다


def test_no_langsmith_client_is_made_when_tracing_is_off(monkeypatch) -> None:
    # 리뷰 지적: 추적이 꺼져 있으면 LangSmith 클라이언트를 만들지 않는다(만들 때 접속·스레드가 생긴다).
    monkeypatch.setattr(run_trees, "_CLIENT", None)

    accepted = client.post("/ai/v1/ping", json={"message": "hi"})

    assert accepted.status_code == 202
    assert run_trees._CLIENT is None
