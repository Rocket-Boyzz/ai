# 기존 상품 적재 형식

수집한 기존 상품을 backend `product`·`productImage`·`category` 표에 넣을 때의 필드 매핑과 표기 규칙이다.

- 관련: Jira ROC-154 · 후속 ROC-122(재실행 중복 방지) · 수집 기준: [기존 상품 수집처와 수집 기준](../adr/2026-10-30-existing-product-source.md)
- 기준 스키마: backend `develop`의 Flyway `V1__init_schema.sql` ~ `V12__category_seed.sql` (2026-11-09 확인). 전체 중량 칸은 `V8__product_total_amount.sql`

## 1. 적재 대상

다음을 모두 만족하는 상품만 넣는다.

1. 서비스 세부 카테고리(depth 3)가 확정됐다. 자동 분류 신뢰도가 0.8 이상이거나 사람이 정답 라벨을 달았다.
2. 분류 결과가 "해당 없음"이 아니다.
3. 수집 제외 규칙(유통사 전용 상품, 델리·즉석조리 등)에 걸리지 않는다. 가격과 대표 이미지가 있다.
4. 다른 상품을 묶은 기획·세트가 아니다. 상품명에 `+`, `세트`, `N종`, `기획`, `모음`이 있으면 뺀다.
   같은 상품 여러 개입(`120G*5`, `65G*6` 등)과 한 포장에 여러 인분이 든 상품은 묶음 그대로 넣는다(ROC-224).
   가격은 묶음 가격 그대로 두고, 카테고리 가격 비교는 전체 중량 기준 100g(ml)당으로 한다(4절 전체 중량).
   단, `N번들`처럼 표기된 무게가 전체인지 한 봉인지 알 수 없는 상품은 넣지 않는다.
5. 같은 상품이 두 수집처에 모두 있으면 하나만 넣는다. 맛·용량만 다른 같은 상품줄은 서로 다른 상품으로 넣는다(ROC-160).
6. 중분류당 100개 상한 안에 든다. 넘으면 세부 카테고리별 상품 수 비율대로 리뷰 수 순으로 남긴다. 이미지를 전처리한 상품은 항상 남긴다.

## 2. 수집 원천 필드

정규화한 수집 레코드 한 건의 필드다.

| 필드 | 형식 | 설명 |
| --- | --- | --- |
| `source` | text | 출처 사이트 도메인 |
| `sourceProductId` | text | 출처 사이트의 상품 ID |
| `name` | text | 상품명 원문 (브랜드·용량 포함) |
| `brand` | text | 브랜드 (없을 수 있음) |
| `price` | integer | 수집 시점 판매가(원) |
| `imageUrl` | text | 대표 이미지 URL |
| `sourceCategoryPath` | text[] | 출처 사이트의 카테고리 경로 |
| `reviewCount`, `rating` | integer, number | 리뷰 수, 평점 (중분류 상한 순위에 씀) |
| `categoryCode` | text | 분류 결과 네이버 쇼핑 세부 카테고리 코드 |

## 3. product

| 컬럼 | 값 | 규칙 |
| --- | --- | --- |
| `id` | uuid | `uuid5(고정 네임스페이스, "{source}:{sourceProductId}")`. 같은 원본은 항상 같은 ID (5절) |
| `productType` | `'existing'` | 기존 상품 |
| `categoryId` | integer | `categoryCode`와 같은 `category."naverCategoryCode"`(depth 3)의 `id` |
| `companyId` | null | 기존 상품은 기업과 연결하지 않는다 (V1 check) |
| `name` | text | 4절 상품명 규칙 |
| `price` | integer | 원 단위 정수, 0보다 크다. 수집 시점 판매가(행사가 반영) |
| `unitLabel` | text | 4절 용량 표기 규칙 |
| `totalAmount` | numeric | 4절 전체 중량 규칙. 묶음은 합계. 모르면 null |
| `amountUnit` | text | `g` 또는 `ml`. `totalAmount`와 둘 다 있거나 둘 다 null (V8 CHECK) |
| `description` | text | 소개문. 맛·식감 중심 2문장, 작성 기준은 [수집 기준 ADR](../adr/2026-10-30-existing-product-source.md) 결정 7. 아직 없거나 검사에 걸린 상품은 빈 문자열 |
| `keywords` | text[] | 빈 배열 (채우는 방법은 확인 필요) |
| `mainProductImageId` | uuid | 아래 `productImage.id` |
| `publishedProductRevisionId` | null | 기존 상품은 수정본이 없다 |
| `status` | `'listed'` | 기본값 |
| `listedAt`, `createdAt`, `updatedAt` | 기본값 | 다시 적재해 값이 바뀌면 `updatedAt = now()` |

## 4. 표기 규칙

### 상품명과 브랜드

- 이미지를 전처리한 상품(시연 대표 카테고리 라면·스낵과자·밀키트 각 30개)은 **일반 명칭**을 쓴다.
  - 브랜드명과 상표로 쓰인 상품명은 빼고, 음식을 설명하는 말은 남긴다. 예: "OO 신라면" → "매운 소고기 라면", "마포식 쌀떡볶이"는 그대로
  - 이미지에서도 브랜드를 지웠으므로 이름을 맞춘다.
- 그 밖의 상품은 **원래 이름**을 쓰고, 끝의 용량 표기만 떼어 `unitLabel`로 옮긴다.

