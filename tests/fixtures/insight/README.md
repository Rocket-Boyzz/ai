# 인사이트 평가용 집계 사례

ROC-91. 인사이트 에이전트에 넣을 서버 집계 JSON과, 그 집계에서 나와야 하는 기대 결과를 사례별로 모아 둔 테스트 데이터다.
ROC-92(고정 집계 기반 리포트 생성)가 입력·기대값으로, ROC-93(수치 대조·출력 스키마 검사)이 기대값으로 쓴다.
모두 가짜 데이터이고 연령대·성별 집계만 있다. 개인 단위 값은 없다.

## 사례

| 폴더 | 확인하는 것 | 고유 조회자 | 고유 구매자 | 전환율 | 소표본 고객군 | 기대 결과 |
|---|---|---|---|---|---|---|
| `normal` | 표본 충분. 모든 고객군이 30명 이상 | 400 | 78 | 0.195 | 없음 | `COMPLETED` |
| `small-sample` | 일부 고객군이 30명 미만. 30대·여는 29명인데 전환율이 가장 높다(0.31) | 100 | 15 | 0.15 | 연령대 10대·20대·40대·50대+, 연령대×성별 10개 전부 | `COMPLETED` |
| `repeat-purchase` | 반복 구매가 전환율에 영향 없음(구매 18건, 구매자 15명). 모든 고객군이 소표본 | 40 | 15 | 0.375 | 17개 고객군 전부 | `COMPLETED` |
| `no-data` | 수집된 반응 0건 | 0 | 0 | `null` | 없음 | `FAILED` + `NO_DATA`(422) |

- `normal`에는 30명 경계 셀이 있다: 30대·여 30명, 50대+·남 30명(소표본 아님), 10대·남 31명. `small-sample`의 30대·여는 29명이다. TC-AI-009의 29·30·31명 경계를 이 둘로 맞춘다(31명은 다른 고객군).
- `small-sample`의 100명·15명·0.15는 `ai-insight.feature` 배경(조회자 100, 구매자 15, 전환율 15%)과 같은 값이다.
- `repeat-purchase`의 숫자(40명·15명·52건·18건·0.375)와 고객군 값(30대 12명, 여 22명, 30대·여 7명)은 백엔드 API 명세서 10장 예시(08 검증 시나리오)를 따른다.

## 사례 폴더 안의 파일

| 파일 | 내용 |
|---|---|
| `aggregate.json` | 인사이트 입력. 백엔드 `GET /company/products/{productId}/metrics` 응답 형식(`core`, `conversionRate`, `trend`, `segments`). 전환율·`rate`는 0~1 비율, 소수 3자리 |
| `expected.json` | 기대 결과(아래) |
| `source-cells.csv` | 원천 이벤트 요약표 1. 연령대×성별 셀마다 조회 수·구매 수·고유 조회자·고유 구매자 |
| `source-weeks.csv` | 원천 이벤트 요약표 2. 주(월요일 시작)별 같은 값. `both` 행은 두 주 모두에 나온 고유 소비자 수(`views`·`purchases`는 해당 없어 0) |

### `expected.json`

| 필드 | 뜻 |
|---|---|
| `outcome`, `error` | 작업 결과. 데이터 없음은 `FAILED`와 `{"code": "NO_DATA", "httpStatus": 422}` |
| `citable.metrics` | 인용해도 되는 전체 수치. `path`는 `aggregate.json` 안의 위치, `value`는 그 값 그대로. `metric`은 AI 서버 API 명세 `get_aggregated_metrics` 예시의 지표 이름이고, 명세에 이름이 없는 값(조회 수·구매 수)은 `metric`이 없다 |
| `citable.segments` | 소표본이 아니라 결론 근거로 써도 되는 고객군과 값 |
| `smallSampleGroups` | 소표본(고유 조회자 30명 미만)이라 결론 근거로 쓰면 안 되는 고객군. 연령대·성별·연령대×성별로 나눈다 |
| `wrongNumbers` | 수치 검사(`numbers`)가 실패시켜야 하는 인용. 구매 건수로 계산한 전환율, 집계에 없는 지표 |
| `bannedPhraseExamples` | 금지 표현 검사(`bannedPhrases`)가 실패시켜야 하는 문장 |
| `smallSampleExamples` | 소표본 검사(`smallSample`)가 실패시켜야 하는 문장(`violation`)과 통과시켜야 하는 문장(`allowed`) |

