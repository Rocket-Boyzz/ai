"""실행 설정. 모델명·타임아웃은 코드가 아니라 환경 변수로 바꾼다(ai-agent-rules).

.env.example처럼 키만 있고 값이 빈 경우에도 기본값을 쓰도록 `or`로 읽는다.
"""

import os

# LiteLLM 모델 이름은 '공급자/모델' 형식이다.
# 모든 LLM 기본 모델은 gpt-6-luna다(2026-11-05 사용자 결정). 요소 분해·트렌드 해석을 gpt-5-mini와 비교한 실험에서
# 정확도는 같거나 높고 더 싸서 정했다. 카테고리 분류(DECISION_MODEL)도 같은 모델이다(app/classification/decisions.py).
DEFAULT_LLM_MODEL = "openai/gpt-6-luna"
INSIGHT_MODEL = os.getenv("INSIGHT_MODEL") or DEFAULT_LLM_MODEL
# 1차 분석 요소 분해 에이전트 모델(ROC-87)
IDEA_MODEL = os.getenv("IDEA_MODEL") or DEFAULT_LLM_MODEL
# 트렌드 해석 에이전트 모델(ROC-88)
# JSON 스키마 strict 구조화 출력을 지원하는 모델이어야 한다. 지원하지 않으면 400으로 작업이 FAILED(AI_UNAVAILABLE)가 된다.
TREND_MODEL = os.getenv("TREND_MODEL") or DEFAULT_LLM_MODEL
# 트렌드 해석 생각 정도(reasoning_effort: minimal·low·medium·high). 기본 none: 보내지 않아 모델 기본값을 쓴다(2026-11-05 사용자 결정).
# 2026-11-05 실험(10사례×3번): gpt-6-luna 기본은 첫 시도 검사 통과 97%, 한 건 중앙값 27.7초·p90 35초.
# low는 11.3초로 빠르지만 첫 시도 통과 87%이고 합성어 순위를 틀리게 쓴 문장이 4번 나왔다(검사가 잡음).
TREND_REASONING_EFFORT = os.getenv("TREND_REASONING_EFFORT") or "none"
# 상품 설명 초안 에이전트 모델(ROC-89). JSON 스키마 strict 구조화 출력을 지원하는 모델이어야 한다.
INTRO_DRAFT_MODEL = os.getenv("INTRO_DRAFT_MODEL") or DEFAULT_LLM_MODEL
# 설명 초안의 부적절 내용 검사 모델(ROC-89). 같은 조건이다.
INTRO_CHECK_MODEL = os.getenv("INTRO_CHECK_MODEL") or DEFAULT_LLM_MODEL


# 테스트 환경용 스위치(ROC-243). LLM_MODE=mock이면 LLM·결정 모델을 부르지 않고 검증을 통과하는 고정 모양 응답을 쓴다.
# 외부 호출·비용 없이 backend 연동 흐름만 보려는 용도이고, 운영·dev 배포 설정에는 넣지 않는다. 기본(없음)은 실제 호출이다.
def is_llm_mock(mode: str | None) -> bool:
    return (mode or "").strip().lower() == "mock"


LLM_MOCK = is_llm_mock(os.getenv("LLM_MODE"))
# LLM 호출 한 번의 시간 상한(초). 작업 전체 상한은 따로 두지 않는다. 인사이트는 시간 초과를 일시 오류로 보고 최초 포함 3번까지 시도한다(ROC-97).
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS") or 60)
# 1차 분석이 멈춰 백엔드의 네이버 조회 결과를 기다리는 시간(초). 지나면 작업이 FAILED(WAIT_EXPIRED)다(제안 30분, 2026-11-04).
IDEA_WAIT_TTL_SECONDS = float(os.getenv("IDEA_WAIT_TTL_SECONDS") or 1800)
# 백엔드가 AI 서버를 부를 때 `Authorization: Bearer {값}`으로 보내는 서비스 토큰(ROC-193).
# 백엔드와 같은 값을 쓴다. 비우면 /ai/v1/ 검증을 하지 않는다. 로그·응답에 값을 남기지 않는다.
AI_SERVICE_TOKEN = (os.getenv("AI_SERVICE_TOKEN") or "").strip()
# 월 예산 상한(USD, ROC-77, 2026-11-09 사용자 결정 $20). 한국 시간 기준 이번 달 누적 LLM 비용이 이 값 이상이면
# 새 생성 요청(1차 분석·트렌드 이어 가기·설명 초안·인사이트)을 503 AI_BUDGET_EXCEEDED로 거절한다. 0이면 거절하지 않는다.
AI_MONTHLY_BUDGET_USD = float(os.getenv("AI_MONTHLY_BUDGET_USD") or 20)
# 달별 누적 비용을 적는 파일(ROC-77, 2026-11-09 사용자 결정: 파일). 서버를 다시 켜도 이어 센다.
# 컨테이너에서는 볼륨에 두어야 유지된다.
AI_BUDGET_FILE = os.getenv("AI_BUDGET_FILE") or "var/ai_budget.json"

