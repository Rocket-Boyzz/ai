# 대표 이미지 생성: 버튼 하나(사진 없으면 카테고리별 스타일로 생성, 있으면 배경만 교체), 재시도 2회(입력이 바뀔 때만), 적용하지 않은 생성 이미지 정리

- 상태: 확정
- 날짜: 2026-11-12
- 범위: ai · backend · frontend (흐름·API 계약)
- 결정한 사람: 조승현
- 관련: Jira ROC-300(이 작업), 후속 ROC-302(AI)·ROC-303(BE)·ROC-306(FE)·ROC-304(QA) · Confluence 요구사항정의서 FR-020, MVP정의서 Should, 화면 흐름도 SCR-019, 백엔드 API 명세서 §6(이미지 업로드), AI 서버 API 명세서(작업 조회) · 공통 ADR-007(AI 결과 DB 저장 안 함)·ADR-013(202 + 작업 조회)·ADR-020(이미지 저장) · backend ADR `2026-10-29-product-image-upload.md`, `2026-11-04-intro-draft.md` · ai ADR `2026-11-05-intro-draft.md` · ROC-156(기존 상품 이미지 전처리 프롬프트), ROC-77(AI 월 예산)

## 배경
FR-020은 "이미지 생성 도구로 대표 이미지 1장을 생성하고, 기업이 확인·선택한 이미지를 상품 초안에 연결한다"이고, MVP정의서는 이를 Should로 두며 "실제 브랜드명·로고 없이 생성하고 기업 확인 후 적용"을 조건으로 적었다. 백엔드·AI 서버 API 명세서는 이 기능을 범위 밖으로 두어 요청·응답, 저장, 횟수 제한, 정리 규칙이 없다. `productImage.imageType`도 `upload`·`internal`뿐이다(주석: "AI 생성 이미지는 Should 구현 시 추가").

2026-11-12 사용자가 정한 것:
- 버튼은 하나("AI로 만들기")다. 사진이 없으면 상품 정보(상품명·카테고리·특징·키워드)로 새로 생성하고, 기업이 사진을 올렸으면 상품은 그대로 두고 배경만 서비스 배경으로 바꾼다. 사진을 참고해 패키지를 새로 그리는 방식(다듬기)은 두지 않는다. 상황마다 버튼이 달라지지 않게 하고, 기업의 실제 패키지를 지키기 위해서다.
- 새로 생성할 때 결과는 카테고리(중분류)로 정해진 스타일 1장이다. 처음에는 패키지만·음식만·음식+패키지 3장을 보여 주기로 했다가, 비용(3배)과 음식만 구도가 조리하지 않는 상품(과자·아이스크림)에 맞지 않는 점 때문에 1장으로 바꿨다.
- 처음 생성 뒤 재시도는 2회까지다. 기업 입력 정보가 바뀌지 않으면 재시도할 수 없다.
- 기업이 적용하지 않은 생성 이미지는 정리(삭제)한다.

이 결정을 BE·AI·FE가 같은 계약으로 구현할 수 있게 구체적으로 정한다.

## 결정

### 1. 흐름: 설명 초안과 같은 비동기 작업
1. FE → BE `POST /api/v1/product-image-generations`(기업만). BE가 입력·횟수·입력 변경·하루 상한을 검사한다(§3).
2. BE → AI `POST /ai/v1/image-drafts` → 202 `{ jobId, type: "image_draft", status }`. BE는 설명 초안과 같은 보관소(`AiJobStore`)에 작업을 넣고 202 `{ jobId, type: "image_draft", status, statusUrl: "/api/v1/ai-jobs/{jobId}" }`를 돌려준다.
3. FE → BE `GET /api/v1/ai-jobs/{jobId}`로 조회한다. BE가 AI에서 `COMPLETED`를 처음 받으면 그 자리에서
   - `result.image.base64`를 풀어 형식을 내용으로 다시 검사하고(`ImageFormat`, 업로드와 같은 규칙),
   - 저장소에 `product-images/{imageId}.webp`로 올리고,
   - `productImage`(`imageType = generated`, `companyId` = 요청 기업)와 생성 기록(§3)을 저장한 뒤,
   - 작업 결과를 `{ image: { id, url, mimeType }, style, check, remainingRetries }`로 바꿔 보관한다. **base64는 FE에 보내지 않고 BE 보관소에도 남기지 않는다.**
   - 저장에 실패하면 작업을 `FAILED`(`UPLOAD_FAILED`)로 보이고, 실패한 시도이므로 횟수에 넣지 않는다(§3).
