# 대표 이미지 생성: 상품 정보로만 카테고리별 스타일 1장 생성, 재시도 2회(입력이 바뀔 때만), 올린 사진은 AI 처리 없이 운영자가 확인, 적용하지 않은 생성 이미지 정리

- 상태: 확정 (§3 기업 하루 상한을 세는 방식은 대체됨 → [2026-11-12-image-generation-daily-limit-counting.md](2026-11-12-image-generation-daily-limit-counting.md) · §2 생성 프롬프트와 자동 검사(`check`)·§6 경고 칸은 대체됨 → [2026-11-12-image-generation-prompt-and-no-check.md](2026-11-12-image-generation-prompt-and-no-check.md) · 이미지 모델(`gpt-image-2`)과 생성 프롬프트 문구·버전은 다시 대체됨 → [2026-11-13-image-model-flare-and-realistic-prompt.md](2026-11-13-image-model-flare-and-realistic-prompt.md))
- 날짜: 2026-11-12
- 범위: ai · backend · frontend (흐름·API 계약)
- 결정한 사람: 조승현
- 관련: Jira ROC-300(이 작업), 후속 ROC-302(AI)·ROC-303(BE)·ROC-306(FE)·ROC-304(QA) · Confluence 공통 ADR-072(ADR 2026-11-12 하위 페이지), 요구사항정의서 FR-020, MVP정의서 Should, 화면 흐름도 SCR-019, 백엔드 API 명세서 §6(이미지 업로드)·§12(작업 조회), AI 서버 API 명세서 §7(작업 조회) · 공통 ADR-007(AI 결과 DB 저장 안 함)·ADR-013(202 + 작업 조회)·ADR-020(이미지 저장) · backend ADR `2026-10-29-product-image-upload.md`, `2026-11-04-intro-draft.md` · ai ADR `2026-11-05-intro-draft.md` · ROC-156(기존 상품 이미지 전처리 프롬프트), ROC-77(AI 월 예산)

## 배경
FR-020은 "이미지 생성 도구로 대표 이미지 1장을 생성하고, 기업이 확인·선택한 이미지를 상품 초안에 연결한다"이고, MVP정의서는 이를 Should로 두며 "실제 브랜드명·로고 없이 생성하고 기업 확인 후 적용"을 조건으로 적었다. 백엔드·AI 서버 API 명세서는 이 기능을 범위 밖으로 두어 요청·응답, 저장, 횟수 제한, 정리 규칙이 없다. `productImage.imageType`도 `upload`·`internal`뿐이다(주석: "AI 생성 이미지는 Should 구현 시 추가").

2026-11-12 사용자가 정한 것:
- 기업이 할 수 있는 것은 두 가지다. 사진을 올리거나, 상품 정보로 AI 이미지를 만든다.
- AI 이미지는 상품 정보(상품명·카테고리·특징·키워드)로만 만든다. 결과는 카테고리(중분류)로 정해진 스타일 1장이다.
  - 처음에는 3장(패키지만·음식만·음식+패키지)을 보여 주기로 했다. 비용이 3배이고 음식만 구도가 조리하지 않는 상품에 맞지 않아 1장으로 바꿨다.
  - 사진을 참고해 다시 그리기와 사진 배경만 바꾸기도 검토했다. 버튼이 상황마다 달라지고 기업 사진이 외부 AI로 나가게 되어 빼기로 했다.
- 처음 생성 뒤 재시도는 2회까지다. 기업 입력 정보가 바뀌지 않으면 재시도할 수 없다.
- 기업이 올린 사진은 AI가 처리하지도, 검사하지도 않는다. 그대로 진열 요청으로 보내고 운영자가 심사에서 직접 확인한다(지금과 같다).
- 기업이 적용하지 않은 생성 이미지는 정리(삭제)한다.

이 결정을 BE·AI·FE가 같은 계약으로 구현할 수 있게 구체적으로 정한다.

## 결정

