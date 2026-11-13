# 아이디어 상품 시드 작성 기준

시연과 배포 후 행동 데이터 수집에 쓸 아이디어(테스트) 상품을 가상 브랜드로 만들어 DB에 바로 넣는다. 이 문서는 시드 데이터를 어떻게 정했는지와, 상품을 늘리거나 고칠 때 지킬 기준이다.

- 관련: Jira ROC-301(이 작업) · 이미지 ROC-305 · 적재 스크립트 ROC-307 · dev 적재 ROC-308 · 상위 에픽 ROC-6
- 근거: 데이터 스키마 `product`(upcoming)·`productDraft`·`productRevision`·`productCheck`·`productReview`(backend V1·V7·V8), 가격 기준 ROC-159(`docs/data/category-price-stat.md`), 소개문 규칙 ROC-89(`docs/adr/2026-11-05-intro-draft.md`), 금지어 backend `banned-terms.txt`(복사본 `app/rules/brand_terms.txt`)
- 데이터: `seed/idea_products/products.json` · 검사: `seed/idea_products/check.py`

## 1. 규모와 구성

- 가상 브랜드(기업) 5개 × 상품 5개 = 25개. 브랜드 하나가 중분류 하나를 맡는다.
- 상품명은 중분류마다 후보 20개를 만들어 사용자가 고르고, 사용자가 직접 낸 메뉴를 더해 정했다(2026-11-12).
- 브랜드당 20개까지 늘릴 수 있다(검사 스크립트 상한). 늘릴 때도 아래 기준을 그대로 따른다.
- 행동 데이터(조회·장바구니·가상 주문)는 넣지 않는다. 실제 배포 후 모은다.
- 화면·API를 거치지 않고 DB에 바로 넣는다(적재는 ROC-307).

| key | 브랜드 | 중분류 | 이미지 스타일(ROC-305) | 상품 | 상태 |
| --- | --- | --- | --- | --- | --- |
| `morakdam` | 모락담 | 냉동/간편조리식품 | C안(조리된 음식 앞 + 패키지 뒤) | 5 | 진열 4 · 승인 대기 1 |
| `wasakdang` | 와삭당 | 스낵/과자 | A안(패키지) | 5 | 진열 4 · 승인 대기 1 |
| `myeonoreum` | 면오름 | 라면/면류 | A안 | 5 | 진열 4 · 승인 대기 1 |
| `jeonyeokdam` | 저녁담 | 밀키트 | C안 | 5 | 진열 4 · 반려 1 |
| `siwongyeol` | 시원결 | 아이스크림/빙수 | A안 | 5 | 진열 4 · 반려 1 |

합계: 진열 20 · 승인 대기 3 · 반려 2. 브랜드마다 진열 상품이 4개씩 있어 기업 대시보드가 모두 채워지고, 승인 대기·반려는 운영자 심사 목록과 기업 상품 관리 화면 시연에 쓴다.

## 2. 브랜드 이름

- 두세 글자의 지어낸 한글 이름. 패키지 이미지(ROC-305)에 넣기 쉽게 짧게 한다.
- 실제 브랜드·상표·회사 이름과 겹치지 않아야 한다. 2026-11-12 웹 검색에서 다섯 이름 모두 같은 이름의 식품 브랜드를 찾지 못했다(한계는 8절).
- 금지어 목록에 걸리지 않아야 한다(부분 일치 규칙이라 `삼양`·`팔도비빔면`·`CJ` 같은 말이 이름 안에 들어가도 걸린다).
- 기업 계정 칸:
  - `loginId`: `seed_{key}`. 기업 가입 규칙(영소문자·숫자·밑줄 4~20자, backend `CompanySignupService`)에 맞춘다
  - `bizRegNo`: `999000000N`. 가상 번호임을 한눈에 알게 999로 시작한다. 실제 번호 체계(검증 숫자)는 맞추지 않았다.
  - 비밀번호는 시드에 넣지 않는다. 만드는 방식은 ROC-307에서 백엔드와 정한다.

## 3. 상품 칸

