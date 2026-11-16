# 내일의 장

기업이 테스트 상품을 등록하면 가상 쇼핑몰에서 소비자의 조회·가상 구매 반응을 모아 수요 검증 대시보드와 AI 인사이트로 돌려주는 서비스.

- 개발 기간: 2026-10-26 ~ 11-20. Must 기능 우선.
- 저장소: `Rocket-Boyzz/frontend`(React·TypeScript), `backend`(Spring Boot), `ai`(FastAPI·LangGraph), `infra`, `qa`, `tomorrow-market`(공통 문서)
- Jira 프로젝트: `ROC`(내일의장)

## 작업 방식
- 팀 문서(Confluence·ADR) 내용이 필요하면 `docs-reader` 서브에이전트에 묻는다. 세션당 하나만 만들고, 이후에는 같은 docs-reader를 이어서 부른다.
- 코드 구현은 `implementer` 서브에이전트에 맡긴다. 작업을 넘길 때 Jira 키, 대상 저장소, 완료 기준, docs-reader에게 받은 내용 중 그 작업에 필요한 부분을 함께 준다.
- 구현이 끝나면 `reviewer` 서브에이전트로 검토한다.
- 메인 에이전트는 작업을 나누고, 결과를 모아 사용자에게 보고한다.
- Jira 키가 없는 작업은 Git 작업 전에 사용자에게 키를 확인한다.
- 작업 중 설계·정책·범위에 대한 결정이 나오면 `adr` 스킬로 기록할지 사용자에게 묻는다.

## 팀 지침 (스킬)
| 스킬 | 언제 |
|---|---|
| `git-convention` | 브랜치·커밋 작성 |
| `code-convention` | 코드 작성·수정 |
| `jira-workflow` | Jira Task 등록·상태 관리, 에픽 선택 |
| `api-convention` | API 설계·구현·연동 |
| `ai-agent-rules` | AI 서버·에이전트·프롬프트 작업 |
| `adr` | 결정을 기록하거나, 이미 정해진 결정이 있는지 찾을 때 |
| `bdd-test` | 기능 구현·테스트 작성(.feature에서 시작하는 TDD), 테스트 규칙 점검(`/bdd-test check`) |

---

# 이 저장소: ai

- 역할: 백엔드만 호출하는 내부 AI 서버(`/ai/v1`). 그래프 3개(1차 분석, 2차 상품 등록, 인사이트)와 작업 조회
- 스택: FastAPI, LangGraph, LangChain, LiteLLM, Pydantic, LangSmith(실행 추적), Ruff

## 명령어
- 설치: `uv sync` (Python 3.13, `.python-version`)
- 실행: `uv run uvicorn app.main:app --reload`
- 린트: `uv run ruff check .`
- 포매팅 확인: `uv run ruff format --check .` (고치기: `uv run ruff format .`)
- 테스트: `uv run pytest` (하나만: `uv run pytest tests/test_main.py::test_health`, `@todo` 시나리오만: `uv run pytest -m todo`)

## 이 저장소에서 지킬 것
- 모든 작업에 `ai-agent-rules`를 따른다.
- AI 요청은 `202` + `jobId`로 바로 응답하고, 그래프는 비동기로 실행한다.
- 에이전트에는 등록된 도구만 주고, 쓰기 권한(진열 승인, 가격 확정, 이벤트 수정)은 주지 않는다.
- 에이전트에 개인 단위 행동 데이터를 넘기지 않는다. 인사이트는 서버 집계 결과만 쓴다.
- 프롬프트는 별도 파일로 관리하고, 바꾸면 대표 입력으로 결과를 확인한다.
- 실행마다 `traceId`를 남기고, 로그에 API 키와 개인정보 원문을 넣지 않는다.

## LLM mock (테스트 환경 전용)
- `LLM_MODE=mock`이면 LLM·결정 모델(OPENAI_API_KEY)을 부르지 않고 검증을 통과하는 고정 모양 응답을 쓴다. 기동 때 경고 로그가 한 줄 남는다. 대상은 인사이트·분류·요소 분해·설명 초안·초안 검사·대표 이미지(생성)이고 트렌드 해석은 mock이 아니다(네이버 결과가 모두 failed·no_data면 LLM 없이 끝난다).
- 기본(없음)은 실제 호출이다. 운영·dev 배포 설정에는 넣지 않는다. QA Test env(qa 레포)만 쓴다(`app/settings.py` LLM_MOCK).
- 금지 표현 LLM 판정(아래 절)도 mock이면 LLM을 부르지 않고 `skipped`(이유 `mock`)로 기록한다.

