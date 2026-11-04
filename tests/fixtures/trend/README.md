# 트렌드 해석 요청 사례

ROC-88. 트렌드 해석(AI 작업 2) 입력을 사례별로 모아 둔 테스트 데이터다. `oneLiner`·`category`를 뺀 나머지가 `POST /ai/v1/idea-analyses/{jobId}/naver-results` 본문이다(`tests/trend_helpers.py`의 `naver_part()`). 한 줄 소개·카테고리는 1차 분석 접수(`phase_one_body()`)에 쓴다.
형식은 1차 분석 흐름 ADR 초안(2026-11-03, 11-04 고침) 4절 "요청"을 따른다. 백엔드가 3절 네이버 조회 결과로 만드는 모양이다.

- `groups`: `elements` 그룹 1개(식품 분야 한 요청, 재료·형태·상품 종류) + `compound` 그룹(상품 종류마다 0~1개, 세부 카테고리에서 확인한 합성어)
- `searchVolume[].kind`: `element`·`combination`·`compound`

## 출처

- 주별 값(`weekly`)은 2026-11-04 네이버 쇼핑인사이트 실측값(기간 2026-09-07~2026-11-01, 주 단위)이다. 재료·형태는 식품 분야, 합성어는 세부 카테고리 분야 값 그대로다.
- **합성한 값**
  - 성별·연령 행(`gender`·`age`)은 실측 때 저장한 응답에서 가져온 값이다.
  - 상품 종류 항목(`type: product`)의 주별 값은 세부 카테고리에서 실측한 값에 0.04를 곱했다. 식품 한 요청에 넣어 조회한 값이 아니라, 상품 종류의 식품 비중이 구조적으로 작다는 모양을 흉내 낸 것이다. `single-element.json`은 곱하지 않았다.
  - `all-failed.json`·`no-data.json`·`partial-failure.json`은 `realistic.json`에서 상태만 바꿨다.
  - `ranked.json`의 합성어 그룹은 상품 낱말 "아이스크림"과 함께 조회한 실측 응답(같은 요청)에서 합성어 4개만 골라, 합성어 최댓값(찰떡아이스크림)이 100이 되게 다시 맞췄다. 합성어끼리의 비율과 4주 변화율은 실측과 같다. 기존 상품 이름 "찰떡아이스"는 쓰지 않는다(2026-11-04).
- 검색 수(`searchVolume`)는 검색광고 실측값 그대로다. 서버는 `"< 10"`을 추정해 더하지 않고 `"175회 이상"`, `"20회 미만"`으로 낸다.
- 요소 종류(`type`)는 `product`·`ingredient`·`form`·`unknown`이다(ADR 초안 2절). `flavor`는 없다.

## 사례

| 파일 | 한 줄 소개 | 확인하는 것 |
|---|---|---|
| `realistic.json` | 트러플 향을 더한 짜장 봉지라면 | 식품 분야 트러플(상승)·짜장(하락)·봉지라면(상품 종류). 합성어 트러플라면(6주, 클릭 적음)·짜장라면(8주). 조합 트러플짜장. 유의할 점 DOWN·WEAK_IN_PRODUCT |
| `partial-failure.json` | 같음 | 짜장 조회만 `failed`(`TIMEOUT`). 짜장 합성어는 없다. 유의할 점 MISSING |
| `all-failed.json` | 같음 | 모든 요소 `failed`, `compound` 그룹 없음. LLM을 부르지 않고 고정 문장으로 끝난다 |
| `no-data.json` | 같음 | 모든 요소 `no_data`(`type: unknown`) |
| `sparse.json` | 닭가슴살로 만든 매콤한 냉동 피자 | 냉동(식품 안 비중 1% 미만, `lowInterest`), 합성어 닭가슴살피자 2주(값 적음)로 WEAK_IN_PRODUCT, 냉동피자 8주 |
| `ranked.json` | 단호박 고구마 밤을 넣은 영양 찰떡 아이스크림 | 재료 4개·합성어 4개(순위 비교, 찰떡아이스크림 1위·내림), 합성어 값이 적거나 없음, 내리는 요소, 조합 월 검색 20회 미만 |
| `single-element.json` | 쫄깃한 떡볶이 | 요소 1개: 순위 사실 없음, 해석 칸 1개, `compound` 그룹 없음 |

- `tests/trend_helpers.py`의 `element()`·`compound()`·`request_body()`로 값을 직접 만든 요청도 테스트에 쓴다.