| 시드 칸 | DB 칸 | 기준 |
| --- | --- | --- |
| `key` | (ID 재료) | `{brandKey}-NN`. 적재 때 이 key로 uuid5를 만들어 다시 넣어도 같은 ID가 된다(ROC-307). 한 번 정한 key는 바꾸지 않는다 |
| `status` | `productDraft.status` 등 | `listed`(승인·진열) · `pending`(승인 대기) · `rejected`(반려). 4절 |
| `categoryCode`·`categoryName` | `categoryId` | 세부 카테고리(depth 3)의 네이버 코드와 이름. 브랜드 중분류 안의 것만 쓴다. ID 대신 코드를 적는 이유는 환경마다 ID가 달라도 코드는 같아서다(backend V11 unique) |
| `name` | `name` | 브랜드 이름을 넣지 않은 상품명. 브랜드는 기업(`company.name`)으로 보인다. 패키지 이미지 제목과 같다(ROC-305) |
| `price` | `price` | 원. 5절 |
| `unitLabel` | `unitLabel` | `숫자+단위` 또는 `숫자+단위×N입`(예: `80g×5입`). 단위는 카테고리 단위(아이스크림만 ml) |
| `totalAmount` | `totalAmount` | 전체 중량. 묶음은 합계(`80g×5입` → 400). `amountUnit`은 적재 때 카테고리 단위를 복사한다 |
| `keyFeatures` | `productRevision.keyFeatures` | 기업이 입력하는 핵심 특징. `/`로 나눈 짧은 구 세 개. 진열 상품에는 옮기지 않는다(V7) |
| `keywords` | `keywords` | 서너 개, 10개 이하, 빈 값·중복 없음 |
| `description` | `productRevision.description`, 진열이면 `product.description` | 소비자용 상세 설명. 6절의 소개문 규칙 |
| `rejectReason` | `productReview.reason` | 반려만. 기업 화면에 그대로 보이는 문장 |

- 상품은 기존 상품(413개)에 없는 맛·재료 조합으로 만든다. 같은 종류(예: 요거트 아이스크림)는 있어도 핵심 맛·재료가 달라야 한다.

## 4. 상태

| 상태 | 넣는 행(ROC-307) |
| --- | --- |
| `listed` | `productDraft`(approved) · `productRevision` · `productCheck`(pass) · `productReview`(approved) · `product`(upcoming, `publishedProductRevisionId`) |
| `pending` | `productDraft`(pending) · `productRevision` · `productCheck`(pass) · `productReview`(pending). `product` 없음 |
| `rejected` | `productDraft`(rejected) · `productRevision` · `productCheck`(pass) · `productReview`(rejected, `reason`). `product` 없음 |

- 진열 요청은 최신 검사가 pass일 때만 되므로 셋 다 `productCheck`는 pass다. 그래서 반려 사유는 금지어가 아니라 **운영자가 사람 눈으로 걸러 낼 내용**으로 정했다.
- 반려 상품은 **상품 정보 안에 반려 사유가 실제로 드러나게** 넣는다. 운영자 심사 화면에서 사유와 입력 내용을 맞춰 볼 수 있어야 한다.
  - `jeonyeokdam-05` 제주 흑돼지 고사리 육개장 전골: 상품명·상세 설명은 '제주 흑돼지'("제주에서 자란 흑돼지 목살"), 핵심 특징은 '국내산 흑돼지 목살'로 원산지 표기가 서로 다르다. 같은 '제주'가 붙은 `siwongyeol-04` 제주 말차&통팥 젤라또는 핵심 특징·설명 모두 '제주산 말차'로 같아 진열이다.
  - `siwongyeol-02` 제로 슈거 그릭요거트&블루베리 파인트: 상품명·상세 설명은 '제로 슈거'·'당 걱정 없이', 핵심 특징은 '설탕 무첨가(대체 감미료 사용)'뿐이다. 그릭요거트·블루베리에 든 당까지 포함한 당류 함량 근거가 없어 반려한다. 금지어 검사와 소개문 규칙은 영양 표현을 막지 않으므로 검사는 통과하고 심사에서 반려되는 예다.
- 승인 대기·반려 상품도 가격·소개문 기준은 진열 상품과 같다(반려 사유가 된 표현만 예외).

## 5. 가격

