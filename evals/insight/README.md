# 인사이트 평가 10종 (ROC-99)

NFR-004 "AI 인용 수치의 집계 결과 일치율 100%, 검증 시나리오 10종 중 9종 이상에서 핵심 패턴 식별"을 확인한다. 결정은 ai ADR [2026-11-10 인사이트 평가 사례](../../docs/adr/2026-11-10-insight-eval-scenarios.md).

| 파일 | 내용 |
|---|---|
| `cases.py` | 사례 10종: 입력 파일, 짚어야 할 핵심 패턴, 판정 규칙(정답 패턴·금지 패턴) |
| `run.py` | 실행. 사례마다 3번 실제 인사이트 그래프를 돌리고 결과 표(`docs/eval/insight-YYYY-MM-DD.md`)와 원문(`.json`)을 쓴다 |

## 실행

실제 LLM을 부르므로 `uv run pytest`에는 들어가지 않는다. 판정 규칙만 `tests/test_insight_eval_cases.py`가 본다.

```bash
# 키는 셸에만 읽는다. 출력·파일에 남기지 않는다. LLM_MODE=mock이면 멈춘다. LangSmith로는 보내지 않는다.
set -a; source .env; set +a
unset LLM_MODE
uv run python -m evals.insight.run                 # 10종 × 3번
uv run python -m evals.insight.run --cases 1,6 --runs 1 --out /tmp/eval   # 일부만(--out 없으면 거절)
uv run python -m evals.insight.run --rejudge docs/eval/insight-2026-11-10.json   # 규칙만 다시 적용(LLM 호출 없음)
```

- 모델은 앱 설정(`INSIGHT_MODEL`, 기본 gpt-6-luna)을 그대로 쓴다. 동시에 5건씩 돈다.
- 2026-11-10 기준 10종 × 3번 한 번에 LLM 호출 30번 안팎, 약 $0.03, 몇 분이다.
- 토큰·비용은 응답 usage와 LiteLLM 가격표(`app/llm.py` `usage_of`)에서 모은다.

## 판정

- 회차: COMPLETED면 사례 규칙으로 판정한다. 정답 패턴이 모두 있고 금지 패턴이 없으면 "식별"이다. FAILED(3번 모두 실패)는 "식별 못 함"이다.
- 사례: 3번 중 2번 이상 식별이면 식별.
- 합격: 식별 9종 이상, 인용 수치 일치율(시도 단위) 100%. 재시도로 버린 시도와 FAILED 회차의 시도까지 모든 응답 중 `numbers` 검사를 통과한 비율이다(실패 사유에 `numbers:`가 있으면 실패). 스키마 실패(numbers를 못 봄)·LLM 오류(응답 없음) 시도는 분모에서 빼고 따로 센다. COMPLETED 기준 값은 검사를 통과해야 나가므로 늘 100%라 참고로만 적는다.
- 규칙은 앱 검사(`validate_insight`)와 따로 썼다. 앱 검사를 통과한 결과에서 금지 패턴이 걸리면 앱 검사의 놓침 후보다. 낱말 규칙이라 결과 문서의 원문을 사람이 다시 본다.
- 규칙을 고치면 `tests/test_insight_eval_cases.py`에 그 문장을 먼저 넣고, 저장한 결과는 `--rejudge`로 다시 판정한다.
- 부정·다른 판정 카드 말은 문장 전체가 아니라 같은 구(대조 '지만'·'는데'·'으나', 쉼표, 연결어미 '…며 '·'…고 '로 나눈 조각) 안에서만 본다. 문장 어딘가의 '않'이 다른 서술어에 붙은 경우를 넘기지 않으려는 것이다.
- 결과 표(`.md`)는 `run.py`가 만들고 `--rejudge` 때 다시 쓴다. 사람이 원문을 읽고 쓴 관찰은 `docs/eval/insight-YYYY-MM-DD-notes.md`에 따로 둔다.
- 한계: 사례 2·3의 금지 패턴(소표본 고객군 근거 사용, 구매 건수 기준 전환율)은 앱 검사(`smallSample`·`numbers`)가 이미 막는 것과 겹친다. 그래서 COMPLETED 결과에서는 거의 걸리지 않고, 두 사례의 식별은 주로 정답 패턴(표본 한계 언급, 37.5% 인용)으로 갈린다.
