# AI 인사이트 입력 명세 (backend → AI)

backend가 AI 인사이트를 요청할 때 AI 서버에 넘기는 집계·서버 판정의 경로, 필드 이름, 값 규칙, 인증을 정한다.

- 상태: **확정** (2026-11-04). BE 문주현 확인(Jira ROC-94 댓글, ROC-187 기준). 공통 ADR-030의 미정 항목(입력 경로·필드 이름·서비스 간 인증·0명 고객군 표기)을 닫는 초안은 따로 만든다(Confluence는 확인 후 반영).
- 관련: Jira ROC-94 · 선행 ROC-92(완료), ROC-138(backend PR #115, 2026-11-04 병합) · 함께 보는 일 ROC-93(수치 검사), ROC-95(소표본 검사), ROC-161(카테고리 비교 범위) · ROC-239(고객군 비교값 반영, backend ROC-212 PR #152 병합) · ROC-236(다른 테스트 상품 평균 반영, backend ROC-235, 공통 ADR-060)
- 근거: 공통 ADR-001·016·025·029·030·037·039·040·042·043·058, AI 서버 API 명세서 §3·§6·§8, 요구사항 AIR-005·009·010, `docs/metrics/dashboard-metrics.md`(ROC-157, PR #57)
- 기준 코드: backend `develop`(PR #115 병합 후, `ProductMetricsResponse.Proposed`, `docs/adr/2026-11-03-dashboard-judgements.md`)·backend PR #124(AI 서버 호출 클라이언트), ai `develop`(`app/tools/metrics.py`의 `to_agent_input`)

## 1. 요약

1. **전달 방식:** backend가 `POST /ai/v1/insights` 요청 본문의 `input`에 AI 입력을 담아 보낸다. AI 서버는 backend를 다시 부르지 않는다.
2. **만드는 곳:** `input`은 backend가 대시보드 지표 응답과 같은 계산으로 만든다. AI 서버는 값을 고치거나 계산하지 않고 그대로 프롬프트와 검사에 쓴다(ADR-030).
3. **형식:** 바깥 필드는 영문 camelCase다. 지표는 `metrics` 하나에 `한국어 지표 이름 → 값`으로 펼친다. 비율은 퍼센트다.
4. **값이 없을 때:** 분모가 0이라 값이 없는 지표(조회자 0명 고객군의 전환율 등)는 키를 넣지 않는다. 0으로 채우지 않는다.
5. **인증:** AI 서버가 backend를 부르지 않으므로 이 API만을 위한 새 인증은 없다. backend → AI 서버는 모든 AI API에 공통인 Bearer 토큰이다(7절, ROC-193).

## 2. 전달 방식

```
브라우저 → POST /api/v1/company/products/{productId}/insights   (backend: 권한·NO_DATA 확인)
backend  → 대시보드와 같은 계산으로 input 생성
backend  → POST /ai/v1/insights { productId, from, to, unit, input }   (AI: 202 + jobId)
AI 서버  → input으로 리포트 생성 → 검사 → 작업 결과
```

- 1차 분석의 트렌드 해석(ROC-88, `POST /ai/v1/idea-analyses/{jobId}/naver-results`)과 같은 방식이다. 거기서도 backend가 네이버 값을 조회해 요청 본문으로 넘긴다(ADR-025).
- 대시보드와 리포트가 같은 시점의 같은 값을 본다. backend는 대시보드 지표와 같은 트랜잭션·같은 코드로 `input`을 만든다.
- AI 서버에는 backend 주소·인증 정보가 필요 없다. backend에 AI 전용 내부 API를 열지 않아도 된다.

**고려한 대안**

- **AI 서버가 backend AI 전용 API를 부름(pull):** AI 서버 API 명세서 §8의 `get_aggregated_metrics` 도구 모양에 가깝다. 하지만 AI → backend 방향 인증, 브라우저에서 닫힌 내부 경로, AI 서버의 backend 주소 설정이 새로 필요하다. 인사이트 하나에 서버를 한 번 더 왕복하고, 접수 시점과 조회 시점의 값이 달라질 수 있어 택하지 않았다.
- **AI 서버가 대시보드 응답을 받아 바꿈:** ADR-030에서 택하지 않았다(지표 이름을 두 곳에서 맞춰야 함).

## 3. 요청 본문 `POST /ai/v1/insights`

| 필드 | 타입 | 필수 | 내용 |
| --- | --- | --- | --- |
| `productId` | string(UUID) | 필수 | 로그·추적용. 지금과 같다 |
| `from`, `to` | string(YYYY-MM-DD) | 필수 | 고른 기간(Asia/Seoul, 양 끝 포함). 지금과 같다 |
| `unit` | `week` | 필수 | 인사이트는 늘 `week`다(ADR-040, 인사이트 탭). 서버 판정의 기간 추이도 주 칸으로 계산한다 |
| `input` | object | 필수 | AI 입력. 아래 표 |

`input`

| 필드 | 타입 | 필수 | 내용 | 원천(대시보드 응답) |
| --- | --- | --- | --- | --- |
| `range.from`, `range.to` | string | 필수 | 고른 기간 | `range.from`·`range.to` |
| `range.unitLabel` | `"주"` | 필수 | 지표 이름 앞의 칸 단위 | `range.unit` |
| `range.timezone` | string | 필수 | `"Asia/Seoul"` | `range.timezone` |
| `collectionBasis` | string | 필수 | 수집 기준 문장(FR-038) | `collection.basis` |
| `smallSampleRule` | string | 필수 | `"고유 조회자 30명 미만"`. 숫자는 설정값으로 만든다 | 설정 |
| `smallSample` | boolean | 필수 | 상품 전체가 소표본인지(ADR-039) | `core.smallSample` |
| `metrics` | object | 필수 | `한국어 지표 이름 → 숫자`. 4절·5절 | `core`·`trend`·`segments`·`proposed` |
| `smallSampleGroups` | string[] | 필수 | 소표본 고객군 이름(4절 이름 규칙). 없으면 `[]` | `segments.*[].smallSample` |
| `keyTargetGroups` | string[] | 필수 | 핵심 타깃 후보 고객군 이름(4절 이름 규칙). 전환율 높은 순(1위가 맨 앞, 같으면 연령대 → 성별 → 연령대×성별). 없으면 `[]` | `proposed.keyTargetGroups` |
| `keyTargetGap` | object | 선택 | 핵심 타깃 1·2위 전환율 차이 판정 `{ "code": "close" \| "distinct" }`. `close`는 차이가 기준 1%p 미만(동률 포함), `distinct`는 1%p 이상(공통 ADR-058). 차이 값은 `metrics`의 `핵심 타깃 1·2위 전환율 차이(%p)`다. **후보가 2개 미만이면 키를 넣지 않는다**(`null`이 아니다). AI 서버는 `code`가 두 값이 아니면 400 `INVALID_INPUT`, `null`은 키 없음과 같게 본다(ROC-239) | `proposed.keyTargetGap.code` |
| `judgements` | object[] | 필수 | 서버 판정 카드. 대시보드 응답과 같은 모양 그대로. 6절 | `proposed.judgements` |

- 개인 단위 데이터(소비자 ID, 개별 이벤트)는 넣지 않는다(AIR-010). 모르는 필드는 AI가 버리고, 남은 문자열에 이메일·전화번호·UUID 형태가 있으면 AI가 400 `INVALID_INPUT`으로 거절한다(ROC-96).
- 상품명·기업 입력 문장은 넣지 않는다. 문자열에 든 프롬프트 태그(`<집계>` 등)는 AI가 지운다(ROC-96).
- 화면 전용 값(`tone`을 뺀 나머지 표시 문구, `trend[].days`, `previous`)은 넣지 않아도 된다. `previous`는 `trend`의 끝에서 두 번째 칸과 같은 값이라 뺀다.

### 예

ai `app/tools/sample_metrics.py`의 고정 예시 수치(고유 조회자 100명, 고유 가상 구매자 15명)를 이 형식으로 옮긴 것이다. 지표는 일부만 적었다.

```json
{
  "productId": "3f2b8c1e-7d4a-4c9e-9b1a-2e6f5d8c0a17",
  "from": "2026-10-20",
  "to": "2026-11-02",
  "unit": "week",
  "input": {
    "range": { "from": "2026-10-20", "to": "2026-11-02", "unitLabel": "주", "timezone": "Asia/Seoul" },
    "collectionBasis": "로그인한 소비자의 상세 조회·가상 구매",
    "smallSampleRule": "고유 조회자 30명 미만",
    "smallSample": false,
    "metrics": {
      "조회 수": 130,
      "가상 구매 수": 17,
      "고유 조회자 수": 100,
      "고유 가상 구매자 수": 15,
      "가상 구매 전환율(%)": 15,
      "가상 구매 전환율 95% 구간 하한(%)": 9.3,
      "가상 구매 전환율 95% 구간 상한(%)": 23.3,
      "2026-10-19 주 고유 조회자 수": 32,
      "2026-10-19 주 고유 가상 구매자 수": 4,
      "2026-10-19 주 가상 구매 전환율(%)": 12.5,
      "2026-10-19 주 가상 구매 전환율 95% 구간 하한(%)": 5,
      "2026-10-19 주 가상 구매 전환율 95% 구간 상한(%)": 28.1,
      "연령대 10대 고유 조회자 수": 0,
      "연령대 10대 고유 가상 구매자 수": 0,
      "연령대 20대 고유 조회자 수": 40,
      "연령대 20대 고유 가상 구매자 수": 8,
      "연령대 20대 가상 구매 전환율(%)": 20,
      "연령대 20대 가상 구매 전환율 95% 구간 하한(%)": 10.5,
      "연령대 20대 가상 구매 전환율 95% 구간 상한(%)": 34.8,
      "연령대 20대 전체 대비 배수(배)": 1.33,
      "연령대·성별 20대·여 고유 조회자 수": 24,
      "연령대·성별 20대·여 고유 가상 구매자 수": 6,
      "연령대·성별 20대·여 가상 구매 전환율(%)": 25,
      "연령대·성별 20대·여 전체 대비 배수(배)": 1.67
    },
    "smallSampleGroups": ["연령대 10대", "연령대 40대", "연령대·성별 20대·여"],
    "keyTargetGroups": [],
    "judgements": [
      {
        "key": "sample",
        "label": "표본 충분도",
        "judgement": { "code": "judgeable", "tone": "positive", "label": "판정 가능" },
        "basis": "고른 기간의 고유 조회자 100명입니다. 30명 미만은 판정 보류, 30~99명은 예비, 100명 이상은 판정 가능입니다."
      },
      {
        "key": "trend",
        "label": "기간 추이",
        "judgement": { "code": "insufficient", "tone": "neutral", "label": "판정 보류" },
        "basis": "첫 주 또는 마지막 주의 고유 조회자가 30명 미만이라 판정하지 않습니다."
      },
      {
        "key": "target",
        "label": "핵심 타깃",
        "judgement": { "code": "none", "tone": "neutral", "label": "후보 없음" },
        "basis": "조회자 30명 이상, 전체 전환율 대비 1.2배 이상, 95% 구간 하한이 전체 전환율(15.0%)보다 높은 고객군이 없습니다."
      }
    ]
  }
}
```

- `연령대 10대`는 조회자 0명이라 전환율·구간·배수 키가 없다(5절). 소표본 목록에는 들어간다.
- 후보가 없어 `keyTargetGap`과 `핵심 타깃 1·2위 전환율 차이(%p)`가 없다. 후보가 2개 이상인 입력은 `tests/fixtures/insight/key-target-close-input.json`(close)·`key-target-distinct-input.json`(distinct)에 있다.
- `judgement.code`·`tone` 값은 backend `ProposedMetricsBuilder`·`JudgementTone`을 따른다. 위 `tone` 값은 예시다.

## 4. 지표 이름 규칙

지표 이름은 backend가 만든다(ADR-030). AI 서버는 이름을 코드에 박아 두지 않고, 리포트가 인용한 이름이 `metrics`에 있는지와 값이 같은지만 본다(ROC-93). 처음 이름은 지금 ai `to_agent_input`과 평가 사례(ROC-91)가 쓰는 이름을 그대로 쓴다.

**이름 = `{앞말} {지표}`**. 앞말이 없으면 지표만 쓴다.

| 앞말 | 형식 | 예 |
| --- | --- | --- |
| 상품 전체 | 없음 | `고유 조회자 수` |
| 추이 칸 | `{period} {unitLabel}` (period = 칸 시작일) | `2026-10-19 주 고유 조회자 수` |
| 연령대 | `연령대 {group}` | `연령대 50대+ 가상 구매 전환율(%)` |
| 성별 | `성별 {group}` | `성별 여 고유 조회자 수` |
| 연령대×성별 | `연령대·성별 {group}` | `연령대·성별 30대·여 고유 가상 구매자 수` |

`smallSampleGroups`·`keyTargetGroups`의 고객군 이름도 같은 앞말(`연령대 20대`, `성별 여`, `연령대·성별 20대·여`)을 쓴다. 소표본 검사(ROC-95)가 앞말로 지표를 찾는다.

| 지표 | 상품 전체 | 추이 칸 | 연령대·성별 | 연령대×성별 | 원천 |
| --- | --- | --- | --- | --- | --- |
| `조회 수` | ○ | ○ | | | `core.views`, `trend[].views` |
| `가상 구매 수` | ○ | ○ | | | `core.purchases`, `trend[].purchases` |
| `고유 조회자 수` | ○ | ○ | ○ | ○ | `uniqueViewers` |
| `고유 가상 구매자 수` | ○ | ○ | ○ | ○ | `uniqueBuyers` |
| `가상 구매 전환율(%)` | ○ | ○ | ○ | ○ | `conversionRate`, `trend[].conversionRate`, `segments.*[].rate` |
| `가상 구매 전환율 95% 구간 하한(%)`, `… 상한(%)` | ○ | ○ | ○ | | `proposed.conversionInterval`, `trendIntervals`, `segmentIntervals` |
| `고유 노출자 수`, `노출 대비 조회율(%)` | ○ | | | | `proposed.impression` |
| `테스트 상품 100{g·ml}당 가격(원)` | ○ | | | | `proposed.pricePosition.unitPrice` |
| `카테고리 100{g·ml}당 가격 중앙값(원)`, `… 25% 값(원)`, `… 75% 값(원)` | ○ | | | | `proposed.pricePosition.medianPrice`·`p25Price`·`p75Price` |
| `카테고리 중앙값 대비 가격 차이(%)` | ○ | | | | `proposed.pricePosition.diffRate` |
| `같은 카테고리 기존 상품 평균 가상 구매 전환율(%)`, `기존 상품 대비 상대 반응(배)` | ○ | | | | `proposed.categoryBaseline.conversionRate`·`ratio`(공통 ADR-049·050) |
| `같은 카테고리 다른 테스트 상품 평균 가상 구매 전환율(%)`, `같은 카테고리 다른 테스트 상품 평균 고유 조회자 수` | ○ | | | | `proposed.categoryBaseline.testProducts.conversionRate`·`uniqueViewers`(공통 ADR-060 결정 3, backend ROC-235). 기존 상품 평균 바로 뒤 |
| `전체 대비 배수(배)` | | | ○ | ○ | `proposed.segmentRatios[].ratio`(공통 ADR-058). 그 칸의 전환율·구간 바로 뒤 |
| `핵심 타깃 1·2위 전환율 차이(%p)` | ○ | | | | `proposed.keyTargetGap.diff`(공통 ADR-058). 앞말 없음, 마지막 고객군 지표 뒤 |

- **단위는 이름 끝에 둔다.** 비율 `(%)`, 퍼센트포인트 `(%p)`, 금액 `(원)`, 배수 `(배)`. 사람 수는 `…자 수`, 건수는 `조회 수`·`가상 구매 수`로 끝낸다. AI 수치 검사가 이름으로 단위를 정한다.
- 가격 단위(`g`·`ml`)는 `pricePosition.amountUnit`을 따른다(아이스크림은 `ml`).
- `전체 대비 배수(배)` = 고객군 전환율 ÷ 상품 전체 전환율(backend가 정확한 분수로 계산). 예: `연령대·성별 20대·여 전체 대비 배수(배)`, `연령대 20대 전체 대비 배수(배)`. `핵심 타깃 1·2위 전환율 차이(%p)` = 1위 전환율(%) − 2위 전환율(%)이라 늘 0 이상이다. AI 수치 검사는 `%p`를 `%`와 다른 단위로 보고, 이 지표는 낮다·높다 방향 검사를 하지 않는다(ROC-239).
- 카테고리 비교에는 기존 상품 평균과 다른 기업 테스트 상품 평균(`categoryBaseline.testProducts`)의 전환율·고유 조회자 수를 넣는다(공통 ADR-060 결정 3, 상태 제안. 전에는 ADR-050 결정 9로 넣지 않았다). 두 평균의 95% 구간(`conversionInterval`)은 화면에 보여 주기만 하고 넣지 않는다(ADR-057). `category` 판정은 그대로 기존 상품 평균하고만 비교한다.
- 다른 테스트 상품 평균은 참고 값이다. 리포트는 그 평균과의 비교로 우열·결론을 단정하지 않고, 그 평균의 고유 조회자가 소표본 기준(30명) 미만이면 표본이 적다는 점을 함께 밝힌다(공통 ADR-060 결정 4, ai ADR [2026-11-09 다른 테스트 상품 평균](../adr/2026-11-09-insight-test-product-average.md)).
- 이름을 바꾸거나 지표를 더하면 ai에 알려 준다. AI 코드는 그대로 동작하지만 프롬프트 예시와 평가 사례(ROC-91)를 고쳐야 한다.

## 5. 값 규칙

| 값 | 규칙 | 예 |
| --- | --- | --- |
| 비율 → 퍼센트 | 대시보드 응답 비율(소수 셋째 자리 HALF_UP, dashboard-metrics 6절) × 100. 다시 반올림하지 않는다 | `0.153` → `15.3`, `0.15` → `15` |
| 가격 차이 | `diffRate` × 100. 음수·100 초과 가능 | `0.118` → `11.8`, `-0.05` → `-5` |
| 배수 | 소수 둘째 자리 HALF_UP(ADR-037 `times`). 고객군 `전체 대비 배수(배)`도 같다 | `1.51` |
| 퍼센트포인트 | 1·2위 차이 `diff` × 100. 보이는 전환율끼리 뺀 값이라 다시 반올림하지 않는다 | `0.001` → `0.1`, `0.02` → `2` |
| 개수·금액 | 정수 그대로 | `130`, `1863` |
| 소수 끝 0 | JSON 숫자라 `15.0`과 `15`는 같은 값이다. AI 검사도 같게 본다 | |

**값이 없는 지표는 키를 넣지 않는다.** `null`도, `0`도 넣지 않는다.

| 경우 | 넣지 않는 키 | 그대로 넣는 키 |
| --- | --- | --- |
| 조회자 0명인 추이 칸·고객군 | 그 칸의 `가상 구매 전환율(%)`과 구간 | `고유 조회자 수` 0, `고유 가상 구매자 수` 0 |
| 노출 0명(`proposed.impression` null) | `고유 노출자 수`, `노출 대비 조회율(%)` | |
| 가격 위치 없음(`proposed.pricePosition` null) | 가격 지표 5개 | |
| 카테고리 비교 없음(`proposed.categoryBaseline` null: 세부 카테고리가 아니거나 고른 기간이 운영 기간과 겹치지 않음) | 비교 지표 2개 | |
| 기존 상품 평균 없음(`categoryBaseline.conversionRate` null: 기존 상품 고유 조회자 합 0) | 비교 지표 2개 | |
| 다른 테스트 상품 평균 없음(`categoryBaseline.testProducts` null: 같은 카테고리 다른 기업 2곳 미만) | 다른 테스트 상품 평균 지표 2개 | 기존 상품 평균 지표 |
| 기존 상품 평균이 0(`categoryBaseline.ratio` null) | `기존 상품 대비 상대 반응(배)` | `같은 카테고리 기존 상품 평균 가상 구매 전환율(%)` 0 |
| 고객군 배수 없음(`segmentRatios[].ratio` null: 그 칸 조회자 0명, 또는 상품 전체 전환율이 없거나 0) | 그 칸의 `전체 대비 배수(배)` | |
| 핵심 타깃 후보 2개 미만(`proposed.keyTargetGap` null) | `핵심 타깃 1·2위 전환율 차이(%p)`, `input.keyTargetGap` | |

- 이유: 값이 없는 지표를 리포트가 인용하지 못하게 한다. `0`은 "전환율 0%"로 읽혀 사실과 달라진다.
- 0명 고객군도 `smallSampleGroups`에 넣는다(30명 미만).
- **데이터 없음**(조회·구매 0건)이면 backend가 접수 단계에서 422 `NO_DATA`로 끝내고 AI 서버를 부르지 않는다(ADR-040 3-1). AI 서버도 `고유 조회자 수`가 0이거나 없으면 `NO_DATA`로 끝낸다(8절).
- 소표본이어도 요청한다. 리포트는 막지 않는다(ADR-039).
- **전환율이 구간 상한보다 클 수 있다.** 기간 안에 조회하지 않은 구매자가 섞이면 고유 가상 구매자 수가 고유 조회자 수보다 클 수 있다. backend는 이때 윌슨 구간만 구매자 수를 조회자 수로 잘라 계산한다(backend 임시 규칙). 그래서 `가상 구매 전환율(%)`(자르지 않은 값)이 `… 95% 구간 상한(%)`보다 클 수 있다.
  - 수치 검사는 인용한 값이 입력에 있는지만 보고 값끼리 크기를 비교하지 않아 영향이 없다.
  - 리포트가 "전환율이 구간 밖"처럼 해석하지 않게 하는 처리는 이 경우가 실제로 나오면 정한다.

## 6. 서버 판정 `judgements`

- 대시보드 응답 `proposed.judgements[]`를 바꾸지 않고 그대로 넣는다: `{ key, label, judgement: { code, tone, label }, basis }`.
- 5장(`sample`·`trend`·`target`·`category`·`price`)이다(backend ROC-199, 공통 ADR-029). 순서는 상관없다.
- 카드가 없으면 AI는 그 항목을 판정하지 않은 것으로 읽는다. 예: `category`가 없으면 리포트에 "기존 상품보다 반응이 높다·낮다"를 쓰지 않는다. 코드가 `insufficient`(판정 보류)인 카드도 카드가 없는 것과 같게 읽는다(ROC-207).
- `category`·`price` 코드(backend `JudgementLabels.java` 기준)와 AI가 리포트에 쓰는 말(`app/prompts/insight_system.md`, ROC-207):

  | key | code | tone | label | 뜻 | 리포트 |
  | --- | --- | --- | --- | --- | --- |
  | `category` | `higher` | positive | 높음 | 이 상품 전환율 95% 구간의 하한이 같은 세부 카테고리 기존 상품 평균보다 높다 | 기존 상품보다 반응이 높다고 쓸 수 있다 |
  | `category` | `lower` | caution | 낮음 | 구간 상한이 기존 상품 평균보다 낮다 | 기존 상품보다 반응이 낮다고 쓰고, 위험 요인으로 쓸 수 있다 |
  | `category` | `similar` | neutral | 비슷 | 구간이 기존 상품 평균과 겹쳐 높고 낮음을 판정하지 않는다 | 높고 낮음을 판정하지 않았다고 쓴다 |
  | `category` | `insufficient` | neutral | 판정 보류 | 기존 평균을 낼 수 없거나, 이 상품 또는 기존 상품의 고유 조회자가 30명 미만 | 카드 없음과 같다. 비교하지 않는다 |
  | `price` | `check_price` | caution | 가격 먼저 점검 | 카테고리 대비 반응이 낮고, 카테고리 중앙값 대비 가격 차이가 점검 기준(15%) 이상 | 가격을 먼저 점검해 볼 수 있다고 쓴다. 가격 위치를 설명할 수 있다. 가격 부담 가능성(단정하지 않음)과 가상 쇼핑몰 가격 실험을 쓸 수 있다. 얼마로 바꾸라고 쓰지 않는다 |
  | `price` | `no_signal` | neutral | 점검 신호 없음 | 반응이 낮지 않거나, 낮아도 가격 차이가 기준 미만 | 가격 조정·가격 실험을 권하지 않는다 |
  | `price` | `insufficient` | neutral | 판정 보류 | 카테고리 판정 보류, 또는 가격 위치를 낼 수 없다 | 카드 없음과 같다. 가격 조정·가격 실험을 권하지 않는다 |

- AI 검사(`judgement`)는 `category`가 없거나 `insufficient`일 때, `price`가 없거나 `check_price`가 아닐 때의 규칙만 본다. 가격을 얼마로 바꾸라고 정한 문장("2,000원 수준으로 낮추세요")은 판정과 상관없이 실패다. `trend`가 `falling`이 아니면(카드 없음 포함) 전환·반응이 하락·감소했다고 읽히는 문장도 실패다(ROC-218, ai ADR [2026-11-06 인사이트 추이 문구·핵심 타깃 후보·보수적 해석](../adr/2026-11-06-insight-trend-target-wording.md)). `higher`·`lower`·`similar`·`check_price`일 때 리포트가 판정과 반대인지는 아직 검사하지 않는다(ai ADR [2026-11-05 카테고리·가격 판정 카드](../adr/2026-11-05-insight-category-price-cards.md)).
- **핵심 타깃 카드(`target`)와 `keyTargetGap`(ROC-212·239, 공통 ADR-058):** `candidates`의 `label`은 `후보 {k}개`, `basis`는 `{후보 이름(앞말 없음, 전환율 높은 순)}: 조회자 30명 이상, 전체 전환율 대비 1.2배 이상, 95% 구간 하한이 전체 전환율({x}%)보다 높습니다.`이다. 후보가 2개 이상이면 끝에 `상위 두 후보의 전환율 차이가 기준 1%p 미만이라 근소합니다.`(close) 또는 `상위 두 후보의 전환율 차이가 기준 1%p 이상이라 차이가 있습니다.`(distinct)가 붙는다. 기준 숫자는 backend 설정 `key-target-close-gap`에서 만든다. 순위 숫자(1·2위)는 `basis`에 넣지 않는다.
  - AI는 판정을 `input.keyTargetGap.code`로 읽는다(`basis` 문장을 해석하지 않는다). close면 후보를 함께 쓰고, distinct면 1위(`keyTargetGroups` 맨 앞)를 중심으로 쓰되 "핵심 타깃 후보" 표현은 유지한다. `keyTargetGap`이 없으면 후보를 함께 쓴다(`app/prompts/insight_system.md`, ai ADR [2026-11-06](../adr/2026-11-06-insight-trend-target-wording.md) 결정 2-2).
  - 리포트는 `핵심 타깃 1·2위 전환율 차이(%p)` 값과 `basis`의 `1%p`를 `%p`로 인용할 수 있다. `0.3%`처럼 `%`로 쓰면 수치 검사에 실패한다. 글에 쓴 순위 표기(`1위`, `1·2위`)는 수치로 대조하지 않는다.
  - 판정 일치 검사(`judgement`)에 close·distinct 규칙은 넣지 않았다. 후보 밖 고객군 검사(`target`)는 그대로다.
- **다른 테스트 상품 평균(ROC-236):** 판정 카드는 없다. AI 검사는 두 지표가 없을 때 다른 테스트 상품·다른 기업과 비교한 문장을 실패시키고(`judgement`), 그 평균의 값을 인용하면 그 지표가 `evidence`에 있는지 본다(`numbers`). 그 평균의 표본이 적다는 문장은 이 상품 전체 표본이 부족하다는 말로 보지 않는다. 지표를 찾는 말은 `다른 테스트 상품`·`다른 기업`이라 이름을 바꾸면 ai에 알려 준다.
- AI는 `judgement.code`로 판정을 읽는다. `label`·`basis` 문구가 바뀌어도 AI 코드는 바꾸지 않아도 된다.
- **`basis`의 숫자:** 리포트는 `basis` 문장의 숫자를 인용할 수 있다. 그래서 `basis`에는 `metrics`에 있는 값이나 설정 기준값(30명·100명·1.2배 등)만 쓴다.
- **`basis`의 날짜:** `YYYY-MM-DD`로 쓴다. `MM-dd`(예: `10-19`)는 AI 수치 검사가 날짜가 아닌 숫자 두 개로 읽는다. backend #115에서 반영됐다(`2026-10-19 주`).
- **`basis`의 숫자를 AI가 어떻게 보나 (backend ADR 2026-11-03 확인 필요 항목에 대한 답):** AI 수치 검사는 `basis` 문장에서 뽑은 숫자를 모두 인용할 수 있는 값으로 본다(ai ADR 2026-11-02 결정 2-5). 그래서 아래도 그대로 통과한다.
  - "95% 구간"의 `95`: 응답·설정에 없는 고정 신뢰 수준이어도 `basis`에 있으면 인용할 수 있다.
  - 지표 이름 속 % 수치(`95% 구간`·`25% 값`·`75% 값`의 95·25·75)는 문장에서 바로 뒤에 `값`·`구간`이 올 때만 이름을 인용한 것으로 통과한다("75% 값은 2,400원"). 다른 자리의 75%는 실패다. 이름 속 다른 숫자(`100g`의 100 등)는 보지 않는다(ROC-207).
  - price basis가 되풀이하는 가격 차이 값("가격 차이 18.2%")도 인용할 수 있지만, 방향 검사(`낮다`·`높다`)는 그대로 받는다(ROC-207).
  - `25.0%`: `25`와 같은 값으로 본다(표기 차이). 응답 값 × 100을 소수 첫째 자리로 쓴 것이라 `metrics`의 `25`와도 맞는다.
  - `unit=day`의 주 칸 숫자: 인사이트 입력은 늘 `unit=week`라 생기지 않는다.

## 7. 인증

- 이 방식에서는 AI 서버가 backend를 부르지 않는다. AI → backend 인증은 필요 없다.
- backend → AI 서버 인증은 인사이트만의 문제가 아니다. 1차 분석·트렌드 해석·작업 조회 API에도 같이 적용되므로 따로 정한다(ADR-001, AI 서버 API 명세서 §3 "방식 미정").
  - 네트워크: AI 서버는 보안 그룹으로 backend에서만 접근할 수 있다(ADR-031).
  - 토큰: 공유 토큰 하나를 `Authorization: Bearer {AI_SERVICE_TOKEN}`로 보낸다. 값은 GitHub Environment `dev` Secrets로 두 서버의 `.env`에 넣는다(ADR-018, infra#22).
  - backend: 구현됐다(backend #124, ROC-185). 값이 비어 있으면 헤더 없이 부르고, 모든 호출에 `X-Request-Id`를 싣는다. AI의 401·403은 브라우저에 503 `AI_UNAVAILABLE`로 바꿔 보낸다.
  - AI 서버: ROC-193에서 `/ai/v1/*`의 토큰을 확인한다. 없거나 다르면 401 `UNAUTHORIZED`(공통 오류 형식). `/health`·`/metrics`는 확인하지 않는다. 값이 비었을 때(로컬 개발)의 처리는 ROC-193에서 정한다.
  - ROC-94는 ROC-193과 따로 진행한다.

## 8. 오류 (AI 서버 → backend)

| 상태 | 코드 | 상황 |
| --- | --- | --- |
| 400 | `INVALID_INPUT` | `input`이 없거나 필수 필드가 빠짐, `metrics` 값이 숫자가 아님. `details.fields`에 필드 경로(아래) |
| 400 | `INVALID_RANGE` | `from`이 `to`보다 늦음(지금과 같음) |

- `details.fields`: `[{"field": "input.metrics.고유 조회자 수", "reason": "..."}]`
  - `field`: 요청 본문 기준 경로를 `.`으로 잇는다(맨 앞 `body`는 뺀다). 배열은 숫자 칸이다(`input.judgements.0.basis`).
  - `reason`: 지금은 Pydantic 영어 메시지다. backend 테스트는 `field`만 비교한다. 사용자에게 보일지는 ROC-186에서 정한다.

실행 중 오류는 작업 조회(`GET /ai/v1/jobs/{jobId}`)의 `status: "FAILED"`와 `error: {code, message, details}`로 돌려준다(ROC-211). 이때 `result`는 없다. `BE→브라우저 상태` 열은 backend가 브라우저에 줄 때의 HTTP 상태(api-convention)다.

| BE→브라우저 상태 | 코드 | 상황 | 재시도 | `details` |
| --- | --- | --- | --- | --- |
| 422 | `NO_DATA` | 표본 부족: `고유 조회자 수`가 0이거나 없음. 1~29명은 실패가 아니라 리포트를 만든다(소표본은 리포트 안에서 밝힘) | 없음. LLM을 부르지 않는다 | `{}` |
| 422 | `INSIGHT_VALIDATION_FAILED` | 검증 실패: 3번 시도했고 마지막 시도가 검사 실패 | 최초 포함 3번 | `attempts`, `failedAttempts` |
| 503 | `AI_UNAVAILABLE` | LLM 호출 실패: 3번 시도했고 마지막 시도가 설정 오류가 아닌 LLM 오류(시간 초과·429·5xx·연결 등), 또는 설정 오류(400·401·403·404)로 바로 끝남 | 일시 오류는 3번까지, 설정 오류는 없음 | `attempts`, `failedAttempts` |
| 500 | `INTERNAL_ERROR` | 그 밖의 예외(코드 오류) | 없음 | `{}` |

- `failedAttempts`: `[{"attempt": 1, "reasons": ["schema: risk missing"]}, {"attempt": 2, "reasons": ["llm: Timeout"]}]`. 검사 사유는 `검사이름: ...`, LLM 오류는 `llm: 예외 종류`다. LLM 오류 메시지·키와 응답 원문 전체는 넣지 않지만, 검사 사유에 응답 속 항목 이름·값이 들어갈 수 있다. backend는 이 값을 사용자에게 보여주지 않고 내부 로그에만 쓴다(ai ADR 2026-11-05 재시도).
- 작업 조회의 `error`에는 공통 오류 형식의 `requestId`·`details.traceId`가 없다. `traceId`는 작업 객체 맨 위에 있다(기존 구조).
- backend 매핑 참고(ROC-213): `NO_DATA`는 "표본 부족", 나머지(`AI_UNAVAILABLE`·`INSIGHT_VALIDATION_FAILED`·`INTERNAL_ERROR`)는 "그 외"로 나눈다.

## 9. 할 일

| 누가 | 할 일 | Jira |
| --- | --- | --- |
| BE | 대시보드 지표 계산에서 `input` 만들기(4·5절 이름·값 규칙), `POST /ai/v1/insights` 호출에 담기 | ROC-138 후속(인사이트 접수) |
| BE | ~~`trendBasis` 날짜를 `YYYY-MM-DD`로~~ 완료(backend #115) | ROC-138 |
| AI | `InsightRequest`에 `input` 받기, `fetch_metrics`·`to_agent_input` 지우기, 고정 예시는 테스트로 옮기기 | ROC-94 |
| AI | 검사·프롬프트가 `metrics`·`smallSampleGroups`·`judgements[].code`를 읽게 바꾸기. `(원)`·`(배)` 단위 추가 | ROC-94, ROC-93·95 |
| AI·QA | 평가 사례(ROC-91 `tests/fixtures/insight`)를 이 형식으로 맞추기 | ROC-94 |
| 문서 | 공통 ADR-030 미정 항목 닫기, AI 서버 API 명세서 §6·§8(pull·`get_aggregated_metrics` → push·`input`, §8 예시 이름), 백엔드 API 명세서 §11 | ROC-94 (초안 작성, Confluence는 확인 후 반영) |
| 문서 | AI 서버 API 명세서 §6 오류 표에 `NO_DATA` 조건(`고유 조회자 수`가 0이거나 없음)과 `failedAttempts` 형식(8절) 반영 | ROC-211 (Confluence는 확인 후 반영) |

- 참고 구현: 지금 ai `app/tools/metrics.py`의 `to_agent_input`이 이름 규칙(4절)대로 지표를 펼친다. BE가 옮길 때 참고할 수 있다. 다만 소표본은 BE `smallSample` 값을 쓰고, 0명 칸 전환율은 키를 뺀다(지금 코드와 다름).

## 10. 확인 필요

- [x] **BE:** 전달 방식(요청 본문에 담기, 2절): 확정(ROC-94 Jira 댓글, 2026-11-04)
- [x] **BE:** 바깥 필드 이름(`input`, `smallSampleGroups`, `keyTargetGroups`, `judgements`)과 지표 이름 표(4절): 확정(같은 댓글)
- [x] **BE:** 구간 지표를 연령대·성별까지만 넣는 것(교차 칸은 `segmentIntervals`에 없음): 확정(같은 댓글)
- [ ] **BE·FE:** 리포트 머리의 기간·고유 조회자를 작업 결과에 담을지(ADR-040 3-3 ❓). 담는다면 AI가 `input.range`·`고유 조회자 수`를 그대로 돌려줄 수 있다
- [x] **팀:** backend → AI 서버 인증 방식(7절): 공유 Bearer 토큰으로 맞춤(backend #124, AI는 ROC-193)
- [ ] 가격 평가(`'비싸다' 비율`, FR-039)를 넣을지는 ADR-029 미정 그대로다. 정해지면 `가격 평가 응답 수`, `가격 평가 '비싸다' 비율(%)`로 더한다
