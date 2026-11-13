# 상품 등록 평가 30건 (ROC-98)

NFR-005 "상품 등록 테스트 30건 중 90% 이상 필수 항목 충족, 두 진입 경로 모두 포함, 경로별 결과 구분"(qa TC-AIREG-016)을 확인한다. 결정은 ai ADR [2026-11-10 상품 등록 평가 사례](../../docs/adr/2026-11-10-register-eval-scenarios.md)(제안, 팀 확인 필요).

| 파일 | 내용 |
|---|---|
| `cases.py` | 사례 30건(아이디어 분석부터 15 + 바로 만들기 15), 서비스 카테고리 목록(backend V12 시드의 세부 카테고리 43개 전부), 필수항목 판정 규칙, 고정 네이버 값 |
| `run.py` | 실행. 사례마다 1번 실제 그래프를 돌리고 결과 표(`docs/eval/register-YYYY-MM-DD.md`)와 원문(`.json`)을 쓴다 |

## 실행

실제 LLM을 부르므로 `uv run pytest`에는 들어가지 않는다. 판정 규칙·사례 구성만 `tests/test_register_eval_cases.py`가 본다.

```bash
# 키는 셸에만 읽는다. 출력·파일에 남기지 않는다. LLM_MODE=mock이면 멈춘다. LangSmith로는 보내지 않는다.
set -a; source .env; set +a
unset LLM_MODE
uv run python -m evals.register.run                                  # 30건
uv run python -m evals.register.run --cases 1,16 --out /tmp/eval     # 일부만(--out 없으면 거절)
uv run python -m evals.register.run --rejudge docs/eval/register-2026-11-10.json   # 규칙만 다시 적용(LLM 호출 없음)
```

- 모델은 앱 설정(`IDEA_MODEL`·`TREND_MODEL`·`INTRO_DRAFT_MODEL`·`INTRO_CHECK_MODEL`·`DECISION_MODEL`, 기본 gpt-6-luna)을 그대로 쓴다. 동시에 5건씩 돈다.
- 누적 비용이 `COST_LIMIT_USD`($2)를 넘으면 남은 사례를 시작하지 않고(SKIPPED) 멈춘다. 2026-11-10 기준 30건에 약 $0.03, 약 1.5분이다.
- 네이버 결과는 요소 낱말에서 정해지는 고정 합성값이다(`synthetic_naver_body`). 실제 네이버·백엔드는 부르지 않는다.

## 판정 ("필수항목 충족")

상품 진열 요청의 필수항목 중 AI가 채우는 것(카테고리, 상품 설명)을 본다. 한 사례가 아래를 모두 만족하면 충족이다.

| 항목 | 규칙 | 경로 |
|---|---|---|
| 기업 입력 | 상품명·용량/구성·전체 중량·테스트 가격·핵심 특징이 사례에 있다(대표 이미지는 AI와 무관해 제외) | 둘 다 |
| 카테고리 | 1차 분석이 서비스 세부 카테고리 목록 안의 1개를, 사례 정답과 같게 고른다 | 아이디어 |
| 1차 분석 완료 | 요소가 1개 이상이고 트렌드 해석까지 끝난다 | 아이디어 |
| 상품 설명 | 비어 있지 않고 공백 포함 100~500자(앞뒤 공백 뺌, 앱 `description_length`와 같은 셈, ROC-279), 입력에 없는 숫자 없음, 가격을 쓰지 않음, `productCheck=pass` | 둘 다 |

- 작업이 FAILED(AI_UNAVAILABLE·CATEGORY_UNMAPPED 등)이면 미충족이다.
- 합격: 전체 충족률 90% 이상(27/30). 경로별 충족률도 적고 경로별 90%는 참고다.
- 한계: 비용 상한은 시작 차단이라 동시 실행 중인 사례만큼 넘을 수 있다. 설명이 입력 사실과 어긋나는지(효능·원료 지어냄)는 낱말 규칙으로 보지 못한다. 숫자·가격·브랜드·부적절 내용만 규칙으로 본다. 설명 원문은 결과 문서에 남겨 사람이 다시 본다.