### 1. 흐름: 설명 초안과 같은 비동기 작업
1. FE → BE `POST /api/v1/product-image-generations`(기업만). BE가 입력·횟수·입력 변경·하루 상한을 검사한다(§3).
2. BE → AI `POST /ai/v1/image-drafts` → 202 `{ jobId, type: "image_draft", status }`. BE는 설명 초안과 같은 보관소(`AiJobStore`)에 작업을 넣고 202 `{ jobId, type: "image_draft", status, statusUrl: "/api/v1/ai-jobs/{jobId}", attemptNo, remainingRetries }`를 돌려준다.
3. FE → BE `GET /api/v1/ai-jobs/{jobId}`로 조회한다(2초 간격). BE가 AI에서 `COMPLETED`를 처음 받으면 그 자리에서 다음을 한다.
   - `result.image.base64`를 풀어 형식을 내용으로 다시 검사한다(`ImageFormat`, 업로드와 같은 규칙).
   - 저장소에 `product-images/{imageId}.webp`로 올린다.
   - `productImage`(`imageType = generated`, `companyId` = 요청 기업)를 저장하고 생성 기록(§4)을 완료로 바꾼다.
   - 작업 결과를 `{ image: { id, url, mimeType }, style, attemptNo, remainingRetries }`로 바꿔 보관한다. **base64는 FE에 보내지 않고 BE 보관소에도 남기지 않는다.**
   - 저장에 실패하면 작업을 `FAILED`(`UPLOAD_FAILED`)로 보이고, 실패한 시도이므로 횟수에 넣지 않는다(§3).
4. 적용: 기업이 결과의 `image.id`를 수정본 저장(`mainProductImageId`)에 넣는다. 새 "적용" API는 만들지 않는다. 생성 이미지는 `companyId`가 요청 기업이라 기존 소유 검사를 그대로 통과한다.
5. 기업이 올린 사진(`imageType = upload`)은 이 흐름과 관계없다. 지금처럼 업로드 → 수정본 저장 → 진열 요청 → 운영자 심사로 가고, AI 처리·검사를 하지 않는다.

### 2. AI 서버 `POST /ai/v1/image-drafts`
요청(camelCase):

| 필드 | 필수 | 규칙 |
|---|---|---|
| `name` | 필수 | 상품명. 패키지 제목으로 그대로 쓴다 |
| `categoryName` | 필수 | 세부 카테고리(depth 3) 이름 |
| `midCategoryCode` | 필수 | 중분류(depth 2)의 네이버 카테고리 코드. 스타일을 정한다 |
| `keyFeatures` | 필수 | 기업이 쓴 특징(문자열) |
| `keywords` | 선택 | 문자열 목록, 10개 이하 |

- 보완(2026-11-12, ROC-302): AI 서버는 입력 크기·형식 상한을 검사하고 넘으면 400 `INVALID_INPUT`으로 돌려준다(앞뒤 공백을 뺀 길이). 설명 초안과 같은 상한이다. 결정 변경이 아니라 구현 기준의 보완이다.
  - `name` 50자, `categoryName` 50자, `keyFeatures` 500자, `keywords` 10개 × 키워드당 20자
  - `midCategoryCode`는 숫자 8~10자리(네이버 카테고리 코드). 숫자로 와도 문자열로 본다

- 가격·용량(`unitLabel`·`totalAmount`)·설명은 받지 않는다. 이미지에 숫자를 넣지 않기 위해서다(ROC-156에서 모델이 중량·칼로리 숫자를 틀리게 그린 문제).
- 이미지 입력은 받지 않는다. AI 서버는 저장소·DB·외부 URL에 접근하지 않는다(데이터 경계).
- 스타일(중분류 코드 → 구도). 표에 없는 코드는 `package`.

| 중분류 | 코드 | 스타일 |
|---|---|---|
| 라면/면류 | 50013960 | `package`: 브랜드 없는 패키지만 |
| 스낵/과자 | 50022619 | `package` |
| 아이스크림/빙수 | 50023159 | `package` |
| 밀키트 | 50014240 | `combo`: 조리된 음식 앞 + 패키지 뒤 왼쪽 |
| 냉동/간편조리식품 | 50000026 | `combo` |

