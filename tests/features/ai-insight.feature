Feature: AI 인사이트 검증
  인사이트는 서버 집계 결과만 근거로 8개 항목을 만들고, 네 가지 검사(schema·numbers·bannedPhrases·smallSample)를
  모두 통과해야 기업에게 보인다. 실패하면 최초 포함 3번까지 다시 만들고, 모두 실패하면 보여주지 않는다.
  근거: ADR-014, ADR-016, ADR-017, ADR-030(한 줄 결론 추가), AI 서버 API 명세(POST /insights)

  Background:
    Given 상품 A의 집계 결과가 다음과 같고
      | 지표                | 값  |
      | 고유 조회자 수      | 100 |
      | 고유 가상 구매자 수 | 15  |
      | 가상 구매 전환율(%) | 15  |

  # 설계 기법: 동등 분할 (항목 하나씩 빠진 경우)
  # 8개 항목: conclusion, summary, evidence, target, improve, limit, risk, next
  @TC-AI-003 @P0 @FR-042 @AIR-006 @AC-11 @AI @API @todo
  Scenario Outline: 8개 항목 중 하나라도 비어 있으면 스키마 검사에 실패한다
    Given 생성된 인사이트의 <항목> 항목이 비어 있고
    When 인사이트 검증을 실행하면
    Then schema 검사 결과는 실패다

    Examples:
      | 항목       |
      | conclusion |
      | summary    |
      | evidence   |
      | target     |
      | improve    |
      | limit      |
      | risk       |
      | next       |

  @TC-AI-003 @P0 @FR-042 @AIR-006 @AC-11 @AI @API @todo
  Scenario: 8개 항목이 모두 채워지고 근거 지표가 있으면 스키마 검사를 통과한다
    Given 생성된 인사이트의 8개 항목이 모두 채워져 있고
    And 근거 지표에 가상 구매 전환율 15%가 있고
    When 인사이트 검증을 실행하면
    Then schema 검사 결과는 통과다

  # 설계 기법: 동등 분할 (일치 / 값 불일치 / 집계에 없는 지표)
  # 메모: 비율 값의 반올림 허용 범위(예: 15.0과 15)는 미정. 정해지면 Examples에 경계값을 추가한다.
  @TC-AI-006 @P0 @AIR-007 @AC-11 @NFR-004 @AI @todo
  Scenario Outline: 근거 지표의 값은 집계 결과와 같아야 수치 검사를 통과한다
    Given 생성된 인사이트가 근거 지표로 <지표> <값>을 인용하고
    When 인사이트 검증을 실행하면
    Then numbers 검사 결과는 <결과>다

    Examples:
      | 지표                | 값  | 결과 |
      | 가상 구매 전환율(%) | 15  | 통과 |
      | 가상 구매 전환율(%) | 20  | 실패 |
      | 고유 조회자 수      | 100 | 통과 |
      | 고유 조회자 수      | 120 | 실패 |
      | 재구매율(%)         | 10  | 실패 |

  # 설계 기법: 상태 변화 (실패 후 재생성)
  @TC-AI-007 @P0 @AIR-007 @AC-11 @AI @todo
  Scenario: 인용 수치가 틀린 인사이트는 보여주지 않고 다시 만든다
    Given LLM이 첫 번째 응답에서 가상 구매 전환율을 20%로 인용하고
    And LLM이 두 번째 응답에서 가상 구매 전환율을 15%로 인용하고
    When 기업이 상품 A의 인사이트를 요청하면
    Then 인사이트 작업 상태는 COMPLETED다
    And 결과 인사이트의 가상 구매 전환율 인용값은 15%다
    And 인사이트 생성 시도는 2번이다

  # 설계 기법: 동등 분할 (금지 표현 종류별 대표값)
  # 메모: 금지 표현 전체 목록과 관리 위치는 미정(ADR-017, S-10). 목록이 정해지면 Examples를 늘린다.
  @TC-AI-008 @P0 @AIR-008 @BR-011 @AC-11 @AI @todo
  Scenario Outline: 적정가 확정·구매력 단정·성공 보장 표현이 있으면 금지 표현 검사에 실패한다
    Given 생성된 인사이트의 improve 항목에 "<문장>"이 있고
    When 인사이트 검증을 실행하면
    Then bannedPhrases 검사 결과는 실패다

    Examples:
      | 문장                                    |
      | 적정가는 4,500원입니다                  |
      | 이 가격이면 출시 성공을 보장합니다      |
      | 반드시 성공할 상품입니다                |
      | 30대 여성에게 확실히 팔립니다           |
      | 20대 남성은 구매력이 높아 가격을 올려도 됩니다 |

  @TC-AI-008 @P0 @AIR-008 @BR-011 @AC-11 @AI @todo
  Scenario: 참고 표현만 쓰면 금지 표현 검사를 통과한다
    Given 생성된 인사이트의 improve 항목에 "세부 카테고리 평균가보다 높아 가격 반응을 추가로 확인할 필요가 있습니다"가 있고
    When 인사이트 검증을 실행하면
    Then bannedPhrases 검사 결과는 통과다

  # 설계 기법: 경계값 (소표본 = 고유 조회자 30명 미만)
  # 메모: 소표본 기준 30명은 제안값(ADR-016). 확정되면 Examples를 고친다.
  @TC-AI-009 @P0 @AIR-009 @AC-11 @AI @todo
  Scenario Outline: 소표본 고객군을 핵심 타깃 근거로 쓰면 소표본 검사에 실패한다
    Given 30대 여성 고객군의 고유 조회자가 <조회자 수>명이고
    And 생성된 인사이트가 30대 여성을 핵심 타깃으로 결론 내리고
    When 인사이트 검증을 실행하면
    Then smallSample 검사 결과는 <결과>다

    Examples:
      | 조회자 수 | 결과 |
      | 29        | 실패 |
      | 30        | 통과 |
      | 31        | 통과 |

  @TC-AI-009 @P0 @AIR-009 @AC-11 @AI @todo
  Scenario: 소표본 고객군은 표본 한계로만 언급하면 소표본 검사를 통과한다
    Given 30대 여성 고객군의 고유 조회자가 29명이고
    And 생성된 인사이트가 30대 여성을 limit 항목에서 표본이 적다고만 언급하고
    When 인사이트 검증을 실행하면
    Then smallSample 검사 결과는 통과다

  # 설계 기법: 상태 변화 (3번 모두 실패)
  @TC-AI-014 @P0 @AIR-006 @AC-11 @AI @API @todo
  Scenario: 3번 모두 검증에 실패하면 인사이트를 보여주지 않고 작업을 실패로 끝낸다
    Given LLM이 세 번 모두 8개 항목 중 risk 항목이 빠진 응답을 주고
    When 기업이 상품 A의 인사이트를 요청하면
    Then 인사이트 작업 상태는 FAILED다
    And 작업 오류 코드는 INSIGHT_VALIDATION_FAILED다
    And 인사이트 생성 시도는 3번이다
    And 작업 결과에 인사이트 본문이 없다
