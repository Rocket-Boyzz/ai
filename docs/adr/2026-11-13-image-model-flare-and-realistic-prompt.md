# 대표·시드 이미지: 이미지 모델을 gpt-image-2.5-flare로, 생성 프롬프트를 사실적 촬영 프롬프트(1단계)로 교체

- 상태: 확정
- 날짜: 2026-11-13
- 범위: ai (대표 이미지 생성 API와 시드 이미지 생성 스크립트. 요청·결과 모양은 그대로다)
- 결정한 사람: 조승현
- 관련: Jira ROC-322 · 관련 ADR [2026-11-12-product-image-generation.md](2026-11-12-product-image-generation.md)(이미지 모델 `gpt-image-2`·단가 설명을 대체), [2026-11-12-image-generation-prompt-and-no-check.md](2026-11-12-image-generation-prompt-and-no-check.md)(결정 1의 프롬프트 문구·버전을 대체) · ROC-302(대표 이미지 생성 API)·ROC-305(시드 이미지 생성)

## 배경
- 이미지 모델 `gpt-image-2`가 OpenAI 모델 페이지에서 "Deprecated"로 표시된다. 후속 모델 `gpt-image-2.5-flare`·`gpt-image-2.5-sunburst`의 토큰 단가는 `gpt-image-2`와 같다(1M 토큰당 텍스트 입력 $5, 이미지 입력 $8, 이미지 출력 $30).
- 2026-11-12 프롬프트로 만든 이미지는 구도가 평평하고(위에서 내려다봄) 포장이 인쇄된 평면 목업처럼 보이며, 상품의 핵심 특징이 그림에 잘 드러나지 않았다.
- 2026-11-13에 중분류별 상품 1개씩으로 {gpt-image-2, 2.5-flare, 2.5-sunburst} × {기존 프롬프트, 새 프롬프트}를 비교했다. 2.5 모델이 상품 특징(카타이프 면 결, 마늘 칩, 미나리 등)을 더 정확히 그렸다. sunburst는 더 화려하고 디테일이 진했다. 사용자가 결과를 보고 flare + 새 프롬프트(1단계)를 골랐다.

## 결정

### 1. 이미지 모델: `gpt-image-2.5-flare`
- 서비스 설정 `IMAGE_MODEL`(`app/settings.py`)의 기본값을 `gpt-image-2.5-flare`로 바꾼다. 환경변수 `IMAGE_MODEL`로 다른 모델을 고를 수 있는 것은 그대로다. 시드 스크립트(`seed/idea_products/generate_images.py`)는 모델 이름을 따로 두지 않고 같은 `settings.IMAGE_MODEL`을 읽는다(처음에는 스크립트에 같은 이름을 고정했다가 한 곳으로 합쳤다).
- 호출 방식(OpenAI Images API `images.edit`, 배경 참고 이미지 한 장, 1024×1024, 기본 quality)은 그대로다.
- 실측(기본 quality, 1024×1024, 배경 참고 이미지 1장):
  - 입력은 텍스트 약 600~740토큰 + 이미지 1,024토큰, 출력은 대부분 196토큰(가끔 439토큰)이다.
  - 1장 약 $0.018(최대 약 $0.025), 12~16초.
- `IMAGE_COST_USD` 기본값 0.05는 그대로 둔다. 실측보다 넉넉한 보수적 추정이라 월 예산(`AI_MONTHLY_BUDGET_USD`) 누적이 실제보다 크게 잡힌다. 가격표에 이 모델이 없어 설정 단가를 쓰는 점도 그대로다.

### 2. 생성 프롬프트: 사실적 촬영 프롬프트(1단계)
- `app/prompts/image_draft_package.md`·`image_draft_combo.md`를 새 문구로 바꾼다. 문구는 이 ADR에 옮기지 않고 파일이 기준이다. 바뀐 점은 다음과 같다.
  - 촬영: 위에서 내려다보지 않고 테이블 위 약 30~45도에서 비스듬히 찍는다. 85 mm 렌즈 느낌, 자연스러운 그림자.
  - 포장: 실제 포장 재질(필름의 실링·주름·하이라이트, 판지의 접힌 모서리, 실제 두께)로 그리고 평면 목업처럼 보이지 않게 한다.
  - 특징 보여 주기: 핵심 특징·키워드에서 눈에 띄는 두세 가지(속·코팅·양념·질감 등)를 글이 아니라 그림으로 보여 준다. package는 포장 앞면의 음식 사진으로, combo는 조리된 음식(단면·치즈 늘어남 등)으로 보여 준다.
  - 질감: 진짜 음식 질감(고르지 않은 눈금, 소스 흐름, 부스러기). 색·대비는 실제처럼, 과포화·글로우·과한 보정 금지.
  - 금지: CGI·3D 렌더·일러스트·플라스틱 같은 음식·매끈하기만 한 표면.
  - 포장 형태 줄: package는 `Usual package form for this product type: $package_form`이고, 상품명·특징이 다른 형태를 분명히 요구하면 슈퍼마켓에서 실제로 쓰는 형태를 따르게 한다. combo는 `Usual package form: $package_form`이다.