기대 결과에 없지만 인용해도 되는 값: `aggregate.json`의 `trend` 값은 전부 그대로 인용할 수 있다. 소표본이 아닌 고객군과 전체 수치는 `expected.json`에 모두 적었다.

## 손으로 다시 계산하기

1. `source-cells.csv`의 모든 행을 더하면 `core`(조회 수, 구매 수, 고유 조회자, 고유 구매자)다. 한 소비자는 셀 하나에만 속하므로 고유 수도 그대로 더한다.
2. 연령대 고객군은 같은 연령대의 여·남 셀을, 성별 고객군은 같은 성별의 다섯 셀을, 연령대×성별 고객군은 셀 하나를 쓴다.
3. 전환율 = 고유 구매자 ÷ 고유 조회자(소수 3자리 반올림). 구매 건수·조회 수는 쓰지 않는다. 예: `normal` 78 ÷ 400 = 0.195, 20대·여 18 ÷ 60 = 0.3, `repeat-purchase` 15 ÷ 40 = 0.375(18 ÷ 52 = 0.346이나 18 ÷ 40 = 0.45가 아니다).
4. `smallSample` = 고유 조회자 < 30. 정확히 30명은 소표본이 아니다.
5. 주별 행은 `trend`와 같다. 조회 수·구매 수는 두 주를 더하고, 고유 수는 두 주를 더한 뒤 `both` 행을 한 번 뺀다. 예: `normal` 240 + 200 − 40 = 400명, 46 + 39 − 7 = 78명.

`uv run pytest tests/test_insight_fixtures.py`가 위 계산을 자동으로 확인한다. 값을 고칠 때는 CSV와 JSON을 함께 고치고 이 테스트를 다시 실행한다.

## 쓰는 법

```python
import json
from pathlib import Path

case = Path("tests/fixtures/insight/small-sample")
# aggregate는 인사이트 입력, expected는 기대 결과
aggregate = json.loads((case / "aggregate.json").read_text(encoding="utf-8"))
expected = json.loads((case / "expected.json").read_text(encoding="utf-8"))
```

관련 TC(원본은 qa 레포 `test-cases/ai-insight.feature`. 이 폴더는 시나리오를 새로 만들지 않는다):

| TC | 이 데이터를 쓰는 곳 |
|---|---|
| TC-AI-006 수치 대조 | 모든 사례의 `citable.metrics`(통과), `wrongNumbers`(실패) |
| TC-AI-007 틀린 인용 후 재생성 | `wrongNumbers`를 첫 번째 응답의 틀린 인용으로 사용 |
| TC-AI-008 금지 표현 | `bannedPhraseExamples` |
| TC-AI-009 소표본 | `small-sample`(29명), `normal`(30·31명), `smallSampleGroups`, `smallSampleExamples` |
| TC-AI-003 스키마 | 입력으로만 사용. 출력 7개 항목 검사는 ROC-93 |
| TC-AI-015 데이터 없음(RTM 예정, 미작성) | `no-data` |

## 사례 폴더 밖의 입력 파일

