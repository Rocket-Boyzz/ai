# 내일의 장 AI 서버

FastAPI + LangGraph. 백엔드만 호출하는 내부 API(`/ai/v1`)이며, 설계는 Confluence 「AI 서버 API 명세서」·「에이전트 구성도」를 따릅니다.

## 실행

```bash
uv sync
uv run uvicorn app.main:app --reload
```

## 검사

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
```