- 같은 세부 카테고리 기존 상품의 100g(ml)당 가격 25~75% 분위수(참고 범위) 안에 들게 정한다. 산식은 `docs/data/category-price-stat.md` 3절과 같다(진열 중 기존 상품, 전체 중량 있는 것, 선형 보간).
- 판매 가격은 소비자가 보는 실제 가격처럼 끝자리를 맞춘다(…80·…90·…00원).
- 표본이 5개 미만인 세부 카테고리(`insufficient`)는 쓰지 않는다. 가격 위치를 계산할 수 없어 대시보드 가격 칸이 "같은 소분류 상품이 N개뿐"으로 나온다(예: 밀키트 > 밥/죽은 기존 상품 0개라 리조또 후보를 뺐다).
- 2026-11-12 기준(기존 상품 내보내기 `data-pipeline/data/export/2026-11-10`) 25개 모두 범위 안이다. 기존 상품이 바뀌면 범위도 바뀌므로 상품을 늘릴 때 검사를 다시 돌린다.

| key | 상품 | 세부 카테고리 | 가격 | 용량 | 100g(ml)당 | 참고 범위 |
| --- | --- | --- | --- | --- | --- | --- |
| morakdam-01 | 들기름 메밀 김치만두 (대기) | 만두/딤섬 | 6,980 | 400g | 1,745 | 1,226~2,490 |
| morakdam-02 | 청양마요 어묵 김말이 | 튀김류 | 8,980 | 400g | 2,245 | 1,858~2,433 |
| morakdam-03 | 카타이프 크런치 치즈볼 | 튀김류 | 6,980 | 300g | 2,327 | 1,858~2,433 |
| morakdam-04 | 그릭요거트 품은 통밀 핫도그 | 핫도그 | 9,980 | 80g×5입 | 2,495 | 2,090~2,684 |
| morakdam-05 | 고추 마라 꿔바로우 | 튀김류 | 8,980 | 400g | 2,245 | 1,858~2,433 |
| wasakdang-01 | 들기름 막국수맛 감자칩 | 일반스낵 | 1,190 | 60g | 1,983 | 1,560~2,165 |
| wasakdang-02 | 김부각 와사비 마요 스틱 | 일반스낵 | 1,390 | 70g | 1,986 | 1,560~2,165 |
| wasakdang-03 | 유자 크림 파이 | 파이/케익 | 5,290 | 25g×12입 | 1,763 | 1,370~1,888 |
| wasakdang-04 | 쑥 인절미 그래놀라 | 그래놀라 | 6,980 | 400g | 1,745 | 1,289~1,996 |
| wasakdang-05 | 말차 프레첼 (대기) | 일반스낵 | 1,590 | 85g | 1,871 | 1,560~2,165 |
| myeonoreum-01 | 청양 마늘 비빔 컵라면 | 컵라면 | 1,580 | 110g | 1,436 | 1,209~1,692 |
| myeonoreum-02 | 토마토 해장 컵라면 (대기) | 컵라면 | 1,480 | 100g | 1,480 | 1,209~1,692 |
| myeonoreum-03 | 우삼겹 쌀국수 컵라면 | 컵라면 | 1,550 | 95g | 1,632 | 1,209~1,692 |
| myeonoreum-04 | 바질 크림 볶음면 | 봉지라면 | 4,480 | 130g×4입 | 862 | 658~909 |
| myeonoreum-05 | 청양 트러플 짜장라면 | 봉지라면 | 4,980 | 140g×4입 | 889 | 658~909 |
| jeonyeokdam-01 | 마라 장칼국수 | 면/파스타 | 9,980 | 600g | 1,663 | 1,436~1,899 |
| jeonyeokdam-02 | 우대갈비 마라 전골 | 찌개/국 | 19,900 | 900g | 2,211 | 1,086~2,548 |
| jeonyeokdam-03 | 미나리 항정살 들기름 파스타 | 면/파스타 | 9,900 | 550g | 1,800 | 1,436~1,899 |
| jeonyeokdam-04 | 트러플 버섯 크림 수제비 | 면/파스타 | 9,480 | 530g | 1,789 | 1,436~1,899 |
| jeonyeokdam-05 | 제주 흑돼지 고사리 육개장 전골 (반려) | 찌개/국 | 16,900 | 1000g | 1,690 | 1,086~2,548 |
| siwongyeol-01 | 두바이 피스타치오 젤라또 모찌 | 아이스크림 | 3,980 | 35ml×6입 | 1,895 | 840~2,013 |
| siwongyeol-02 | 제로 슈거 그릭요거트&블루베리 파인트 (반려) | 아이스크림 | 8,900 | 474ml | 1,878 | 840~2,013 |
| siwongyeol-03 | 한라봉 소르베 | 아이스크림 | 2,200 | 140ml | 1,571 | 840~2,013 |
| siwongyeol-04 | 제주 말차&통팥 젤라또 | 아이스크림 | 8,500 | 474ml | 1,793 | 840~2,013 |
| siwongyeol-05 | 흑임자 떡 품은 모나카 | 아이스크림 | 1,800 | 150ml | 1,200 | 840~2,013 |