4. 적용: 기업이 결과의 `image.id`를 수정본 저장(`mainProductImageId`)에 넣는다. 새 "적용" API는 만들지 않는다. 생성 이미지는 `companyId`가 요청 기업이라 기존 소유 검사를 그대로 통과한다.

### 2. AI 서버 `POST /ai/v1/image-drafts`
요청(camelCase):

| 필드 | 필수 | 규칙 |
|---|---|---|
| `name` | 필수 | 상품명. 패키지 제목으로 그대로 쓴다 |
| `categoryName` | 필수 | 세부 카테고리(depth 3) 이름 |
| `midCategoryCode` | 필수 | 중분류(depth 2)의 네이버 카테고리 코드. 스타일을 정한다 |
| `keyFeatures` | 필수 | 기업이 쓴 특징(문자열) |
| `keywords` | 선택 | 문자열 목록, 10개 이하 |
| `referenceImage` | 선택 | `{ mimeType, base64 }`. 기업이 올린 사진. jpeg·png·webp, 풀었을 때 5MB 이하(업로드 상한과 같음) |

- 가격·용량(`unitLabel`·`totalAmount`)·설명은 받지 않는다. 이미지에 숫자를 넣지 않기 위해서다(ROC-156에서 모델이 중량·칼로리 숫자를 틀리게 그린 문제).
- 사진은 BE가 저장소에서 읽어 base64로 보낸다. AI 서버는 저장소·DB·외부 URL에 접근하지 않는다(데이터 경계).
- **방식은 AI가 정한다**(요청에 방식 필드를 두지 않는다):
  - `referenceImage` 없음 → `generate`: 아래 스타일로 새로 생성한다.
  - `referenceImage` 있음 → `background`: 사진 속 상품은 그대로 두고 배경만 회색 콘크리트(서비스 배경)로 바꾼다. 정사각 1024×1024, 소품 없음. 상품 부분의 글자·디자인·색은 원본과 같아야 한다(브랜드를 지우거나 제목을 바꾸지 않는다). 이때 `name`·`keyFeatures`·스타일은 쓰지 않는다.
  - `background`의 구현 방법(이미지 편집 모델에 배경만 바꾸라고 지시 vs 배경을 잘라 서비스 배경에 합성)은 ROC-302에서 실제 사진 몇 장으로 시험해 정한다. 기준은 "상품 부분의 글자가 원본과 같다"이다.
- `generate` 스타일(중분류 코드 → 구도). 표에 없는 코드는 `package`.

| 중분류 | 코드 | 스타일 |
|---|---|---|
| 라면/면류 | 50013960 | `package`: 브랜드를 지운 패키지만 |
| 스낵/과자 | 50022619 | `package` |
| 아이스크림/빙수 | 50023159 | `package` |
| 밀키트 | 50014240 | `combo`: 조리된 음식 앞 + 패키지 뒤 왼쪽 |
| 냉동/간편조리식품 | 50000026 | `combo` |

- `generate` 화면 규칙(ROC-156 프롬프트 package-v2.3·combo-v2.3을 옮겨 버전을 붙인다): 회색 콘크리트 배경, 소품 없음, 정사각 1024×1024, 실제 브랜드명·로고·상표 없음(MVP정의서 조건), 패키지 제목 = `name`, 숫자(중량·칼로리 등) 없음, 마스코트가 필요하면 다른 캐릭터로 새로 그리고 원래 없으면 넣지 않는다. 모델은 `gpt-image-2`(ROC-156과 같다).
- 결과(`GET /ai/v1/jobs/{jobId}`의 `result`):
  ```json
  {
    "mode": "generate",
    "style": "package",
    "promptVersion": "package-v2.3",
    "image": { "mimeType": "image/webp", "base64": "...", "width": 1024, "height": 1024 },
    "check": { "result": "pass", "reasons": [] }
  }
  ```
  - 이미지는 WebP(품질 90)로 바꿔 보낸다. PNG(1.5~2MB)를 base64로 보내면 작업 응답이 너무 커진다.
  - `mode`는 `generate` | `background`. `style`은 `generate`일 때만 있고 `background`면 `null`이다. `promptVersion`은 `background`일 때 `background-v1`처럼 붙인다.
  - `check`: 비전 LLM이 결과 이미지(`background`면 원본 사진도 함께)를 보고 판정한다. `result`는 `pass` | `warn` | `unchecked`. `reasons`는 걸린 것만 담는다.
    - 공통: `brand_trace`(실제 브랜드·로고가 보임 — `background`에서는 원본 사진에 있던 브랜드가 그대로 남은 경우), `props`(소품)
    - `generate`만: `extra_text`(제목 밖 글자·숫자), `title_mismatch`(제목이 `name`과 다름)
    - `background`만: `product_changed`(상품 부분의 글자·디자인이 원본과 다름)
    - 검사 호출이 실패하면 `unchecked`이고 작업은 실패시키지 않는다.
  - **검사는 경고만 한다.** 어느 방식이든 `warn`이어도 다시 만들거나 결과를 막지 않는다(비용, 검사 오탐). 기업이 경고를 보고 적용할지 정하고, 운영자 심사가 마지막으로 거른다.
