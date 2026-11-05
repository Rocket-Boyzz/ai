"""실행 설정. 모델명·타임아웃은 코드가 아니라 환경 변수로 바꾼다(ai-agent-rules).

.env.example처럼 키만 있고 값이 빈 경우에도 기본값을 쓰도록 `or`로 읽는다.
"""

import os

# LiteLLM 모델 이름은 '공급자/모델' 형식이다.
INSIGHT_MODEL = os.getenv("INSIGHT_MODEL") or "openai/gpt-5-mini"
# 1차 분석 요소 분해 에이전트 모델(ROC-87)
IDEA_MODEL = os.getenv("IDEA_MODEL") or "openai/gpt-5-mini"
# 트렌드 해석 에이전트 모델(ROC-88)
# JSON 스키마 strict 구조화 출력을 지원하는 모델이어야 한다. 지원하지 않으면 400으로 작업이 FAILED(AI_UNAVAILABLE)가 된다.
TREND_MODEL = os.getenv("TREND_MODEL") or "openai/gpt-5-mini"
# 트렌드 해석 생각 정도(reasoning_effort: minimal·low·medium·high). 기본 low(2026-11-04 실험: 해석 1건 평균 18초, 최대 41초).
# 한계: low는 요소 1개 입력에서 월 검색 수와 클릭 추이를 "전환"으로 엮는 해석이 남는다(검사 없음, validate.py 모듈 설명).
# 정확도 문제가 커지면 "none"으로 두어 모델 기본값을 쓰고 LLM_TIMEOUT_SECONDS를 120으로 늘린다(기본값은 호출 최대 54초).
TREND_REASONING_EFFORT = os.getenv("TREND_REASONING_EFFORT") or "low"
# 상품 설명 초안 에이전트 모델(ROC-89). JSON 스키마 strict 구조화 출력을 지원하는 모델이어야 한다.
INTRO_DRAFT_MODEL = os.getenv("INTRO_DRAFT_MODEL") or "openai/gpt-5-mini"
# 설명 초안의 부적절 내용 검사 모델(ROC-89). 같은 조건이다.
INTRO_CHECK_MODEL = os.getenv("INTRO_CHECK_MODEL") or "openai/gpt-5-mini"
# LLM 호출 한 번의 시간 상한(초). 작업 전체 상한은 따로 두지 않는다. 인사이트는 시간 초과를 일시 오류로 보고 최초 포함 3번까지 시도한다(ROC-97).
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS") or 60)
# 1차 분석이 멈춰 백엔드의 네이버 조회 결과를 기다리는 시간(초). 지나면 작업이 FAILED(WAIT_EXPIRED)다(제안 30분, 2026-11-04).
IDEA_WAIT_TTL_SECONDS = float(os.getenv("IDEA_WAIT_TTL_SECONDS") or 1800)
# 백엔드가 AI 서버를 부를 때 `Authorization: Bearer {값}`으로 보내는 서비스 토큰(ROC-193).
# 백엔드와 같은 값을 쓴다. 비우면 /ai/v1/ 검증을 하지 않는다. 로그·응답에 값을 남기지 않는다.
AI_SERVICE_TOKEN = (os.getenv("AI_SERVICE_TOKEN") or "").strip()