## 6. 상세 설명(소개문)

ROC-89 초안 규칙과 같다. 기업이 AI 초안을 받아 다듬은 결과처럼 보이게 쓴다.

- 다섯 문장 안팎, **공백 포함 300자 이하**(사용자 결정 2026-11-12), '~입니다'체, 본문만(제목·목록 없음). 2026-11-12 기준 191~229자.
- 맛·식감·조리법·먹는 상황을 구체적으로 쓴다. ROC-89 AI 초안(3~4문장)보다 길지만, 기업이 초안을 받아 직접 보강한 설명이라고 보고 길이만 늘렸다.
- 아라비아 숫자를 쓰지 않는다(가격·용량·개수 모두). 용량은 `unitLabel`로만 보인다.
- 브랜드·회사·상표 이름을 쓰지 않는다(가상 브랜드 이름도 쓰지 않는다).
- 질병 예방·치료 효능 표현을 쓰지 않는다. 맛·식감·조리법·먹는 상황 묘사는 쓴다.
- 상품명·핵심 특징·키워드에 없는 사실(수상·판매량·원산지 등)을 지어내지 않는다.

## 7. 검사

```
uv run python seed/idea_products/check.py --existing <export>/product.csv --categories <export>/category.csv
```

`<export>`는 기존 상품 내보내기 폴더(예: `data-pipeline/data/export/2026-11-10`). 문제가 하나라도 있으면 종료 코드 1이다.

| 검사 | 내용 |
| --- | --- |
| 형식 | 빈 칸, key·이름·loginId·bizRegNo 중복, 상태 값, 반려만 사유, 가격 100 이상, `unitLabel` 합계 = `totalAmount`, 키워드 10개 이하 |
| 카테고리 | 세부 카테고리가 브랜드 중분류 안, 단위가 카테고리 단위와 같음 |
| 금지어 | 브랜드 이름·상품명·핵심 특징·키워드·상세 설명을 `app/rules/brand_terms.py`(backend와 같은 규칙)로 검사 |
| 소개문 | 300자 이하, 아라비아 숫자, 질병 효능 의심 낱말(예방·치료·면역 등), 브랜드 이름 |
| 가격 | 100g(ml)당 가격이 참고 범위 안. 표본 5개 미만이면 알림 |
| 중복 | 기존 상품과 이름이 같으면 문제, 비슷하면(유사도 0.85 이상) 알림 |

2026-11-12 결과: 브랜드 5 · 상품 25 · 문제 0건. 유사도 0.6까지 넓혀 본 비슷한 이름(예: 들기름 막국수맛 감자칩 ↔ 들기름 메밀 막국수(밀키트), 오미자 샤베트 ↔ 유자 샤베트)은 모두 종류나 핵심 맛·재료가 달라 그대로 두었다.

## 8. 한계와 확인 필요