- `near-tie-input.json`(핵심 타깃 후보 20대·여 34%·연령대 20대 33%·20대·남 32% 근소 차이), `flat-overlap-input.json`(주별 전환율 22→17.8→13.8%로 내려가 보이지만 첫 주·마지막 주 구간이 겹쳐 변화 판정 없음): ROC-218 프롬프트 전후 비교의 대표 입력이다. 명세 3절 `input` 모양 그대로이고 숫자는 가짜, 구간은 윌슨 95% 구간이다.
- `key-target-close-input.json`(후보 20대·여 33.3%·연령대 20대 33%·20대·남 32.7%, 1·2위 차이 0.3%p라 `keyTargetGap` close), `key-target-distinct-input.json`(36%·34%·32%, 차이 2%p라 distinct): ROC-239 대표 입력이다. near-tie를 바탕으로 backend ROC-212 규칙대로 `keyTargetGap`·`핵심 타깃 1·2위 전환율 차이(%p)`·고객군 `전체 대비 배수(배)`·target basis 끝 문장을 더했다. 지표 순서와 `기존 상품 대비 상대 반응(배)` 같은 카테고리·가격 값은 near-tie에서 물려받은 값이라 backend 순서·값과 다를 수 있다(검사에는 영향 없음).
- `test-product-average-input.json`(같은 카테고리 다른 테스트 상품 평균 전환율 21.4%·고유 조회자 640명), `test-product-average-small-input.json`(25%·24명, 소표본 기준 30명 미만): ROC-236 대표 입력이다. key-target-distinct에 공통 ADR-060 결정 3의 두 지표만 기존 상품 평균 바로 뒤에 더했다. 키가 없는 경우의 대표 입력은 key-target-distinct 그대로다.

## 평가 10종 입력 (ROC-99)

`evals/insight/cases.py`의 10종이 쓰는 입력이다. 위 입력을 그대로 쓰고, 없는 것만 아래처럼 더했다. 숫자는 가짜다.

| 파일 | 만든 방법 |
|---|---|
| `normal/input.json`, `small-sample/input.json`, `repeat-purchase/input.json` | 같은 폴더 `aggregate.json`을 backend `origin/develop` 규칙으로 AI 입력(명세 3절)으로 옮겼다. 저장소에 변환기가 없어(ROC-94에서 `to_agent_input` 삭제) 일회용 스크립트로 만들고 결과만 넣었다 |
| `small-total-input.json` | 전체 고유 조회자 24명(소표본). ROC-209 실험 입력을 옮기고 판정 카드 `basis`를 backend 문구로 맞췄다 |
| `category-higher-input.json` | `sample-input` + `five-card-input`에서 카테고리를 높음(기존 상품 평균 8%), 가격을 점검 신호 없음으로 바꿨다 |

- 옮긴 규칙(backend `ProposedMetricsBuilder`·`AiInsightInputMapper`·`JudgementLabels`): 비율 × 100, 윌슨 95% 구간(소수 셋째 자리 HALF_UP, 연령대×성별은 구간 없음), `전체 대비 배수(배)`(정확한 분수 소수 둘째 자리 HALF_UP), 핵심 타깃 후보(조회자 30명 이상·1.2배 이상·구간 하한 > 전체 전환율, 전환율 높은 순), 1·2위 차이 1%p 기준 근소 판정, 판정 카드 5장(sample·category·trend·target·price) 순서와 문구. 기준값은 backend `application.properties`(30·100명, 1.2배, 1%p, 15%)다.
- aggregate에는 카테고리 비교·가격 위치·노출이 없어 그 지표는 넣지 않았고, 카드는 `category` 판정 보류(기존 상품 평균 없음)·`price` 판정 보류다.
- 변환 결과: `normal`은 핵심 타깃 후보 `연령대·성별 20대·여` 1개, `small-sample`은 `연령대 30대` 1개(29명인 30대·여는 소표본), `repeat-purchase`는 40명이라 표본 예비·추이 판정 보류·후보 없음이다.
- `small-total-input.json`의 지표는 원래 실험 입력 그대로라 일부만 있다(주별 지표, 0명 고객군, 연령대×성별 칸 없음).
- 판정 카드 `basis`의 퍼센트 표기는 backend처럼 `15.0%`다. `sample-input`·`five-card-input`은 `15%`로 적혀 있다(수치 검사는 같은 값으로 본다).
- `tests/test_insight_eval_cases.py`가 세 `input.json`의 조회·구매·고유 수·전환율이 `aggregate.json`과 같은지와 10종 입력이 모두 입력 모델을 통과하는지 본다.