- 오류: 필수 누락 400 `REQUIRED_FIELD_MISSING`(`details.fields`), 사진 형식·크기 오류 400 `INVALID_INPUT`(field `referenceImage`), 예산 초과 503 `AI_BUDGET_EXCEEDED`(접수 때). 생성 호출 실패는 작업 `FAILED` + `IMAGE_GENERATION_FAILED`.
- 예산: 생성·검사 비용을 작업 사용량과 월 누적에 더한다. 가격표에 없는 이미지 모델은 설정 단가(`IMAGE_COST_USD`, 기본 0.05)로 센다. 1회 약 $0.04~0.05 + 검사.
- 추적: LangSmith·로그에 base64를 남기지 않는다(길이·형식만).

### 3. 백엔드 `POST /api/v1/product-image-generations`
요청:

| 필드 | 필수 | 규칙 |
|---|---|---|
| `generationGroupId` | 필수 | uuid. 상품 페이지 작성 한 번을 묶는 값. FE가 만든다 |
| `name` | 필수 | 수정본 저장과 같은 규칙 |
| `categoryId` | 필수 | 존재하는 세부 카테고리(depth 3) |
| `keyFeatures` | 필수 | 수정본 저장과 같은 규칙 |
| `keywords` | 선택 | 수정본 저장과 같은 정리 규칙, 10개 이하 |
| `referenceImageId` | 선택 | 요청 기업이 올린 이미지(`upload` 또는 `generated`) |

- **횟수를 세는 단위 = 생성 그룹**(`generationGroupId`). 등록 건(`productDraft`) 단위로 세지 않는 이유: 수정본 저장에는 대표 이미지가 필수라, 처음 생성할 때는 등록 건이 아직 없다.
  - FE는 SCR-019(상품 정보 입력)를 처음 열 때 uuid를 만들어 작성 상태와 함께 보관하고, 임시 저장 뒤에도 같은 값을 쓴다.
- **그룹당 최대 3회**(처음 1회 + 재시도 2회). 횟수는 `FAILED`가 아닌 시도만 센다. 생성 실패는 기업 잘못이 아니므로 횟수를 돌려준다.
- **입력이 바뀌어야 재시도**: 입력 지문 = 아래 값을 정규화한 JSON의 SHA-256.
  - `name`·`keyFeatures`: 앞뒤 공백 제거, 안쪽 연속 공백은 하나로
  - `categoryId`
  - `keywords`: 정리(공백 제거·빈 값 제거) 후 정렬
  - `referenceImageId`(없으면 null)
  - 그룹의 마지막 **완료된** 시도와 지문이 같으면 거절한다. 실패한 시도와는 비교하지 않는다(같은 입력으로 다시 시도 가능).
- **기업 하루 상한 20회**(설정 `rocket.image-generation.daily-limit-per-company`, 한국 시간 기준 하루). 새 그룹을 만들어 횟수를 우회하는 것을 막는 안전장치다(20회 ≈ $1).
- 검사 순서(앞에서 걸린 하나만 응답):
  1. 입력 400 — 설명 초안과 같은 규칙·코드(`REQUIRED_FIELD_MISSING`, `INVALID_INPUT`, `TOO_MANY_KEYWORDS`). `generationGroupId`가 uuid가 아니면 400 `INVALID_INPUT`.
  2. `referenceImageId`가 없거나 다른 기업 이미지 → 400 `INVALID_INPUT`("없는 이미지입니다.", 수정본 저장과 같다).
  3. 그룹 3회 소진 → 409 `IMAGE_GENERATION_LIMIT`, `details: { maxAttempts: 3 }`
  4. 입력 그대로 → 409 `IMAGE_INPUT_UNCHANGED`
  5. 하루 상한 → 429 `IMAGE_GENERATION_DAILY_LIMIT`, `details: { limit: 20 }`
  6. 보관소 자리 없음 → 503 `AI_UNAVAILABLE`, 이후 AI 접수 오류는 설명 초안과 같이 그대로 전달