- **상표 확인 범위**: 브랜드 이름은 웹 검색으로만 확인했고 특허청 상표 검색(KIPRIS)은 하지 않았다. 외부에 공개하기 전에 KIPRIS로 한 번 더 확인하는 것이 안전하다.
- **금지어 목록은 예시 목록**: backend 목록에 없는 실제 브랜드는 자동 검사로 거르지 못한다. 상품명은 일반 재료·요리 이름만 써서 이 위험을 줄였다.
- **질병 효능 검사는 낱말 몇 개뿐**: 표현을 바꿔 쓰면 놓친다. 25개는 사람이 읽고 확인했다.
- **가격 범위는 시점 값**: 기존 상품이 바뀌면 범위가 움직여 범위 밖이 될 수 있다. 시드 가격은 고정이고, 적재 전에 검사를 다시 돌린다.
- **반려 예시의 표현**: 반려 상품 두 개의 상품명·상세 설명·핵심 특징에는 반려 사유가 된 표현과 표기 불일치가 일부러 들어 있다(4절). 진열되지 않는다.
- **분류 판단이 들어간 상품**: 청양마요 어묵 김말이·고추 마라 꿔바로우는 튀김 요리라 튀김류(어묵·기타 아님), 말차 프레첼은 일반스낵(쿠키/비스킷 아님), 트러플 버섯 크림 수제비는 기존 수제비 밀키트와 같은 면/파스타, 모찌·모나카는 아이스크림으로 넣었다. 1차 분석 분류기는 돌려 보지 않았다.
- **ROC-307에서 정한 것**: 10절.

## 9. 대표 이미지 (ROC-305)

- 만드는 법: `seed/idea_products/generate_images.py`. **서비스의 "AI로 만들기"와 같은 입력·같은 프롬프트**를 쓴다(ai ADR `2026-11-12-product-image-generation.md` §2, 사용자 결정 2026-11-12).
  - 입력은 상품명·세부 카테고리·핵심 특징·키워드뿐이다. 가격·용량·설명·브랜드는 넣지 않는다.
  - 프롬프트 파일은 ROC-302(서비스 API)와 함께 쓰려고 `app/prompts/`에 둔다: `image_draft_package.md`(라면·스낵·아이스크림), `image_draft_combo.md`(밀키트·냉동), 검수 `image_check_system.md`, 배경 참고 `image_draft_background.png`(ROC-156과 같은 연회색 콘크리트).
  - 그래서 Jira에 적었던 "브랜드별 디자인 지침"은 넣지 않았다. 같은 브랜드 상품끼리 디자인 톤은 맞지 않고, 상품마다 맛에 맞는 색이 나온다. 패키지에 가상 브랜드 이름도 쓰지 않는다(글자는 상품명 하나).
- 모델: 생성 `gpt-image-2.5-flare`(1024×1024, `images.edit`에 배경 참고 이미지 한 장, 2026-11-13 ROC-322에서 `gpt-image-2`에서 바꿈), 검수 `gpt-6-luna`(구조화 출력). ai ADR `2026-11-13-image-model-flare-and-realistic-prompt.md`.
- 검수: 제목이 상품명과 같은지, 제목 밖 글자·숫자, 실제 브랜드 흔적·캐릭터, 음식, 배경·소품. 시드는 미통과면 다시 만들고(상품당 생성 최대 3번), 서비스는 경고만 한다.
- 눈 검토: 검토 페이지에서 25장을 사람이 보고 통과·다시 만들기를 정했다. 다시 만들 때는 프롬프트를 덧붙이지 않고 **서비스에서 기업이 하듯 핵심 특징을 고쳐서** 다시 만들었다(서비스도 입력이 바뀌어야 재시도할 수 있다).
  - `morakdam-01`: 들기름 티가 안 남 → 핵심 특징에 "들기름 동봉, 구우면 반들반들 윤기"를 넣고 설명도 맞춤
  - `myeonoreum-04`: 파스타 면처럼 보임 → 핵심 특징을 "꼬불꼬불한 라면 면"으로 바꾸고 설명도 맞춤
- 결과 파일: `data-pipeline/data/processed/idea_products/images/v2/<상품 key>.png`(저장소 밖, 25장). 시도마다 기록은 같은 폴더의 `manifest.jsonl`. 이전 v1(`gpt-image-2`, 2026-11-12 프롬프트) 이미지와 버린 시도는 사용자 결정으로 삭제했다. 아래 표와 "눈 검토"는 v1을 만들 때의 기록이다.

