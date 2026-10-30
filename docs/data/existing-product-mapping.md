# 기존 상품 적재 형식

수집한 기존 상품을 backend `product`·`productImage`·`category` 표에 넣을 때의 필드 매핑과 표기 규칙이다.

- 관련: Jira ROC-154 · 후속 ROC-120(가져오기), ROC-122(재실행 중복 방지) · 수집 기준: [기존 상품 수집처와 수집 기준](../adr/2026-10-30-existing-product-source.md)
- 기준 스키마: backend `develop`의 Flyway `V1__init_schema.sql` ~ `V4__age_group_five_groups.sql` (2026-10-30 확인)

## 1. 적재 대상

다음을 모두 만족하는 상품만 넣는다.

1. 서비스 세부 카테고리(depth 3)가 확정됐다. 자동 분류 신뢰도가 0.8 이상이거나 사람이 정답 라벨을 달았다.
2. 분류 결과가 "해당 없음"이 아니다.
3. 수집 제외 규칙(유통사 전용 상품, 델리·즉석조리 등)에 걸리지 않는다.
4. 단일 상품이다. 상품명으로 묶음 상품을 판별해 뺀다.
   - 여러 개입: 곱하기 뒤 수량(`120G*5`, `x 12입`)이나 수량+단위(`4번들`, `8봉입`, `3봉`, `30개`)가 2 이상
   - 기획·세트: `+`, `세트`, `N종`, `기획`, `모음`
   - 수량 1 표기(`1봉`, `1개`)와 `N인`, `N인분`, `N개월`은 수량으로 보지 않는다. 한 포장에 여러 인분이 든 상품은 단일 상품이다.
5. 중분류당 100개 상한 안에 든다. 넘으면 세부 카테고리별 상품 수 비율대로 리뷰 수 순으로 남긴다. 이미지를 전처리한 상품은 항상 남긴다.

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
| `description` | text | 소개문 (ROC-163에서 작성). 작성 전에는 빈 문자열 |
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
- V1은 `"naverCategoryCode"`가 null을 허용한다. NOT NULL·UNIQUE 적용과 시드 마이그레이션은 ROC-155에서 정한다.

## 확인 필요

- `keywords`를 채울지와 방법 (상품명에서 뽑기, 생성 등)
- V5 원본 식별자 컬럼 추가 여부 (BE 협의)
- 오브젝트 저장소 연결 후 `storageKey` 규칙 유지 여부
