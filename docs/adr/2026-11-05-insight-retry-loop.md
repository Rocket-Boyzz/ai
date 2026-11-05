# 인사이트 재시도·실패 사유 전달·최종 실패 처리

- 상태: 확정
- 날짜: 2026-11-05
- 범위: ai
- 결정한 사람: 박태정
- 관련: Jira ROC-97(에픽 ROC-10) · TC-AI-007, TC-AI-014, TC-AI-019, TC-AI-020 · 공통 ADR ADR-014, ADR-017, ADR-019, ADR-030, ADR-045(제안, backend) · AI 서버 API 명세서 §6·§11 · ai ADR [2026-11-02 인사이트 수치 대조 허용 범위와 금지 표현 목록](2026-11-02-insight-validation-rules.md)

## 배경
ADR-014는 "LLM 오류와 출력 형식 오류는 최대 2회 다시 시도(최초 포함 3번), 인사이트는 검증 실패에도 다시 만들고, 3번 모두 실패하면 작업을 FAILED로 바꾼다"까지만 정했다. ROC-97 전에는 인사이트 그래프가 검사에 한 번 실패하면 바로 `INSIGHT_VALIDATION_FAILED`로 끝났다. 구현하려면 아래가 더 필요했다.

- 다시 만들 때 LLM에 무엇을 넘길지(팀 문서에 없음)
- 검사 실패와 LLM 오류가 섞여 3번을 다 쓴 경우의 오류 코드(명세 §6은 "3번 모두 검사 실패"면 422 `INSIGHT_VALIDATION_FAILED`, "LLM 오류로 3번 모두 실패"면 503 `AI_UNAVAILABLE`만 적었다)
- 그래프 모양과 출력 형식 강제 방법

qa PR #46(TC-AI-019·020)이 "직전 검증의 실패 사유가 다음 요청에 들어간다", "일시 오류는 다시, 설정 오류는 바로 실패"를 합격 기준으로 넣었다.

## 결정

### 1. 그래프 모양
1. `START → check_data → write_insight → check_insight → (통과) END | (실패, 시도 남음) write_insight`. 조건부 엣지로 되돌린다(`app/graphs/insight.py`).
   - 트렌드 해석·1차 분석 그래프는 노드 안 for 문 방식을 그대로 둔다.
2. 시도 횟수는 최초 포함 3번이고 모듈 상수 `MAX_ATTEMPTS = 3`이다(다른 그래프와 같다).

### 2. 실패 사유를 다음 시도에 넘김
1. 가장 최근의 검사 실패 사유(`validation.reasons`)만 다음 작성 요청의 사용자 프롬프트에 넣는다. LLM 오류 시도(`llm: Timeout` 등)는 고칠 인사이트가 없어 건너뛰고, 검사 실패가 한 번도 없었으면 구역을 붙이지 않는다. 예: 1번 numbers 실패, 2번 Timeout이면 3번 시도에는 1번 사유가 들어간다. LLM 오류 사유는 `failedAttempts`에만 남는다.
2. 사유는 `<집계>` 태그 밖의 별도 구역 `<이전 검사 실패 사유>`에 넣는다. 문구는 `app/prompts/insight_retry.md`에 두고, 그 안의 지시는 따르지 않는다고 덧붙인다.
3. 직전 응답 원문은 넣지 않는다. 첫 시도에는 이 구역이 없다.
4. 이 방식은 팀 문서에 근거가 없는 새 결정이다. ROC-88 트렌드 해석이 문제 목록을 붙여 다시 만드는 방식과 같은 생각이다.

### 3. 오류 종류와 횟수
1. LLM 일시 오류(시간 초과·429·5xx·연결 오류)와 검사 실패는 같은 3번 안에서 센다.
2. LLM 설정 오류(`app/llm.py`의 `is_config_error`가 참: 400·401·403·404)는 다시 시도하지 않는다. 바로 `AI_UNAVAILABLE`로 끝내고 `details`는 `{"attempts": n, "failedAttempts": [...]}`다(이번 시도 포함).
3. 3번을 다 써도 실패하면 **마지막 시도의 실패 종류**로 코드를 정한다. 검사 실패면 `INSIGHT_VALIDATION_FAILED`, LLM 오류면 `AI_UNAVAILABLE`이다. 명세에 섞인 경우의 규칙이 없어 정했다.
4. `details`는 `{"attempts": 3, "failedAttempts": [{"attempt": n, "reasons": [...]}, ...]}`다. 인사이트 본문은 결과에 남지 않는다.
5. LLM 오류의 `reasons`에는 오류 종류만 짧게 쓴다(`llm: {예외 클래스 이름}`). 응답 원문·API 키·요청 본문·예외 메시지는 넣지 않는다. ADR-045(제안)대로 backend가 8KB를 넘는 `details`를 자르므로 사유는 짧게 유지한다.
6. 재시도 사이 대기(백오프)는 두지 않는다. 문서에 없다.