| 항목 | 값 |
| --- | --- |
| 생성 | 29장(25장 + 다시 만든 4장) |
| 다시 만든 이유 | 검수 오탐 2장(`morakdam-02`, 음식을 담은 접시를 소품으로 판정 → 검수 프롬프트 고침), 눈 검토 2장(위) |
| 이미지 비용(추정) | 약 $1.45(1장 $0.05, ADR §2 `IMAGE_COST_USD`). 검수 호출 비용은 별도이고 토큰은 `manifest.jsonl`에 있다 |
| 자동 검수 | 최종 25장 중 24장 통과, `morakdam-02`는 오탐으로 미통과였으나 눈 검토 통과 |

- 한계
  - 제목 글자는 모델이 그리므로 다시 만들면 오탈자가 생길 수 있다. 25장은 눈으로 확인했다.
  - 실제 브랜드와 닮았는지는 검수 모델과 눈 검토로만 본다. 상표 검색은 하지 않았다.
  - 컵 상품 두 개(`myeonoreum-03`, `siwongyeol-04`)는 뚜껑과 옆면에 제목이 두 번 나온다. 글자는 상품명뿐이라 그대로 두었다. (v1 기록)

### 9.1 2026-11-13 재생성 (ROC-322)

- 바꾼 것: 이미지 모델 `gpt-image-2` → `gpt-image-2.5-flare`, 생성 프롬프트 → 사실적 촬영 프롬프트(`image-package-2026-11-13-1`·`image-combo-2026-11-13-1`). 입력·포장 형태 표·배경 참고 이미지는 그대로. 이유와 대안은 ai ADR `2026-11-13-image-model-flare-and-realistic-prompt.md`.
- 25장을 서비스와 같은 모델·프롬프트로 다시 만들어 `images/v2/`에 두었다. 검수는 이전과 같은 `gpt-6-luna`·`image-check-2026-11-12-2`다. 이전 v1 이미지와 버린 시도는 사용자 결정으로 삭제했다.
- 검수 결과(`manifest.jsonl` 기준)
  - 25장 중 22장은 1회에 통과했다. `jeonyeokdam-02`·`siwongyeol-05`는 1회가 미통과(작은 글자·뚜껑의 다른 문구)이고 2회에 통과했다.
  - `jeonyeokdam-03`(미나리 항정살 들기름 파스타)만 3회 모두 미통과였다(포장 옆면·상단의 작은 글자). 같은 모델·프롬프트로 별도 2장을 만들어 검수를 통과한 1장으로 바꾸고 나머지는 삭제했다. `manifest.jsonl`에는 이 장이 `attempt: "extra-1"`로 기록돼 있다.
- 비용(실측): 스크립트가 만든 29장의 토큰 합계는 텍스트 입력 20,939 · 이미지 입력 29,696 · 이미지 출력 6,170이고, 단가(텍스트 $5·이미지 입력 $8·출력 $30 / 1M 토큰)로 약 $0.53(1장 평균 약 $0.018, 출력은 27장이 196토큰·2장이 439토큰)다. 별도 생성 2장은 토큰 기록이 없어 같은 평균으로 약 $0.04를 더하면 모두 약 $0.56다. 검수 호출 비용은 별도다.
- dev 환경(RDS·S3)에는 아직 새 이미지를 넣지 않았다. 재적재 결과는 11절에 적는다.

## 10. DB·S3 적재 (ROC-307)

`seed/idea_products/load.py`. 서버 의존성과 섞이지 않게 스크립트 전용 환경으로 돈다(파일 머리 PEP 723, `uv run --script`).

```
AWS_PROFILE=<프로필> SEED_COMPANY_PASSWORD=<비밀번호>   uv run --script seed/idea_products/load.py --images <9절 이미지 폴더> [--backend-env ../backend/.env] [--api-base http://localhost:8080]
```

