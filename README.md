# 내일의 장 AI 서버

FastAPI + LangGraph. 백엔드만 호출하는 내부 API(`/ai/v1`)이며, 설계는 Confluence 「AI 서버 API 명세서」·「에이전트 구성도」를 따릅니다.

## 실행

```bash
uv sync
uv run uvicorn app.main:app --reload
```

`AI_SERVICE_TOKEN`을 설정하면 `/ai/v1/` 요청에 `Authorization: Bearer {토큰}`이 있어야 하고, 없거나 다르면 401 `UNAUTHORIZED`입니다. 비우면 검증하지 않습니다(`/health`, `/metrics`는 항상 검증 안 함).

## 검사

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

실제 LLM으로 인사이트 10종을 평가하는 스크립트는 기본 테스트에 들어가지 않습니다. 실행 방법은 `evals/insight/README.md`, 결과는 `docs/eval/`에 있습니다(ROC-99).
