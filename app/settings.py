"""실행 설정. 모델명·타임아웃은 코드가 아니라 환경 변수로 바꾼다(ai-agent-rules).

.env.example처럼 키만 있고 값이 빈 경우에도 기본값을 쓰도록 `or`로 읽는다.
"""

import os

# LiteLLM 모델 이름은 '공급자/모델' 형식이다.
INSIGHT_MODEL = os.getenv("INSIGHT_MODEL") or "openai/gpt-5-mini"
# 1차 분석 요소 분해 에이전트 모델(ROC-87)
IDEA_MODEL = os.getenv("IDEA_MODEL") or "openai/gpt-5-mini"
# LLM 호출 한 번의 시간 상한(초). 작업 전체 시간 상한·타임아웃 처리 정책은 ROC-97에서 정한다.
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS") or 60)
# 백엔드가 AI 서버를 부를 때 `Authorization: Bearer {값}`으로 보내는 서비스 토큰(ROC-193).
# 백엔드와 같은 값을 쓴다. 비우면 /ai/v1/ 검증을 하지 않는다. 로그·응답에 값을 남기지 않는다.
AI_SERVICE_TOKEN = (os.getenv("AI_SERVICE_TOKEN") or "").strip()