| 정한 것 | 내용 |
| --- | --- |
| 기업 계정 | backend 가입 API(`POST /api/v1/companies`)로 만든다. 비밀번호가 backend와 같은 방식(scrypt)으로 저장되어 화면에서 바로 로그인된다. 이미 있는 `loginId`는 건너뛴다. 비밀번호는 환경변수로만 받고 저장소에 적지 않는다 |
| 이미지 | dev S3 `product-images/{imageId}.png`(`image/png`). 같은 크기의 파일이 이미 있으면 건너뛴다. `productImage.imageType`은 기업이 올린 사진과 같은 `upload`, `companyId`는 그 기업(생성 이미지 타입 `generated`는 ROC-303에서 생긴다) |
| ID | 상품 key로 만든 uuid5(`idea-image:`·`idea-draft:`·`idea-revision:`·`idea-check:`·`idea-review:`·`idea-product:` + key). 다시 넣으면 같은 행을 고친다 |
| 시각 | `listedAt`·`submittedAt`은 처음 넣은 시각(기본값), `reviewedAt`은 승인·반려만 처음 넣은 시각, 승인 대기는 비움(CHECK) |
| 운영자 | 심사 행의 `operatorId`는 비운다(운영자 계정 없이 넣은 시드) |
| 상태 변경 | 진열이던 상품을 대기·반려로 바꿔 다시 넣으면 진열 행을 지운다(행동 데이터가 쌓인 뒤에는 FK로 막힌다) |

- 검사(넣은 뒤 자동): 상품마다 등록 건 상태·최신 수정본, 심사 행 1개와 상태, 반려 사유, 문구 검사 pass 1개, 진열 행 유무와 수정본 연결, S3 파일, 공개 주소(CloudFront) 200, 기존 상품과 이름 겹침 0. 마지막에 **행 지문**(시간 칸을 뺀 시드 행 전체의 해시)을 출력한다.
- 2026-11-12 검증
  - 로컬 DB(기존 상품 413개, V14) + dev S3: 문제 0건, 두 번째 실행은 업로드를 건너뛰고 행 수 그대로.
  - **backend develop Flyway 전체(V1~V14)로 만든 빈 임시 DB**(임시 backend를 붙여 가입 API까지 사용)에 두 번 적재: 두 번 모두 문제 0건, 행 지문 `270ba8ae2c203b92`로 같음(로컬 DB와도 같음). 행 수 기업 5 · 이미지 25 · 등록 건·수정본·검사·심사 각 25 · 진열 20, 심사 승인 20 · 대기 3 · 반려 2.
  - API: 시드 기업 5곳 로그인 200, 기업 상품 관리(`GET /company/products`) 4개씩, 등록 건(`GET /product-drafts`) 5개씩 상태대로, 대표 이미지 주소 200.
  - 화면: 소비자 상품 목록(소셜 로그인)·기업 상품 관리·운영자 심사 목록을 로컬 화면에서 사용자가 확인했다. 운영자 계정은 가입 API가 없어(backend ADR 2026-10-29-jwt-auth) 확인용 계정을 로컬 DB에만 따로 넣었고 시드에는 넣지 않는다.
- dev 환경(RDS) 적재는 11절(ROC-308). 같은 key라 이미지는 이미 올린 파일을 그대로 쓴다.

## 11. dev 환경 적재 (ROC-308)

dev RDS는 프라이빗 서브넷에 있고 backend 서버만 접속한다(infra `docs/deploy-dev.md`). 내 PC에서 SSM 포트 포워딩으로 backend 서버를 거쳐 접속해 10절 스크립트를 그대로 돌린다. dev DB를 초기화한 뒤 다시 넣을 때도 같은 순서다.

### 준비
- AWS 자격 증명: `ssm:StartSession`, `rds:DescribeDBInstances`·`rds:CreateDBSnapshot`, 이미지 버킷 `product-images/*`의 S3 `HeadObject`·`GetObject`·`PutObject`
- AWS CLI용 Session Manager 플러그인
- dev DB 이름·계정·비밀번호: infra `terraform/dev`의 `terraform output -raw db_url`·`db_username`·`db_password`(상태 파일을 가진 infra 담당에게 받는다)
- 시드 기업 비밀번호(팀에 따로 공유, 저장소에 적지 않음)
- 팀(BE·infra·QA)에 적재 시각을 알린다. 넣는 즉시 dev 화면에 보인다