### 용량 표기 (`unitLabel`)

상품명 끝의 괄호 안 용량, 또는 괄호 없이 끝에 붙은 용량을 떼어 쓴다.

| 원문 | `name` | `unitLabel` |
| --- | --- | --- |
| `○○ 라면 (120G*5)` | `○○ 라면` | `120g×5` |
| `○○ 스낵 (41G*4입)` | `○○ 스낵` | `41g×4입` |
| `○○ 짬뽕 (2인분) (652G)` | `○○ 짬뽕 (2인분)` | `652g` |
| `○○ 부대찌개 1.467kg` | `○○ 부대찌개` | `1.467kg` |
| `○○ 음료 (500ML*6)` | `○○ 음료` | `500ml×6` |
| `○○ 오징어 (300G/팩)` | `○○ 오징어` | `300g/팩` |
| `○○ 케이크 (EA)` | 그대로 | `1개` |

- 단위는 소문자로 쓴다(`g`, `kg`, `ml`). 리터는 `L`. 곱하기는 `×`.
- 숫자가 없는 괄호(`(EA)`)나 월령(`(12개월이상)`)은 용량으로 보지 않는다. 용량을 찾지 못하면 `1개`.

### 전체 중량 (`totalAmount`, `amountUnit`)

같은 용량 표기에서 상품 전체의 중량을 읽는다. 카테고리 가격 통계(100g·100ml당 가격)에 쓴다. 산식은 [카테고리 가격 참고 통계](category-price-stat.md).

| 원문 | `unitLabel` | `totalAmount` | `amountUnit` |
| --- | --- | --- | --- |
| `○○ 라면 (120G*5)` | `120g×5` | `600` | `g` |
| `○○ 컵라면 (65G*6)` | `65g×6` | `390` | `g` |
| `○○ 아이스바 (75ML*8)` | `75ml×8` | `600` | `ml` |
| `○○ 부대찌개 1.467kg` | `1.467kg` | `1467` | `g` |
| `○○ 오징어 (300G/팩)` | `300g/팩` | `300` | `g` |
| `○○ 밀키트` (용량 표기 없음) | `1개` | null | null |

- `×N`·`×N입`·`×N봉`·`×N개`·`×N팩`은 곱한다. kg은 g, L은 ml로 바꾼다. 개수는 따로 저장하지 않는다.
- 중량을 알 수 없는 상품
  - 용량 표기가 없으면 상품은 넣고 `totalAmount`·`amountUnit`을 null로 둔다. 카테고리 가격 통계에서는 빠진다.
  - `N번들`처럼 표기된 무게가 전체인지 한 봉인지 알 수 없으면 상품을 넣지 않는다(1절 4).
- 2026-10-29 수집분 적재 408개 중 중량 없음 2개(0.5%, 모두 밀키트 66개 중 2개), 묶음(`×N`) 79개. `N번들` 2개는 넣지 않았다.

## 5. productImage

| 컬럼 | 값 | 규칙 |
| --- | --- | --- |
| `id` | uuid | `uuid5(고정 네임스페이스, "{source}:{sourceProductId}:{variant}")`. `variant`는 `original` 또는 `preprocessed` |
| `companyId` | null | 기업 업로드 이미지만 기업과 연결한다 |
| `imageType` | `'internal'` | 서비스가 준비한 이미지 |
| `storageKey` | text | `product-images/{imageId}.{확장자}` |
| `mimeType` | text | 파일 내용으로 판별: `image/jpeg`, `image/png`, `image/webp` |
| `byteSize` | integer | 파일 크기(byte), 0보다 크다 |

- 전처리한 상품은 전처리 이미지(png), 나머지는 수집한 대표 이미지(jpg)를 쓴다.
- 오브젝트 저장소를 붙이기 전에는 같은 `storageKey` 경로로 로컬에 둔다.

## 6. 원본 식별자와 재적재

- V1 `product`에는 출처와 원본 상품 ID를 담는 컬럼이 없다.
- 지금은 `product.id`·`productImage.id`를 출처와 원본 상품 ID로 만든 uuid5로 정해 `id` 기준으로 upsert한다.
  - 같은 데이터를 다시 적재해도 행이 늘지 않는다.
  - 적재 대상에서 빠진 상품(라벨 변경, 상한 초과)은 지우고, 어느 상품도 쓰지 않는 이미지 행도 지운다.
- **제안**: 원본을 DB에서 바로 추적할 수 있게 마이그레이션(V5)으로 `product`에 아래 컬럼을 더한다. BE와 협의가 필요하다.
  - `"sourceSite" text`, `"sourceProductId" text`, `unique ("sourceSite", "sourceProductId")`
  - 기존 상품만 값이 있고, 테스트 상품(`upcoming`)은 null이다.

## 7. category

- 적재는 `naverCategoryCode`로 세부 카테고리를 찾으므로, depth 3 카테고리 전부에 코드가 있어야 한다.
- V11에서 `"naverCategoryCode"`에 NOT NULL·UNIQUE가 걸렸고, V12가 카테고리를 시드한다(ROC-155).

## 확인 필요

- `keywords`를 채울지와 방법 (상품명에서 뽑기, 생성 등)
- V5 원본 식별자 컬럼 추가 여부 (BE 협의)
- 오브젝트 저장소 연결 후 `storageKey` 규칙 유지 여부