- 같은 그룹에 진행 중인 시도가 있으면 409 `IMAGE_GENERATION_IN_PROGRESS`(동시에 두 번 눌러 횟수를 두 번 쓰는 것을 막는다).
- 202 응답: `{ jobId, type: "image_draft", status, statusUrl, attemptNo, remainingRetries }`.
- 작업 조회 완료 결과: `{ image: { id, url, mimeType }, style, check, attemptNo, remainingRetries }`.

### 4. 저장
- `productImage.imageType`에 `generated`를 더한다(Flyway). `companyId`는 요청 기업이다.
- 생성 기록 표 `productImageGeneration`(새 표):

| 컬럼 | 형식 | 설명 |
|---|---|---|
| `id` | uuid | |
| `companyId` | uuid not null | 요청 기업 |
| `generationGroupId` | uuid not null | 생성 그룹 |
| `inputHash` | text not null | 입력 지문 |
| `referenceImageId` | uuid null | 사용한 기업 사진 (FK productImage, 삭제 시 null) |
| `aiJobId` | text not null | AI 작업 ID |
| `status` | text | `requested` / `completed` / `failed` |
| `productImageId` | uuid null | 생성된 이미지 (FK productImage, 삭제 시 null) |
| `createdAt`, `completedAt` | timestamptz | |

  - 인덱스: (`generationGroupId`, `createdAt`), (`companyId`, `createdAt`).
  - 이 표는 AI가 만든 글·판정을 저장하지 않는다. 요청 사실(횟수·입력 지문)과 저장된 파일 연결만 둔다. 이미지 파일은 기업이 쓰는 자산으로 업로드 이미지와 같이 저장한다. 그래서 ADR-007(AI 결과를 DB에 저장하지 않음)과 부딪히지 않는다고 본다. 자동 검사 결과(`check`)는 작업 결과로만 전달하고 DB에 저장하지 않는다.

### 5. 정리
- 1시간마다 도는 정리 작업이 아래 조건을 모두 만족하는 이미지를 저장소에서 지우고 행을 지운다.
  - `imageType = generated`
  - 만든 지 24시간이 지남
  - 어떤 `productRevision.mainProductImageId`·`product.mainProductImageId`도 가리키지 않음
- 새로 생성할 때 이전 생성 이미지를 바로 지우지 않는다. 기업이 앞 결과로 돌아갈 수 있게 24시간 둔다(BE 작업 보관 24시간과 같다).
- 한 번이라도 수정본에 쓰인 생성 이미지는 지우지 않는다(수정본은 고치지 않는 기록이다).
- 저장소 삭제가 실패하면 행을 남기고 다음 실행 때 다시 시도한다(ERROR 로그).

### 6. FE(SCR-019)
- 대표 이미지 영역에 "사진 올리기"와 "AI로 만들기" 버튼 두 개만 둔다. 상황에 따라 버튼을 바꾸지 않는다.
  - 버튼 아래 안내 한 줄만 다르다. 사진 없음: "상품 정보로 대표 이미지를 만듭니다." 사진 있음: "올린 사진의 배경을 서비스 배경으로 바꿉니다." 사진이 있으면 `referenceImageId`로 보낸다.
- 결과 카드는 방식과 관계없이 같다: 이미지, 경고 칸(있을 때만), "적용", "다시 만들기(남은 횟수)". 생성 중에는 진행 표시(설명 초안과 같은 방식)를 보인다.
- 마지막으로 생성한 때의 입력(상품명·카테고리·특징·키워드·사진)과 지금 입력이 같으면 "다시 생성"을 막고 "입력을 바꾸면 다시 만들 수 있습니다"라고 안내한다. 최종 판단은 BE가 한다(409 `IMAGE_INPUT_UNCHANGED`).
- `check.result = warn`이면 경고 칸에 이유를 보이고, 적용할 때 한 번 더 확인을 받는다. `background`에서 `brand_trace`면 "브랜드·로고가 보입니다. 이대로면 운영자 심사에서 반려될 수 있습니다. 브랜드를 가린 사진을 올리거나, 사진을 빼고 만드세요."라고 안내한다.
- 같은 사진으로 다시 누르면 입력이 그대로라 막힌다(§3). 사진을 바꾸거나 빼면 다시 만들 수 있다.