- 화면 규칙(ROC-156 프롬프트 package-v2.3·combo-v2.3의 규칙을 옮긴다) (대체됨 → 새 ADR) 생성 프롬프트 문구·버전(`image-package-2026-11-12-2`·`image-combo-2026-11-12-2`)과 세부 카테고리별 포장 형태 표는 새 ADR 결정 1·2를 따른다(문구·버전은 이후 [2026-11-13 ADR](2026-11-13-image-model-flare-and-realistic-prompt.md)로 한 번 더 바뀌었다). 아래 항목은 그 프롬프트에도 그대로 들어 있다.
  - 회색 콘크리트 배경, 소품 없음, 정사각 1024×1024
  - 실제 브랜드명·로고·상표 없음(MVP정의서 조건)
  - 패키지 제목 = `name`, 숫자(중량·칼로리 등) 없음
  - 마스코트가 필요하면 다른 캐릭터로 새로 그리고, 원래 없으면 넣지 않는다
  - 모델은 `gpt-image-2`(ROC-156과 같다) (대체됨 → [2026-11-13 ADR](2026-11-13-image-model-flare-and-realistic-prompt.md) 모델은 `gpt-image-2.5-flare`)
- 결과(`GET /ai/v1/jobs/{jobId}`의 `result`). (대체됨 → 새 ADR) `check`는 없앴다. 결과는 `{ style, promptVersion, image }`다:
  ```json
  {
    "style": "package",
    "promptVersion": "image-package-2026-11-12-2",
    "image": { "mimeType": "image/webp", "base64": "...", "width": 1024, "height": 1024 }
  }
  ```
  - `promptVersion`은 예시 값이다. 현재는 `image-package-2026-11-13-1`·`image-combo-2026-11-13-1`이다([2026-11-13 ADR](2026-11-13-image-model-flare-and-realistic-prompt.md)).
  - 이미지는 WebP(품질 90)로 바꿔 보낸다. PNG(1.5~2MB)를 base64로 보내면 작업 응답이 너무 커진다.
  - (대체됨 → 새 ADR) `check`(비전 LLM 판정 `pass`·`warn`·`unchecked`, 이유 `brand_trace`·`extra_text`·`title_mismatch`·`props`·`dish_mismatch`)는 없앴다. 생성 이미지는 자동으로 검사하지 않고, 기업이 직접 보고 적용하며 운영자 심사가 마지막으로 거른다.
- 시간 상한: 이미지 생성 호출은 `IMAGE_TIMEOUT_SECONDS`(기본 180초)를 넘으면 작업을 `FAILED`(`IMAGE_GENERATION_FAILED`)로 끝낸다. LLM 호출 상한(`LLM_TIMEOUT_SECONDS`, 60초)과 따로 둔다. 이미지 생성은 30~90초가 걸린다.
- 결과 보관: 이 작업의 결과 이미지는 끝난 뒤 15분만 보관한다(`IMAGE_RESULT_TTL_SECONDS`, 기본 900). 지나면 `result`의 이미지를 지우고 작업을 `FAILED`(`RESULT_EXPIRED`)로 바꾼다.
  - 이유: AI 작업은 프로세스 메모리에만 있고 끝난 작업을 지우지 않는다. 이미지 base64가 쌓이면 메모리가 커진다.
  - 정상 흐름에서는 FE가 2초마다 조회하므로, 끝나고 몇 초 안에 BE가 가져간다.
- 오류
  - 필수 누락: 400 `REQUIRED_FIELD_MISSING`(`details.fields`)
  - 예산 초과: 503 `AI_BUDGET_EXCEEDED`(접수 때)
  - 생성 호출 실패·시간 초과: 작업 `FAILED` + `IMAGE_GENERATION_FAILED`
- 예산: 생성 비용을 작업 사용량과 월 누적에 더한다((대체됨 → 새 ADR) 검사 호출이 없어 검사 비용은 없다). 가격표에 없는 이미지 모델은 설정 단가(`IMAGE_COST_USD`, 기본 0.05)로 센다. 1회 약 $0.04~0.05다. (대체됨 → [2026-11-13 ADR](2026-11-13-image-model-flare-and-realistic-prompt.md) 모델 변경 뒤 실측은 1장 약 $0.018~0.025이고 기본값 0.05는 보수적 추정으로 둔다)
- 추적: LangSmith·로그에 base64를 남기지 않는다(길이·형식만).
- mock(`LLM_MODE=mock`, QA 환경 전용): 이미지 모델을 부르지 않는다. 스타일별 고정 샘플 WebP(`package`·`combo`)를 돌려준다. 샘플 파일은 저장소에 넣어 둔다.

