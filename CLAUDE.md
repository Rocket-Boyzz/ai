# CLAUDE.md

이 파일은 Claude Code가 `ai` 레포에서 작업할 때 따르는 지침입니다. 레포 담당자가 프로젝트 구조·빌드 방법·코드 규칙을 이어서 추가합니다.

## 프로젝트

- 서비스: 내일의 장 (가상 구매 데이터 기반 기업용 신제품 수요 검증 테스트베드)
- 이 레포: AI 서버 (FastAPI, LangGraph, LangChain, LiteLLM, Pydantic)

## 브랜치

- git flow를 따른다. 기능 작업은 `develop`에서 `feature/*` 브랜치를 만들고, PR은 `develop`으로 보낸다.
- `main`에는 직접 커밋하지 않는다.

## 테스트

> **상태: 초안 (팀 합의 필요)**
> QA 담당(박태정)이 제안한 내용입니다. 팀 합의 후 이 표시를 지우고 확정합니다.
> 합의 전까지는 아래 규칙을 권장 사항으로 따릅니다.

- 기능을 구현할 때 단위 테스트를 **같은 PR에** 함께 작성한다.
- 구현 전에 `docs/qa/test-requirements.md`에서 관련 항목을 찾아 테스트로 옮긴다. (QA가 추가할 예정. 파일이 없으면 이 항목은 건너뛴다.)
- 테스트 이름에 TC ID를 남긴다. 예: `def test_tc_ai_003_cited_number_mismatch_is_blocked():` 또는 docstring에 `[TC-AI-003]`
- 테스트 도구: pytest (결정적 동작), LangSmith 또는 Langfuse (품질 평가)
- PR 전에 로컬에서 `pytest`를 실행해 통과를 확인한다. (빌드 도구 확정 전 예시. 확정되면 실제 명령으로 고친다.)
- QA 문서 원본과 전체 테스트 계획은 `Rocket-Boyzz/qa` 레포에 있다.
