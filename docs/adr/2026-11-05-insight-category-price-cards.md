# 인사이트 카테고리·가격 판정 카드 해석과 검사

- 상태: 확정
- 날짜: 2026-11-05
- 범위: ai
- 결정한 사람: 박태정
- 관련: Jira ROC-207(에픽 ROC-10, GitHub ai #84) · backend ROC-199 · 공통 ADR ADR-029(서버 판정) · ai ADR [2026-11-02 인사이트 수치 대조 허용 범위와 금지 표현 목록](2026-11-02-insight-validation-rules.md) 결정 2-5 일부 변경, [2026-11-05 인사이트 항목별 판정 일치 검사](2026-11-05-insight-judgement-checks.md) 결정 3 일부 변경

## 배경
backend ROC-199부터 AI 입력 `judgements[]`가 5장(sample·trend·target·category·price)이다. 프롬프트 판정 표에는 category·price가 "나중에 추가된다"로만 있었고, 검사(`judgement`)는 두 카드가 **없을 때**만 비교·가격 규칙을 봤다.

2026-11-05 카드 5장 입력(category `lower`, price `check_price`)으로 gpt-5-mini를 4번 돌렸을 때 1번은 첫 시도에서 `numbers`에 걸렸다. 지표 이름 `카테고리 100g당 가격 75% 값(원)` 속 "75%"를 문장에 그대로 썼기 때문이다. 결정 2-5의 허용 값(metrics 값·basis·소표본 기준)에 이름 속 수치는 없었다.

## 결정

### 1. numbers: 지표 이름 속 % 수치를 허용한다 (2026-11-02 결정 2-5에 더함)
1. `metrics`의 각 **이름**에서 결정 2-3과 같은 규칙으로 수치를 뽑고, 단위가 `%`인 것만 단위 `%`의 허용 값에 더한다. 예: `… 95% 구간 하한(%)`의 95, `… 25% 값(원)`의 25, `… 75% 값(원)`의 75.
2. 이름 속 다른 숫자(`100g`의 100, 날짜, 연령대)는 더하지 않는다. NFR-004(수치 일치율 100%)를 지나치게 느슨하게 하지 않기 위해서다.
3. 이 값은 방향 검사(결정 2-7)에서 "방향 아닌 같은 단위 허용 값"에도 들어간다. 방향 지표의 |값|이 이름 속 % 수치와 같으면 그 수치는 방향 검사를 건너뛴다(결정 2-7의 기존 한계와 같은 모양).
4. 프롬프트는 바꾸지 않고 "인용할 수 있는 수치는 metrics 값·basis·소표본 기준뿐"으로 둔다. 가격 분포 지표는 "25% 값·75% 값"이라는 이름 대신 원 단위 값으로 쓰라고 따로 적었다. 검사만 넓혀 LLM이 이름을 그대로 써도 리포트가 실패하지 않게 한다.

### 2. judgement: 판정 보류 카드는 카드 없음과 같다 (2026-11-05 판정 일치 검사 결정 3에 더함)
| 항목 | 조건(바뀐 것) | 실패 |
|---|---|---|
| conclusion·risk | category 카드 없음 **또는 코드 `insufficient`** | 결정 3의 카테고리 비교 규칙 그대로 |
| improve·next | price 카드 없음 **또는 코드 `insufficient`·`no_signal`** | 결정 3의 가격 조정·가격 실험 규칙 그대로 |

- `no_signal`도 넣었다. 프롬프트가 "판정이 가격 점검을 요구하지 않으면 가격 조정을 권하지 않는다"고 하고, 가격 실험은 `check_price`일 때만 쓸 수 있다고 한다. 규칙(가격에 붙은 조정 말, 판단을 미루는 말은 넘김)이 카드 없음과 같아 오탐 위험도 같다.
- 실패 사유: `judgement: {항목}에 가격을 먼저 점검하라는 판정 없이 가격 조정·가격 실험을 권함(…)`. `no_signal`은 판정이 있으므로 "가격 검토 판정 없이"에서 고쳤다.
- `higher`·`lower`·`similar`·`check_price`일 때 문장이 판정과 반대인지 보는 검사는 넣지 않았다. qa TC가 없다.

### 3. 프롬프트의 코드별 해석
`app/prompts/insight_system.md`에 적었다. 요약:
- conclusion: category `higher`·`lower`는 판정대로 높다·낮다, `similar`는 높고 낮음을 판정하지 않았다고, `insufficient`·카드 없음은 비교하지 않는다.
- improve: price `check_price`는 "가격을 먼저 점검해 볼 수 있다"까지(가격 위치 설명 가능, 얼마로 바꾸라고 쓰지 않음). 그 밖은 가격 조정을 권하지 않는다.
- risk: category `lower`면 카테고리보다 낮은 반응, price `check_price`면 단정하지 않은 가격 부담을 쓸 수 있다. 그 밖은 쓰지 않는다.
- next: price `check_price`일 때만 가상 쇼핑몰 가격 실험을 쓸 수 있다.

## 고려한 대안
- 이름 속 수치를 단위 없이 모두 허용: `100g`의 100처럼 인용 근거가 아닌 숫자까지 통과한다.
- 검사는 두고 프롬프트로만 막기: 4번 중 1번 걸렸고, 걸리면 재시도 비용이 든다. 이름에 있는 % 수치는 입력에 있는 값이라 허용해도 수치를 지어낸 것이 아니다.
- `no_signal`은 검사하지 않음: 프롬프트 규칙과 검사가 달라지고, 오탐 위험은 카드 없음일 때와 같다.

## 영향
- `app/tools/validate_insight.py`(`allowed_numbers`, `check_judgement`), `app/prompts/insight_system.md`, `docs/api/insight-input.md` 6절
- 테스트: `tests/test_insight_cards.py`, 대표 입력 `tests/fixtures/insight/five-card-input.json`
- QA(박태정) 요청: 카드가 있을 때(category `insufficient`, price `insufficient`·`no_signal`)의 시나리오와, numbers의 이름 속 % 수치(`75%` 통과, `83%` 실패) Examples

## 확인 필요
- `higher`·`lower`·`similar`·`check_price`일 때 판정과 반대되는 문장 검사(qa TC가 생기면)
- price `check_price`가 아닐 때 risk의 가격 부담 규칙(2026-11-05 판정 일치 검사 "확인 필요"와 같음)
