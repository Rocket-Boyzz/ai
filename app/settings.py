"""실행 설정. 모델명·타임아웃은 코드가 아니라 환경 변수로 바꾼다(ai-agent-rules).

.env.example처럼 키만 있고 값이 빈 경우에도 기본값을 쓰도록 `or`로 읽는다.
"""

import os

# LiteLLM 모델 이름은 '공급자/모델' 형식이다.
INSIGHT_MODEL = os.getenv("INSIGHT_MODEL") or "openai/gpt-5-mini"
# 트렌드 해석 에이전트 모델(ROC-88)
# JSON 스키마 strict 구조화 출력을 지원하는 모델이어야 한다. 지원하지 않으면 400으로 작업이 FAILED(AI_UNAVAILABLE)가 된다.
TREND_MODEL = os.getenv("TREND_MODEL") or "openai/gpt-5-mini"
# 트렌드 해석 생각 정도(reasoning_effort: minimal·low·medium·high). 비우면 보내지 않아 모델 기본값을 쓴다.
TREND_REASONING_EFFORT = os.getenv("TREND_REASONING_EFFORT") or ""
# LLM 호출 한 번의 시간 상한(초). 작업 전체 시간 상한·타임아웃 처리 정책은 ROC-97에서 정한다.
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS") or 60)