## 실행 추적 (LangSmith)
- 켜기: 서버를 띄우는 셸에서 `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT`를 `export`한다. 조직 단위 키면 `LANGSMITH_WORKSPACE_ID`도 넣는다(없으면 403으로 거절돼 기록이 남지 않는다). 앱은 `.env`를 자동으로 읽지 않는다. 스위치나 키가 하나라도 없으면 아무것도 보내지 않는다(`app/tracing.py`).
- 보는 곳: LangSmith 웹(smith.langchain.com)의 해당 프로젝트. 작업 조회 응답의 `traceId`가 실행 ID이고, 메타데이터 `jobId`·`jobType`·`requestId`(백엔드 `X-Request-Id`)로도 찾는다.
- 그 안에 노드 실행과, 노드 아래 LLM 호출이 LLM 실행으로 남는다(모델·입출력 토큰·비용(USD)·프롬프트·응답 원문, `app/llm.py`). 카테고리 분류(Decisions API) 호출도 `Decision …` LLM 실행으로 남는다(`app/classification/decisions.py`).
- 로그로 찾기: 작업 접수·시작·완료·실패 로그에 `jobId·traceId·requestId`가 있고, 작업 실행 중의 노드·LLM 호출 로그 끝에는 `jobId·traceId`가 붙는다(`app/log_context.py`). LLM 호출 로그에는 모델·토큰·비용·시간만 있고 원문은 없다.
- 가리기: LangSmith로 보내는 값과 모든 로그에서 비밀값·이메일·휴대전화를 `[가림]`으로 바꾼다(`app/redaction.py`, 추적이 켜져 있을 때 첫 작업 실행 전에 `install_redacting_client`). 휴대전화만 가리고 유선전화는 가리지 않는다. 실제 LLM 입력은 그대로다.
- 테스트는 `tests/conftest.py`가 추적 환경변수를 비우므로 셸에 키가 있어도 전송하지 않는다.

## 금지 표현 LLM 판정 (ROC-253)
- 금지 표현 검사는 규칙(낱말 목록, 바닥)과 LLM 판정 두 겹이다. 인사이트·트렌드 해석 그래프에서 규칙 검사를 통과해 나가는 최종 LLM 출력 한 번만 문장 뜻으로 판정한다(`judge_banned` 노드, `app/tools/banned_judge.py`). 재시도 시도·실패한 작업·서버 틀 문장(`textSource: template`)은 판정하지 않는다.
- 경고(기록)만 한다(2026-11-10 결정, ai ADR `2026-11-10-banned-phrase-rule-and-llm-warn`). 결과·상태·재시도·API 응답은 바꾸지 않고, 로그 한 줄(`금지 표현 LLM 판정 …`, 문장·이유 원문 없음)·LangSmith 판정 실행(위반 문장 번호·칸·기준·이유)·메트릭에만 남긴다.
- 판정은 결과가 나가기 전에 기다리므로 작업 시간에 더해진다(측정 중앙값: 인사이트 8.25초·트렌드 12.2초, 상한은 각각 15초·25초). 시간 초과·LLM 오류·형식 오류·예산 초과, 판정 단계의 내부 오류(기록·메트릭 등)는 재시도 없이 건너뛰고 작업은 그대로 `COMPLETED`다.
- 비용은 월 예산 누적과 작업 사용량에 들어가지만, 시간 초과로 취소된 호출은 응답을 못 받아 잡히지 않을 수 있다.
- 설정: `BANNED_JUDGE_MODE`(`warn` 기본·`off`, 그 밖의 값은 off로 보고 기동 때 경고 로그), `BANNED_JUDGE_MODEL`(기본 `DEFAULT_LLM_MODEL`), `BANNED_JUDGE_INSIGHT_TIMEOUT_SECONDS`(기본 15)·`BANNED_JUDGE_TREND_TIMEOUT_SECONDS`(기본 25). 프롬프트는 `app/prompts/banned_judge_*.md`이고 측정(`evals/judge/`)과 같은 파일이다. 바꾸면 측정을 다시 돌려 확인한다.