## 따른 문서와 고른 쪽

- 연령대는 5구간(`10대`·`20대`·`30대`·`40대`·`50대+`)이다. 백엔드 API 명세서 §4는 6구간(`60세 이상`)이지만 공통 ADR의 ADR-027(2026-10-30 기준, 제안)이 대시보드·인사이트 입력을 5구간으로 정했다. 최신 결정을 따랐다.
- 입력 형식은 백엔드 대시보드 응답(영문 키, 고객군별 `smallSample`)이다. AI 서버 API 명세서 §8 `get_aggregated_metrics` 예시는 `metrics`(한글 지표 이름)·`smallSampleGroups`(문자열 목록) 모양으로 달라서, ADR-016의 "대시보드와 같은 데이터"를 기준으로 삼고 한글 지표 이름은 `expected.json`의 `metric`에만 붙였다.
- 전환율은 비율(0.195)이다. 두 API 명세 예시(`0.375`)를 따랐다. `ai-insight.feature`는 `가상 구매 전환율(%)` 15처럼 퍼센트로 적는다.
- `NO_DATA`는 작업이 `FAILED`가 되고 `error.code`에 담기는 것으로 했다(AI 서버 API 명세서 §7, ADR-013의 "실행 중 오류"). 같은 명세 §6 표는 422로만 적고 접수 응답인지 작업 오류인지 말하지 않는다. 422는 HTTP 상태 매핑으로 적었다.
- 기간은 월요일~일요일 두 주(2026-10-19~2026-11-01)다. 명세 예시의 `from` 10-20(화)·`to` 11-02(월)는 월요일 시작 주와 맞지 않아 쓰지 않았다.
- 소표본 기준 30명은 제안값이다(ADR-016). 바뀌면 `normal`·`small-sample`의 경계 셀과 `smallSample` 값을 고친다.
- `comparison`(카테고리 평균 전환율)은 넣지 않았다. 다른 상품의 이벤트가 있어야 계산할 수 있어 이 표로는 손계산이 안 된다.

## 확인 필요

- 전환율 소수 자릿수와 반올림 방식. 명세 예시(0.417 등)에서 3자리로 읽었다. `.feature`의 `15`와 `0.15` 비교 허용 범위도 정해야 한다.
- 데이터 없음 집계의 모양. `core`는 모두 0(명세 §10 빈 상태)이지만 `conversionRate`는 0÷0이라 `null`로 했고, `trend`·`segments`는 빈 배열로 했다(0으로 채운 항목을 둘지 명세에 없음).
- 에이전트 입력의 상품명·카테고리·데이터 종류(AI 서버 API 명세서 §6 입력 설명)는 대시보드 JSON에 없다. ROC-92가 따로 넘기는지 확인해야 한다.
- 고객군 수치를 `evidence`로 인용할 때의 `metric` 이름, 조회 수·구매 수의 지표 이름. 명세에는 `고유 조회자 수`·`고유 구매자 수`·`가상 구매 전환율`만 있다. `.feature`는 `고유 가상 구매자 수`로 적어 이름이 다르다.
- 소표본 고객군 목록의 표기. 명세 예시는 `["30대", "여"]`처럼 연령대·성별만 한 줄로 나열하고 연령대×성별(`30대·여`)을 어떻게 넣는지 없다. 이 데이터는 범위별로 나눠 적었다.
- 전체 고유 조회자가 30명 미만일 때의 기대 동작. 이번 사례에는 없다.
- `NO_DATA`일 때 LLM을 호출하지 않고 끝내는지, `attempts` 값은 얼마인지. 명세에 없다.
- 구매자는 같은 기간에 상세를 조회한 소비자라는 가정(구매자 ≤ 조회자). 테스트가 이 가정을 확인한다.