## 고려한 대안
- 3장(패키지만·음식만·음식+패키지)을 보여 주고 고르기: 비용이 3배이고, 음식만 구도는 과자·아이스크림처럼 조리하지 않는 상품에 맞지 않는다(사용자 결정으로 1장).
- 사진이 있어도 항상 새로 생성(사진은 참고만): UI는 가장 단순하지만, 기업의 실제 패키지를 모델이 다시 그려 글자·디자인이 바뀔 수 있다. 실제로 팔 패키지가 아닌 그림으로 수요를 검증하게 된다. 단, `background` 시험(ROC-302)에서 상품 글자가 바뀌는 문제를 막지 못하면 이 방식으로 돌아간다.
- 사진이 있을 때 "배경 교체"와 "다듬기(브랜드를 지우고 새로 그림)"를 모두 두고 원본 사진 검사 결과로 버튼을 바꾸기: 상황마다 버튼이 달라져 UI가 일관되지 않다(사용자 결정으로 버튼 하나).
- 등록 건(`productDraft`) 단위로 횟수 세기: 수정본 저장에 대표 이미지가 필수라 첫 생성 때 등록 건이 없다.
- 그룹 단위만 세고 기업 상한 없음: 새 그룹 uuid로 횟수를 무제한 우회할 수 있다.
- 입력이 같아도 재시도 허용: 같은 입력으로 마음에 드는 그림이 나올 때까지 돌리는 비용을 막기 위해 사용자가 막기로 했다.
- AI가 공개 이미지 URL을 직접 읽기: AI 서버가 외부 주소에 접근하게 되고(데이터 경계·요청 위조 위험), 주소 검사를 따로 해야 한다. BE가 base64로 넘긴다.
- AI가 저장소에 직접 저장: AI 서버에 저장소 권한과 DB 기록이 필요해 경계를 넘는다. 저장은 업로드와 같이 BE가 한다.
- 새로 생성할 때 이전 생성 이미지를 바로 삭제: 앞 결과로 돌아갈 수 없다.
- 자동 검사에 걸리면 AI가 다시 생성: 비용이 늘고 검사 오탐(ROC-156에서 공백·접시를 소품으로 판정)이 있어, 경고만 보이고 기업·운영자가 판단한다.
- PNG 그대로 전달: 1.5~2MB가 base64로 더 커져 작업 응답과 BE 보관소 메모리를 키운다.

## 영향
- ai(ROC-302): `POST /ai/v1/image-drafts`, 이미지 프롬프트(package·combo), 배경 교체(`background`) 방법 시험과 구현, 비전 검사, WebP 변환(Pillow 의존성 추가), 예산 설정 단가(`IMAGE_COST_USD`), 로그·추적에서 base64 가리기.
- backend(ROC-303): Flyway(`imageType` generated, `productImageGeneration` 표), `ImageStorage`에 읽기 추가(사진 전달), 생성 요청 API, 작업 조회의 `image_draft` 완료 처리(저장·결과 변환), 정리 작업, 오류 코드 4개(`IMAGE_GENERATION_LIMIT`, `IMAGE_INPUT_UNCHANGED`, `IMAGE_GENERATION_DAILY_LIMIT`, `IMAGE_GENERATION_IN_PROGRESS`) + AI 작업 오류 `IMAGE_GENERATION_FAILED`.
- frontend(ROC-306): SCR-019 대표 이미지 영역.
- qa(ROC-304): 생성·재시도·입력 그대로·하루 상한·실패 후 횟수 반환·정리·다른 기업 사진.
- Confluence(조승현이 반영): 백엔드 API 명세서(새 API·오류 코드·작업 결과), AI 서버 API 명세서(`image-drafts`), 데이터 스키마(`productImage.imageType`, `productImageGeneration`), 공통 ADR(이 결정 요약). 범위 밖 목록에서 FR-020을 뺀다.

## 확인 필요
- `background` 구현 방법과 품질: ROC-302 시험 결과로 정한다. 상품 글자가 바뀌는 문제를 막지 못하면 "사진이 있어도 새로 생성"으로 바꾸고 이 ADR을 대체한다.
- 운영자 심사 상세에 이미지 출처(업로드·생성)를 보여 줄지.
- 저장해 둔 등록 건을 나중에 다시 열면 FE가 새 그룹을 만든다. 이때 횟수가 다시 3회가 된다(하루 상한이 막는다). 등록 건에 그룹을 이어 붙일지는 실제 사용을 보고 정한다.
- 자동 검사 `warn` 비율과 오탐을 ROC-302 실측 후 기준을 조정한다.
- 하루 상한 20회는 비용 기준으로 정한 잠정값이다.