## 대표 이미지 생성 (ROC-302)
- `POST /ai/v1/image-drafts`(ai ADR `2026-11-12-product-image-generation`, 프롬프트·검사 제거는 `2026-11-12-image-generation-prompt-and-no-check`, 모델·사실적 촬영 프롬프트로 교체는 `2026-11-13-image-model-flare-and-realistic-prompt`). 상품명·카테고리·특징·키워드로 카테고리(중분류 코드) 스타일 1장을 만든다. `package`(라면 50013960·스낵 50022619·아이스크림 50023159와 표에 없는 코드)와 `combo`(밀키트 50014240·냉동/간편조리 50000026). 가격·용량·설명·이미지는 받지 않는다. 그래프는 `app/graphs/image_draft.py`(생성 → WebP 변환)이다. 자동 검사·자동 재생성은 없다(재생성은 BE의 기존 규칙대로 기업이 입력을 바꿔서 한다).
- 생성 프롬프트는 시드 이미지 생성(ROC-305)과 같은 `app/prompts/image_draft_{package,combo}.md`이고, 버전·템플릿·스타일 표와 세부 카테고리별 포장 형태 표(`PACKAGE_FORMS`, backend V12 depth 3 43개)는 `app/image_prompts.py` 한 곳을 서비스와 시드 스크립트가 같이 쓴다. 자리표시자는 `$name`·`$category_name`·`$key_features`·`$keywords`·`$package_form`·`$tableware`(combo)이고, 포장 형태·접시류는 서버가 `categoryName`으로 표에서 채운다(표에 없으면 기본 문구, 새 입력 칸 없음). 아이스크림은 상품명 → 특징·키워드 순서로 낱말 규칙(`FORM_RULES`)으로 형태를 먼저 고르고, 맞는 규칙이 없으면 표 값을 쓴다(태그를 지운 값으로 본다). 결과 `promptVersion`은 `image-package-2026-11-13-2`·`image-combo-2026-11-13-1`이고 프롬프트 파일을 바꾸면 그 값을 고친다. 결과는 `{ style, promptVersion, image: { mimeType, base64, width, height } }`다.
- 이미지 모델은 OpenAI Images API(`images.edit`)를 직접 부르고 배경 참고 이미지(`app/prompts/image_draft_background.png`(시드 이미지 생성과 같은 파일))를 함께 보낸다. 응답은 WebP(품질 90, 1024×1024)로 바꿔 `result.image.base64`에 담는다.
- 이미지 생성 실패·시간 초과(`IMAGE_TIMEOUT_SECONDS`)는 작업 `FAILED`(`IMAGE_GENERATION_FAILED`)이고 다시 시도하지 않는다. LLM 상한(`LLM_TIMEOUT_SECONDS`)과 따로다.
- 보관: 끝난 뒤 `IMAGE_RESULT_TTL_SECONDS`가 지나면 `result`의 이미지를 지우고 `FAILED`(`RESULT_EXPIRED`)로 바꾼다. 작업 조회와 새 작업 접수 때 확인한다(`app/jobs.py`). 작업이 프로세스 메모리에 쌓여 이미지가 메모리를 키우지 않게 하려는 것이다.
- 비용: 이미지 모델은 LiteLLM 가격표에 없어 1장당 `IMAGE_COST_USD`(기본 0.05, 실측 약 $0.018~0.025의 보수적 추정)를 작업 사용량·월 예산 누적에 더한다(LLM 호출은 없다). 응답을 못 받은 시간 초과 호출은 잡히지 않을 수 있다.
- mock(`LLM_MODE=mock`): 이미지 모델을 부르지 않고 스타일별 고정 샘플(`app/assets/image_sample_{package,combo}.webp`)을 돌려준다. 비용은 더하지 않는다.
- base64는 로그·LangSmith에 남기지 않는다. 이미지 생성 LangSmith 실행에는 프롬프트와 길이·형식만 남기고, 그래프 상태·결과에 실린 base64는 `app/redaction.py`가 `[이미지 데이터 N자]`로 가린다(로그도 같은 규칙).
- 설정: `IMAGE_MODEL`(기본 `gpt-image-2.5-flare`), `IMAGE_TIMEOUT_SECONDS`(180), `IMAGE_RESULT_TTL_SECONDS`(900), `IMAGE_COST_USD`(0.05).

## 메트릭 (Prometheus)
- 경로: `GET /metrics`(Prometheus 텍스트 형식). API와 같은 포트(8000)이고 인증은 없다. 내부망에서만 열려 있어야 한다(`app/metrics.py`).
- 라벨에는 값이 정해진 항목만 넣는다. jobId·traceId·요청 값은 넣지 않고, 경로는 `/ai/v1/jobs/{job_id}`처럼 템플릿으로 묶는다(없는 경로는 `unmatched`).

| 지표 | 종류 | 라벨 |
|---|---|---|
| `http_requests_total` | counter | `method`, `path`, `status` |
| `http_request_duration_seconds` | histogram | `method`, `path` |
| `ai_jobs_in_progress` | gauge | `type` |
| `ai_jobs_total` | counter | `type`, `status`(`COMPLETED`·`FAILED`·`WAITING`) |
| `ai_job_duration_seconds` | histogram | `type` |
| `ai_banned_judge_total` | counter | `type`(`insight`·`trend`), `result`(`flagged`·`clean`·`skipped`) |

- `http_request_duration_seconds`는 응답이 시작될 때까지라, 응답 뒤에 도는 작업 실행 시간은 `ai_job_duration_seconds`에만 잡힌다.
- 1차 분석(`idea_analysis`)은 멈출 때(`WAITING`)와 이어 간 뒤 끝날 때 한 번씩 세므로, 작업 하나가 두 번 잡히고 처리 시간도 두 구간으로 나뉜다.
- 시리즈는 처음 발생할 때 생긴다(예: `FAILED`는 첫 실패 뒤). 작업을 새로 만들 때 `jobs.py`의 `run_job` 데코레이터(`@track_job`)를 유지하면 자동으로 잡힌다.