# 금지 표현 LLM 판정(ROC-253, ai ADR 2026-11-10-banned-phrase-rule-and-llm-warn). 규칙 검사를 통과해 나가는 최종 출력을 한 번 더
# 문장 뜻으로 본다. 경고(기록)만 하고 출력·작업 상태·재시도는 바꾸지 않는다(2026-11-10 사용자 결정).
# BANNED_JUDGE_MODE: warn(기본)이면 판정해 로그·실행 추적·메트릭에 기록하고, off면 판정을 부르지 않는다.
# 그 밖의 값은 off로 보고 기동 때 경고 로그를 남긴다(잘못 적은 값이 비용을 쓰게 두지 않는다).
BANNED_JUDGE_MODES = ("warn", "off")


def banned_judge_mode(raw: str | None) -> str:
    value = (raw or "").strip().lower()
    if not value:
        return "warn"
    return value if value in BANNED_JUDGE_MODES else "off"


BANNED_JUDGE_MODE_RAW = (os.getenv("BANNED_JUDGE_MODE") or "").strip()
BANNED_JUDGE_MODE = banned_judge_mode(BANNED_JUDGE_MODE_RAW)
BANNED_JUDGE_MODE_INVALID = BANNED_JUDGE_MODE_RAW.lower() not in (
    "",
    *BANNED_JUDGE_MODES,
)
BANNED_JUDGE_MODEL = os.getenv("BANNED_JUDGE_MODEL") or DEFAULT_LLM_MODEL
# 판정 호출 한 번의 시간 상한(초), 종류별(2026-11-10 사용자 결정). 넘으면 건너뛰고 규칙 결과만으로 진행한다. 판정은 작업 결과를 막지 않아야 하고
# 작업 시간에 그대로 더해지므로 상한을 길게 잡지 않았다. 건너뛴 비율이 높으면 값을 올릴지 본다(ai_banned_judge_total{result="skipped"}).
# 2026-11-10 측정(docs/eval/judge-2026-11-10.json의 calls 중 출력 1건 판정, 문장 여러 개를 한 번에 보낸 호출)
# - 인사이트 390건: 중앙값 8.25초, 95% 13.0초, 최대 23.6초. 15초를 넘은 것이 2.6%(10건)라 15초로 둔다.
# - 트렌드 45건(출력 15개를 3번씩): 중앙값 12.2초, 95% 18.3초, 최대 20.5초. 15초면 약 18%(8건)가 잘려 25초로 둔다.
# 측정은 동시 5건으로 돌렸다.
BANNED_JUDGE_INSIGHT_TIMEOUT_SECONDS = float(
    os.getenv("BANNED_JUDGE_INSIGHT_TIMEOUT_SECONDS") or 15
)
BANNED_JUDGE_TREND_TIMEOUT_SECONDS = float(
    os.getenv("BANNED_JUDGE_TREND_TIMEOUT_SECONDS") or 25
)

# 대표 이미지 생성(ROC-302, ai ADR 2026-11-12-product-image-generation). 이미지 모델은 OpenAI Images API를 직접 부른다(LiteLLM을 거치지 않는다).
# 공급자 접두어 없는 모델 이름이다. 기본은 gpt-image-2.5-flare다(2026-11-13 ROC-322, ai ADR 2026-11-13-image-model-flare-and-realistic-prompt).
# 이전 기본 gpt-image-2는 OpenAI 모델 페이지에서 Deprecated이고 토큰 단가는 같다.
IMAGE_MODEL = os.getenv("IMAGE_MODEL") or "gpt-image-2.5-flare"
# 이미지 생성 호출 한 번의 시간 상한(초). 넘으면 작업이 FAILED(IMAGE_GENERATION_FAILED)다. 이미지 생성은 30~90초가 걸려 LLM 상한(LLM_TIMEOUT_SECONDS)과 따로 둔다.
IMAGE_TIMEOUT_SECONDS = float(os.getenv("IMAGE_TIMEOUT_SECONDS") or 180)
# 끝난 이미지 작업의 결과 보관 시간(초). 지나면 result의 이미지를 지우고 작업을 FAILED(RESULT_EXPIRED)로 바꾼다(작업은 프로세스 메모리에 쌓이므로).
IMAGE_RESULT_TTL_SECONDS = float(os.getenv("IMAGE_RESULT_TTL_SECONDS") or 900)
# 이미지 1장 생성 비용(USD). 이미지 모델은 LiteLLM 가격표로 셀 수 없어 설정 단가로 월 예산·작업 사용량에 더한다. 실측(ROC-322, 1024×1024 기본 quality, 배경 참고 이미지 1장) 1회 약 $0.018~0.025이고 기본값 0.05는 그보다 넉넉한 보수적 추정이다.
IMAGE_COST_USD = float(os.getenv("IMAGE_COST_USD") or 0.05)
