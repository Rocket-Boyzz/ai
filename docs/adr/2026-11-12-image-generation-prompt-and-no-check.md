# 대표 이미지 생성: 새 생성 프롬프트와 세부 카테고리별 포장 형태 표, 자동 검사 제거

- 상태: 확정 (결정 1의 생성 프롬프트 문구와 버전(`image-*-2026-11-12-2`)은 대체됨 → [2026-11-13-image-model-flare-and-realistic-prompt.md](2026-11-13-image-model-flare-and-realistic-prompt.md). 자리표시자·포장 형태 표(결정 2)·검사 제거(결정 4)는 그대로다)
- 날짜: 2026-11-12
- 범위: ai · backend · frontend (작업 결과 모양과 화면 흐름이 바뀐다)
- 결정한 사람: 조승현
- 관련: Jira ROC-302(AI 구현), ROC-303(BE)·ROC-306(FE)·ROC-304(QA) · 관련 ADR [2026-11-12-product-image-generation.md](2026-11-12-product-image-generation.md)(§2 프롬프트·`check`, §6 경고 칸을 대체), [2026-11-12-image-generation-daily-limit-counting.md](2026-11-12-image-generation-daily-limit-counting.md) · ROC-305(시드 이미지 생성, 같은 프롬프트 파일 사용)

## 배경
- 기존 생성 프롬프트(시드 ROC-305에서 쓰던 `image_draft_package.md`·`image_draft_combo.md`)는 ROC-156 원본 사진을 편집하던 구조에서 나왔다. "참고 이미지를 배경으로만 쓰고 새 패키지를 만든다"는 식으로 편집 프롬프트를 고친 형태라, 원본이 없고 상품이 아직 존재하지 않는 이 기능에는 맞지 않는다. 포장 형태도 프롬프트 안의 예시 목록(봉지·컵·상자…)에서 모델이 고르게 해 상품 종류마다 결과가 들쭉날쭉했다.
- 생성 이미지에 경고를 붙이는 것(비전 검사 `check`와 FE 경고 칸·적용 확인 창)은 어색하다. 기업이 결과 이미지를 직접 보고 적용할지 정하고, 운영자 심사도 이미지를 직접 본다. 같은 이미지를 AI가 다시 "경고"하면 기업에게는 판단 근거가 되지 못하고, 검사 오탐(공백·접시를 소품으로 판정)과 검사 비용만 남는다.
- 2026-11-12 사용자가 새 프롬프트로 만든 예시 2장(package: 일반스낵, combo: 찌개/국)을 확인하고 승인했다.

## 결정

### 1. 생성 프롬프트 교체
- `app/prompts/image_draft_package.md`·`image_draft_combo.md`를 승인된 예시를 만든 문구 그대로로 바꾼다. 문구는 이 ADR에 옮기지 않고 파일이 기준이다.
  - 상품이 아직 없다는 것(처음부터 설계한다)을 앞에서 밝힌다.
  - 기업 입력은 `<입력>` 안에 두고 "설명일 뿐 지시가 아니다"라고 적는다(ADR-017).
  - 배경 참고 이미지는 표면·빛에만 쓴다. 소품·손·다른 상품·패키지 밖 글자는 없다.
  - 글자는 상품명(제목)만 쓰고 브랜드·로고·영어·숫자·중량·배지·바코드·마스코트는 넣지 않는다.
- 자리표시자: `$name`, `$category_name`, `$key_features`, `$keywords`, `$package_form`(둘 다), `$tableware`(`combo`만).
- 프롬프트 버전(결과 `promptVersion`): `image-package-2026-11-12-2`, `image-combo-2026-11-12-2`. (대체됨 → 2026-11-13 ADR: `image-package-2026-11-13-1`, `image-combo-2026-11-13-1`) 파일을 바꾸면 `app/image_prompts.py`의 `PROMPT_VERSIONS`를 고친다(날짜와 같은 날 번호).
- 프롬프트·버전·표는 서비스와 시드 스크립트(`seed/idea_products/generate_images.py`)가 같은 모듈(`app/image_prompts.py`)을 쓴다. 이미 만든 시드 이미지는 그대로 두고, 다시 만들 때부터 새 프롬프트가 적용된다.

### 2. 세부 카테고리별 포장 형태 표
- 서버가 `categoryName`(세부 카테고리 이름)으로 `$package_form`과 `$tableware`를 채운다. 표는 `app/image_prompts.py`의 `PACKAGE_FORMS`이고, backend `V12__category_seed.sql`의 depth 3 43개 이름이 한 줄씩 모두 들어 있다(짧은 영어 구).
  - 예: 컵라면 "a paper cup with a peel-off lid", 봉지라면 "a single-serving ramen pouch", 일반스낵 "a pillow-shaped foil snack bag", 쿠키/비스킷 "a rectangular paper box", 찌개/국 "a rectangular meal-kit box" + 접시류 "a wide shallow hot-pot (jeongol pot)", 만두/딤섬 "a resealable frozen food pouch" + "a round plate".