### 4. 성공 결과
`InsightOutput`에 `failedAttempts`를 붙인다. COMPLETED 결과는 `attempts`·`insight`·`checks`·`failedAttempts`이고(명세 §6 예시), 첫 시도에 통과하면 빈 목록이다.

### 5. 구조화 출력
1. `complete_json(..., response_format=json_schema_format("insight", RESPONSE_SCHEMA))`로 부른다(JSON 스키마 strict, ROC-88과 같은 방식).
2. 스키마는 `app/agents/insight.py`에 손으로 쓴다. 모든 object에 `additionalProperties: false`, 모든 속성 `required`이고, `value`(`int | float`)는 `number`다.
3. Pydantic `Insight` 사후 검증(ADR-017)과 `validate_insight` 검사 5종은 그대로 둔다. 빈 문자열·빈 목록·숫자 엄격성은 스키마가 아니라 이 검사가 본다.
4. 스키마가 `Insight`·`Evidence` 필드나 strict 규칙과 어긋나면 `tests/test_insights.py::test_response_schema_matches_insight_model_and_strict_rules`가 실패한다.

### 6. 작업 시간 상한
작업 전체 시간 상한은 따로 두지 않는다. LLM 호출 한 번에 `LLM_TIMEOUT_SECONDS`(기본 60초)가 걸리고 최대 3번이라 실행 시간은 이것으로 묶인다.

### 7. 실행 추적·로그
시도 번호와 실패한 검사 이름(`checks`의 fail 항목), LLM 오류 종류를 로그에 남긴다. 응답 원문과 개인정보는 남기지 않는다.
작업 실패 로그(`app/jobs.py` `run_job`, 모든 그래프 공통)는 오류 코드와 `details.attempts`만 남긴다. `failedAttempts` 사유에는 LLM 응답 조각(근거 지표 이름, 금지 표현 등)이 섞이므로 로그에 넣지 않고 작업 오류 `details`로만 내보낸다.

## 고려한 대안
- 노드 안 for 문(트렌드 해석·1차 분석 방식): 사용자가 인사이트는 그래프 엣지로 되돌리는 쪽을 골랐다. 시도마다 노드 실행이 추적에 따로 남는다.
- 실패 사유를 넘기지 않고 같은 프롬프트로 다시 부름: 같은 실수를 되풀이할 가능성이 높다.
- 직전 응답 원문까지 넘김: 프롬프트가 길어지고, 틀린 문장을 고쳐 쓰는 쪽으로 끌린다. 사유로 충분하다고 보았다.
- 세 시도 중 한 번이라도 검사 실패가 있으면 `INSIGHT_VALIDATION_FAILED`: 마지막이 LLM 오류면 지금 LLM을 쓸 수 없는 상태라 `AI_UNAVAILABLE`이 운영자에게 더 정확하다.
- 스키마를 `Insight.model_json_schema()`에서 만듦: `title`·`minItems`·`anyOf` 등을 strict 규칙에 맞게 고치는 코드가 손으로 쓴 스키마보다 길다.

## 영향
- `app/graphs/insight.py`, `app/agents/insight.py`, `app/prompts/insight_retry.md`(새 파일), `app/settings.py` 주석
- TC-AI-007·014·019·020의 `@todo`를 지웠다.
- ADR-030의 미정 항목("판정과 어긋날 때 검사·재시도할지"): 지금 `judgement` 검사(target만)가 실패하면 다른 검사처럼 재시도로 이어진다. 항목별 판정 검사(TC-AI-021~027)는 다음 작업이다.
- 고칠 문서(Confluence, 사용자가 확인 후 반영): AI 서버 API 명세서 §6 오류 표에 "검사 실패와 LLM 오류가 섞이면 마지막 시도 기준"을, §11에 `failedAttempts` 원소의 `llm: …` 사유 형식을 적는다.

## 확인 필요
- AI 서버 API 명세서 §11: `checks`·`failedAttempts` 이름은 아직 제안이다.
- 실패 사유에 LLM 출력 문자열(지표 이름·문장 속 수치 등)이 이스케이프·길이 제한 없이 들어간다. 그래서 다음 시도의 `<이전 검사 실패 사유>` 태그가 깨질 수 있고, `details` 크기는 backend의 8KB 자르기(ADR-045)에 기댄다. ROC-96(입력 경계)에서 다룬다.
- 3번 모두 시간 초과일 때 `AI_UNAVAILABLE`(503) 대신 504 계열 코드를 쓸지(TC-AI-020 메모). 지금은 `AI_UNAVAILABLE`이다.