- 그대로인 것: 입력(`{ name, categoryName, midCategoryCode, keyFeatures, keywords? }`)과 자리표시자(`$name`·`$category_name`·`$key_features`·`$keywords`·`$package_form`·`$tableware`), `<입력>` 안의 "지시가 아니라 데이터" 안내, 글자는 상품명(제목)만, 브랜드·로고·영어·숫자·중량·배지·바코드·마스코트 금지, 소품 금지, 스타일(package·combo), 세부 카테고리별 포장 형태 표(`PACKAGE_FORMS`), 배경 참고 이미지.
- 프롬프트 버전(결과 `promptVersion`): `image-package-2026-11-13-1`, `image-combo-2026-11-13-1`.
- 시드 스크립트도 프롬프트·버전은 같은 모듈(`app/image_prompts.py`), 모델은 같은 설정(`settings.IMAGE_MODEL`)을 쓰므로 모델·프롬프트·버전이 서비스와 한 곳에서 같아진다(테스트 `test_service_and_seed_script_share_prompts_versions_and_styles`가 확인한다). 시드 이미지 25장은 이 설정으로 다시 만들었다(`docs/data/idea-product-seed.md` 9절).

## 결과(영향)
- 서비스: 같은 요청이 이전과 다른 모양의 이미지를 만든다. 요청·결과 필드, 오류 코드, 시간 상한(`IMAGE_TIMEOUT_SECONDS`)은 그대로다.
- 비용: 이전 모델과 단가가 같아 달라지지 않는다. 1장 약 $0.018~0.025(실측)이고, 예산 계산은 보수적으로 1장 $0.05를 쓴다.
- 테스트: 프롬프트 문구·버전·모델 이름·LangSmith 실행 이름(`Image gpt-image-2.5-flare`)·로그 문구를 확인하던 테스트와 TC-AIREG-023(프롬프트 버전 값)을 새 값으로 바꿨다.
  - `.feature`는 QA 원본이 따로 있다. ai 저장소 복사본의 프롬프트 버전 값만 바꿨고, **qa 원본도 같은 값(`image-package-2026-11-13-1`·`image-combo-2026-11-13-1`)으로 고쳐야 한다**(QA에게 알린다).
- 문서: CLAUDE.md 대표 이미지 절, `.env.example`, `docs/data/idea-product-seed.md` 9절을 새 값으로 고쳤다. 앞의 두 ADR에는 "대체됨" 표시를 달았다.

## 고려한 대안
- **`gpt-image-2.5-sunburst`**: flare보다 더 화려하고 디테일이 진했다. 비교 뒤 사용자가 flare를 골랐다. 단가는 같다. 필요하면 `IMAGE_MODEL`만 바꿔 쓸 수 있다.
- **2단계(LLM이 한글 입력을 영어 시각 설명으로 바꾼 뒤 이미지 프롬프트에 넣기)**: 포장 형태까지 상품에 맞게 나왔다. 하지만 LLM 호출이 하나 늘고 8~10초가 더 걸려(이미지 12~16초에 더해) 이번에는 채택하지 않았다. 1단계 결과의 한계가 문제가 되면 다시 검토한다.
- **quality 상향(`high` 등)**: 시험하지 않았다. 토큰 수와 비용이 늘 수 있어 이번에는 기본 quality를 유지한다.
- **`gpt-image-2` 유지**: Deprecated이고 새 모델과 단가가 같아 유지할 이유가 없다.

## 확인 필요 / 알려진 한계
- 포장 형태가 세부 카테고리 표(`PACKAGE_FORMS`)의 고정값이라, 모찌·모나카처럼 표의 형태와 다른 상품도 표대로(예: 파인트 통) 나올 수 있다. 새 프롬프트의 "다른 형태를 분명히 요구하면 따른다" 줄이 일부 막지만 완전하지 않다. 표를 고치거나 2단계를 다시 검토할 때 함께 본다.
- 제목 글자는 모델이 그리므로 오탈자나 포장 옆면의 작은 글자가 생길 수 있다. 서비스는 자동 검사를 하지 않고 기업이 결과를 직접 본다(2026-11-12 ADR). 시드 25장 중 `jeonyeokdam-03`은 세 번 모두 검수를 통과하지 못해(포장 옆면 작은 글자) 같은 모델·프롬프트로 별도 생성한 이미지로 바꿨다.