### 3. 백엔드 `POST /api/v1/product-image-generations`
요청:

| 필드 | 필수 | 규칙 |
|---|---|---|
| `generationGroupId` | 필수 | uuid. 상품 페이지 작성 한 번을 묶는 값. FE가 만든다 |
| `name` | 필수 | 수정본 저장과 같은 규칙 |
| `categoryId` | 필수 | 존재하는 세부 카테고리(depth 3) |
| `keyFeatures` | 필수 | 수정본 저장과 같은 규칙 |
| `keywords` | 선택 | 수정본 저장과 같은 정리 규칙, 10개 이하 |

- **횟수를 세는 단위 = 생성 그룹**(`generationGroupId`).
  - 등록 건(`productDraft`) 단위로 세지 않는 이유: 수정본 저장에는 대표 이미지가 필수라, 처음 생성할 때는 등록 건이 아직 없다.
  - FE는 SCR-019(상품 정보 입력)를 처음 열 때 uuid를 만들어 작성 상태와 함께 보관하고, 임시 저장 뒤에도 같은 값을 쓴다.
- **그룹당 최대 3회**(처음 1회 + 재시도 2회).
  - `failed`가 아닌 시도만 센다. 생성 실패는 기업 잘못이 아니므로 횟수를 돌려준다.
  - `requested`인 채로 10분이 지난 시도도 실패로 본다(아래 "끝나지 않은 시도").
- **입력이 바뀌어야 재시도**: 입력 지문 = 아래 값을 정규화한 JSON의 SHA-256.
  - `name`·`keyFeatures`: 앞뒤 공백 제거, 안쪽 연속 공백은 하나로
  - `categoryId`
  - `keywords`: 정리(공백 제거·빈 값 제거) 후 정렬
  - 그룹의 마지막 **완료된** 시도와 지문이 같으면 거절한다. 실패한 시도와는 비교하지 않는다(같은 입력으로 다시 시도 가능).
- **기업 하루 상한 20회**(설정 `rocket.image-generation.daily-limit-per-company`, 한국 시간 기준 하루). 새 그룹을 만들어 횟수를 우회하는 것을 막는 안전장치다(20회 ≈ $1).
  - (대체됨) 하루 상한은 실패·끝나지 않은 시도도 포함해 접수된 요청을 모두 센다. 아래 "실패로 본다"는 그룹 3회에만 적용한다 → [2026-11-12-image-generation-daily-limit-counting.md](2026-11-12-image-generation-daily-limit-counting.md)
- **끝나지 않은 시도**: BE는 FE가 작업을 조회할 때만 결과를 확인한다. 그래서 다음 경우에는 생성 기록이 `requested`로 남는다.
  - 요청 직후 창을 닫음
  - 생성 중 BE·AI 서버가 재시작됨
  - `requested`로 10분(AI 생성 상한 180초 + 여유)이 지난 기록은 실패로 본다. 횟수에 넣지 않고, 진행 중 검사(아래 7)에서도 빼고, 처리할 때 `failed`로 바꾼다.
  - 그 뒤에 조회가 와서 `COMPLETED`가 확인되면 정상대로 저장하고 `completed`로 바꾼다.
- 검사 순서(앞에서 걸린 하나만 응답):
  1. 입력 400: 설명 초안과 같은 규칙·코드(`REQUIRED_FIELD_MISSING`, `INVALID_INPUT`, `TOO_MANY_KEYWORDS`). `generationGroupId`가 uuid가 아니면 400 `INVALID_INPUT`.
  2. 그룹 3회 소진: 409 `IMAGE_GENERATION_LIMIT`, `details: { maxAttempts: 3 }`
  3. 입력 그대로: 409 `IMAGE_INPUT_UNCHANGED`
  4. 하루 상한: 429 `IMAGE_GENERATION_DAILY_LIMIT`, `details: { limit: 20 }`
  5. 같은 그룹에 진행 중(10분 안의 `requested`) 시도가 있음: 409 `IMAGE_GENERATION_IN_PROGRESS`. 두 번 눌러 횟수를 두 번 쓰는 것을 막는다.
  6. 보관소 자리 없음: 503 `AI_UNAVAILABLE`. 이후 AI 접수 오류는 설명 초안과 같이 그대로 전달한다.