### 순서
1. 대상 찾기
   ```
   aws rds describe-db-instances --region ap-northeast-2 --query "DBInstances[].[DBInstanceIdentifier,Endpoint.Address]" --output text
   aws ec2 describe-instances --region ap-northeast-2 --filters Name=tag:Name,Values=naeil-dev-backend --query "Reservations[].Instances[].InstanceId" --output text
   ```
2. 백업: 수동 스냅샷을 만들고 `available`까지 기다린다(dev RDS는 자동 백업 1일·삭제 보호 꺼짐).
   ```
   aws rds create-db-snapshot --region ap-northeast-2 --db-instance-identifier <DB 인스턴스> --db-snapshot-identifier <이름>
   aws rds wait db-snapshot-available --region ap-northeast-2 --db-snapshot-identifier <이름>
   ```
3. 터널(별도 터미널, 끝날 때까지 열어 둠)
   ```
   aws ssm start-session --region ap-northeast-2 --target <backend 인스턴스> --document-name AWS-StartPortForwardingSessionToRemoteHost --parameters host=<RDS 엔드포인트>,portNumber=5432,localPortNumber=55440
   ```
4. 설정 파일(저장소 밖). `DB_URL`의 호스트·포트는 RDS 주소가 아니라 **터널 입구 `localhost:55440`**으로 바꾸고 DB 이름은 그대로 둔다.
   ```
   DB_URL=jdbc:postgresql://localhost:55440/<DB 이름>
   DB_USERNAME=<계정>
   DB_PASSWORD=<비밀번호>
   S3_BUCKET=naeil-dev-images-775f66c004ef736927d9019a30
   S3_REGION=ap-northeast-2
   IMAGE_PUBLIC_BASE_URL=https://naeil-market.kro.kr
   ```
5. 사전 점검(읽기 전용): Flyway 버전, 시드 `loginId`·사업자번호가 이미 있는지, 기존 상품과 이름 겹침, 시드 세부 카테고리 11개가 있는지.
6. `--dry-run` → 적재(`--api-base https://naeil-market.kro.kr`, 기업 계정은 dev 가입 API로 생김) → 한 번 더 실행해 행 지문이 같은지 본다.
7. dev 화면 확인: 기업 로그인 후 상품 관리·등록 건, 소비자 목록·상품 상세, 운영자 심사 목록(승인 대기). 이미지가 모두 열리는지.
8. 터널을 닫고, 임시로 넣은 자격 증명과 설정 파일을 지운다. Jira에 실행 시각·행 수·검사 결과·지문을 남긴다.

### 되돌리기
- 2번 스냅샷으로 복원하는 것이 가장 확실하다(복원은 새 인스턴스로 만들어지므로 backend 접속 정보를 바꾸는 작업이 따른다. infra와 함께 한다).
- 배포 뒤 조회·가상 주문이 쌓이면 진열 상품 행은 FK 때문에 지울 수 없다.

### 2026-11-12 실행 결과
- 스냅샷 `naeil-dev-before-roc308-20261112`(17:04 KST) 뒤 17:13 KST에 적재.
- 사전 점검: Flyway V14, 시드 `loginId`·사업자번호 중복 0, 기존 상품(11/10 데이터 406개)과 이름 겹침 0, 시드 카테고리 11개 모두 있음(ID가 로컬과 같음).
- 두 번 실행 모두 검사 문제 0건, 행 지문 `270ba8ae2c203b92`(로컬·임시 DB 검증과 같음). 기업 5 · 등록 건·수정본·검사·심사 각 25 · 진열 20, 심사 승인 20 · 대기 3 · 반려 2. 이미지는 이미 있어 업로드 없음.
- dev API: 시드 기업 5곳 로그인 200, 상품 관리 4개씩, 등록 건 5개씩 상태대로, 대표 이미지 20장 200. 소비자 목록·상품 상세·운영자 심사 목록은 dev 화면에서 사용자가 확인했다.
- 적재하는 동안 QA `Test dev` 워크플로(dev 대상 api-tests·e2e)가 `qa_*` 기업과 `[QA]` 상품을 만들고 진열 상품을 내렸다. QA 방침(qa `docs/test-env.md` "dev 서버 대상")대로 남는 데이터이고 시드와 무관하다. 운영자 심사 목록에 남은 QA 진열 요청 정리는 QA와 따로 정한다.

