# 실행 환경 확인용 예시. 첫 TC .feature가 들어오면 이 파일과 tests/step_defs/test_example.py를 지운다.
Feature: BDD 실행 환경 확인

  Scenario: 서버 상태를 확인한다
    Given 서버가 실행 중이고
    When 상태 확인 주소를 부르면
    Then 응답 상태 코드는 200이다
    And 응답의 status는 ok다

  @todo
  Scenario: 구현 전 시나리오는 기본 실행에서 빠진다
    Given 서버가 실행 중이고
    When 상태 확인 주소를 부르면
    Then 아직 연결 코드가 없는 문장이다