- 202 응답: `{ jobId, type: "image_draft", status, statusUrl, attemptNo, remainingRetries }`.
- 작업 조회 완료 결과: `{ image: { id, url, mimeType }, style, attemptNo, remainingRetries }`. ((대체됨 → 새 ADR) `check` 제거)

### 4. 저장
- `productImage.imageType`에 `generated`를 더한다(Flyway). `companyId`는 요청 기업이다.
- 생성 기록 표 `productImageGeneration`(새 표):

| 컬럼 | 형식 | 설명 |
|---|---|---|
| `id` | uuid | |
| `companyId` | uuid not null | 요청 기업 |
| `generationGroupId` | uuid not null | 생성 그룹 |
| `inputHash` | text not null | 입력 지문 |
| `aiJobId` | text not null | AI 작업 ID |
| `status` | text | `requested` / `completed` / `failed` |
| `productImageId` | uuid null | 생성된 이미지 (FK productImage, 삭제 시 null) |
| `createdAt`, `completedAt` | timestamptz | |

  - 인덱스: (`generationGroupId`, `createdAt`), (`companyId`, `createdAt`).
  - 이 표는 AI가 만든 글·판정을 저장하지 않는다. 요청 사실(횟수·입력 지문)과 저장된 파일 연결만 둔다.
  - 이미지 파일은 기업이 쓰는 자산으로 업로드 이미지와 같이 저장한다. 그래서 ADR-007(AI 결과를 DB에 저장하지 않음)과 부딪히지 않는다고 본다.

### 5. 정리
- 1시간마다 도는 정리 작업이 아래 조건을 모두 만족하는 이미지를 저장소에서 지우고 행을 지운다.
  - `imageType = generated`
  - 만든 지 24시간이 지남
  - 어떤 `productRevision.mainProductImageId`·`product.mainProductImageId`도 가리키지 않음
- 새로 생성할 때 이전 생성 이미지를 바로 지우지 않는다. 기업이 앞 결과로 돌아갈 수 있게 24시간 둔다(BE 작업 보관 24시간과 같다).
- 한 번이라도 수정본에 쓰인 생성 이미지는 지우지 않는다(수정본은 고치지 않는 기록이다).
- 저장소 삭제가 실패하면 행을 남기고 다음 실행 때 다시 시도한다(ERROR 로그).
- 업로드 이미지는 이 정리의 대상이 아니다(지금 동작 그대로).

### 6. FE(SCR-019)
- 대표 이미지 영역에 "사진 올리기"와 "AI로 만들기" 두 버튼만 둔다. 상황에 따라 버튼을 바꾸지 않는다.
  - "AI로 만들기"는 사진이 있든 없든 상품 정보로만 새로 만든다. 적용하면 지금 대표 이미지를 바꾼다.
  - 버튼 안내: "상품 정보(상품명·카테고리·특징·키워드)로 대표 이미지를 만듭니다."
  - 필수값(상품명·카테고리·특징)이 비어 있으면 "AI로 만들기"를 막는다.
- 결과 카드: 이미지, "적용", "다시 만들기(남은 횟수)". (대체됨 → 새 ADR) 경고 칸은 없앴다. 생성 중에는 진행 표시(설명 초안과 같은 방식)를 보인다.
- 마지막으로 생성한 때의 입력(상품명·카테고리·특징·키워드)과 지금 입력이 같으면 "다시 만들기"를 막고 "입력을 바꾸면 다시 만들 수 있습니다"라고 안내한다. 최종 판단은 BE가 한다(409 `IMAGE_INPUT_UNCHANGED`).
- (대체됨 → 새 ADR) `check.result = warn`이면 경고 칸에 이유를 보이고 적용할 때 한 번 더 확인을 받던 규칙은 없앴다. 적용 확인 창도 없다.

## 고려한 대안
- 3장(패키지만·음식만·음식+패키지)을 보여 주고 고르기: 비용이 3배이고, 음식만 구도는 과자·아이스크림처럼 조리하지 않는 상품에 맞지 않다(사용자 결정으로 1장).
- 올린 사진을 참고해 다시 그리기(다듬기): 기업의 실제 패키지를 모델이 다시 그려 글자·디자인이 바뀔 수 있다.
- 올린 사진의 배경만 서비스 배경으로 바꾸기
  - 사진이 있을 때만 다른 동작이 되어 버튼·안내가 상황마다 달라진다.
  - 기업 사진이 외부 AI로 나간다.
  - 상품 글자를 그대로 지키는 방법이 검증되지 않았다.