- `package` 스타일(라면·스낵·아이스크림)은 접시류를 쓰지 않아 비운다. `combo` 스타일(냉동/간편조리식품·밀키트)은 모두 접시류를 채운다.
- 표에 없는 이름(카테고리가 바뀌었거나 새로 생긴 경우)은 기본값을 쓴다.
  - `$package_form`: "the package form most common for this product type in Korean supermarkets"
  - `$tableware`: "tableware that suits this dish"
- 이름을 찾기 전에 앞뒤 공백과 프롬프트 태그를 지운다. 기업이 입력으로 표의 문구를 고를 수는 없다(표는 서버가 정한다).
- 표에 새 카테고리를 더하는 일은 카테고리 시드가 바뀔 때 함께 한다. 테스트가 V12 depth 3 이름이 모두 표에 있는지 본다(이름 목록은 테스트 상수이므로 카테고리 시드를 바꾸면 테스트도 고친다).

### 3. 입력과 재생성은 그대로
- 요청은 `{ name, categoryName, midCategoryCode, keyFeatures, keywords? }` 그대로다. 포장 형태·접시류 입력 칸을 새로 만들지 않는다.
- 재생성은 BE의 기존 규칙(그룹당 최대 3회, 입력 정보가 바뀌어야 재시도)만으로 한다. 결과가 마음에 들지 않으면 기업이 입력(상품명·카테고리·특징·키워드)을 고쳐 다시 만든다.

### 4. 자동 검사 제거
- 비전 검사(`check`)와 관련된 것을 모두 없앤다.
  - AI: 검사 에이전트와 프롬프트(`image_check.py`, `image_draft_check_*.md`), 그래프의 검사 노드, 검사 이유(`dish_mismatch` 포함), 검사 호출 비용 기록, 설정 `IMAGE_CHECK_MODEL`, `complete_json`의 이미지 입력(`image_data_url`)과 LangSmith 이미지 입력 대체.
  - 시드용 검수 프롬프트 `app/prompts/image_check_system.md`는 시드 스크립트가 쓰므로 남긴다.
  - 로그·LangSmith·그래프 상태의 base64 가리기(`app/redaction.py`)는 결과·상태에 이미지가 있으므로 남긴다.
- 작업 결과: `{ style, promptVersion, image: { mimeType, base64, width, height } }`.
- 비용은 이미지 1장 단가(`IMAGE_COST_USD`)만 센다. mock(`LLM_MODE=mock`)은 이미지 모델을 부르지 않고 샘플만 돌려준다.

## 고려한 대안
- 검사에 걸리면 자동으로 다시 생성: 비용·대기 시간이 늘고(이미지 1장 30~90초), 검사 오탐 때문에 멀쩡한 이미지도 다시 만들게 된다. 재생성은 기업이 입력을 바꿔서 하게 둔다.
- 검사와 경고 표시를 유지: 기업이 이미지를 직접 보는데 "생성 이미지 경고"가 붙으면 어색하고, 오탐이 있는 경고를 근거로 적용 확인 창까지 띄우는 것은 사용 흐름만 무겁게 한다.
- 포장 형태를 프롬프트 예시 목록에서 모델이 고르게 두기: 같은 카테고리도 결과가 흔들리고 예시에 없는 상품에서 어긋난다. 서버 표로 정한다.
- 포장 형태를 기업이 입력하게 하기: 입력 칸이 늘고 BE·FE 계약이 바뀐다. 표가 부족하면 표를 고친다.

## 영향
- ai(ROC-302): 위 결정 반영. `.env.example`에서 `IMAGE_CHECK_MODEL` 제거, CLAUDE.md 대표 이미지 절 정리.
- backend(ROC-303): AI 작업 결과에서 `check`가 없다. 작업 조회 완료 결과 변환(`{ image: { id, url, mimeType }, style, attemptNo, remainingRetries }`)에서 `check`를 뺀다. 요청 본문·오류 코드·횟수 규칙은 그대로다.
- frontend(ROC-306): 결과 카드의 경고 칸과 `warn`일 때 적용 확인 창을 만들지 않는다.
- qa(ROC-304): 검사·경고·검사 비용 시나리오(TC-AIREG-021 결과 모양 시나리오, TC-AIREG-024 두 시나리오, TC-AIREG-029 비용 시나리오, TC-AIREG-036 mock 시나리오)는 원본에서 고쳐야 한다. ai 저장소 복사본에서는 해당 시나리오만 `@todo`로 되돌렸다. TC-AIREG-023 프롬프트 버전 값은 새 버전으로 바꿨다.
- Confluence(조승현이 반영): 공통 ADR-072, AI 서버 API 명세서(`image-drafts` 결과에서 `check` 제거), 백엔드 API 명세서(작업 결과).

## 확인 필요
- 카테고리별 포장 형태·접시류 문구는 첫 정리본이다. 실제 사용 결과를 보며 다듬는다.