- 올린 사진을 AI로 브랜드·로고 검사(업로드 직후 또는 진열 요청 때)
  - 사진이 외부 AI로 나가고, 진열 요청이 검사 대기를 포함한 두 단계가 된다.
  - 검사 결과를 저장해야 하고(ADR-007 예외), 검사 오탐이 있다.
  - 운영자가 심사에서 이미지를 직접 보므로(ROC-175) 지금처럼 운영자 확인에 맡긴다(사용자 결정).
- 등록 건(`productDraft`) 단위로 횟수 세기: 수정본 저장에 대표 이미지가 필수라 첫 생성 때 등록 건이 없다.
- 그룹 단위만 세고 기업 상한 없음: 새 그룹 uuid로 횟수를 무제한 우회할 수 있다.
- 입력이 같아도 재시도 허용: 같은 입력으로 마음에 드는 그림이 나올 때까지 돌리는 비용을 막기 위해 사용자가 막기로 했다.
- AI가 저장소에 직접 저장: AI 서버에 저장소 권한과 DB 기록이 필요해 경계를 넘는다. 저장은 업로드와 같이 BE가 한다.
- 끝나지 않은 시도를 BE가 따로 돌며 AI에 물어 정리: 백그라운드 작업이 하나 더 필요하다. 10분 지난 기록을 실패로 보는 것으로 충분하다.
- 새로 생성할 때 이전 생성 이미지를 바로 삭제: 앞 결과로 돌아갈 수 없다.
- 자동 검사에 걸리면 AI가 다시 생성: 비용이 늘고 검사 오탐(ROC-156에서 공백·접시를 소품으로 판정)이 있다. (대체됨 → 새 ADR) 이후 자동 검사 자체를 없앴다.
- PNG 그대로 전달: 1.5~2MB가 base64로 더 커져 작업 응답과 BE 보관소 메모리를 키운다.

## 영향
- ai(ROC-302)
  - `POST /ai/v1/image-drafts`, 이미지 프롬프트(package·combo), WebP 변환(Pillow 의존성 추가). (대체됨 → 새 ADR) 비전 검사는 없앴다
  - 시간 상한(`IMAGE_TIMEOUT_SECONDS`)과 결과 보관(`IMAGE_RESULT_TTL_SECONDS`)
  - mock 샘플 이미지, 예산 설정 단가(`IMAGE_COST_USD`), 로그·추적에서 base64 가리기
- backend(ROC-303)
  - Flyway(`imageType` generated, `productImageGeneration` 표)
  - 생성 요청 API, 작업 조회의 `image_draft` 완료 처리(저장·결과 변환), 10분 지난 `requested` 처리, 정리 작업
  - 오류 코드 4개(`IMAGE_GENERATION_LIMIT`, `IMAGE_INPUT_UNCHANGED`, `IMAGE_GENERATION_DAILY_LIMIT`, `IMAGE_GENERATION_IN_PROGRESS`) + AI 작업 오류 `IMAGE_GENERATION_FAILED`·`RESULT_EXPIRED`
- frontend(ROC-306): SCR-019 대표 이미지 영역
- qa(ROC-304): 생성·스타일·재시도·입력 그대로·하루 상한·진행 중 중복·실패 후 횟수 반환·결과 만료·정리
- Confluence(조승현이 반영)
  - 공통 ADR-072
  - 백엔드 API 명세서(새 API·오류 코드·작업 결과)
  - AI 서버 API 명세서(`image-drafts`)
  - 데이터 스키마(`productImage.imageType`, `productImageGeneration`)
  - 범위 밖 목록에서 FR-020을 뺀다

## 확인 필요
- 운영자 심사 상세에 이미지 출처(업로드·생성)를 보여 줄지.
- 저장해 둔 등록 건을 나중에 다시 열면 FE가 새 그룹을 만든다. 이때 횟수가 다시 3회가 된다(하루 상한이 막는다). 등록 건에 그룹을 이어 붙일지는 실제 사용을 보고 정한다.
- 하루 상한 20회는 비용 기준으로 정한 잠정값이다.
