---
name: code-convention
description: 내일의 장 팀 공통 코드 컨벤션(이름 규칙, 오류 처리, 비밀정보, React·TypeScript 규칙, Python·Java 규칙, 커밋 전 확인). 코드를 작성하거나 수정·검토할 때 사용한다.
---

# 공통 코드 컨벤션

출처: Confluence「공통 코드 컨벤션」. 저장소에 기존 규칙이 있으면 그것을 우선한다. 개인 취향으로 파일 전체의 스타일을 바꾸지 않는다.

## 공통
| 항목 | 규칙 |
|---|---|
| 자동 포매팅 | 저장소에 설정한 포매터 기준 |
| 인코딩·줄바꿈 | UTF-8, LF, 파일 끝 개행 |
| 이름 | 역할을 설명하는 영문 이름 |
| 상수 | 의미 있는 고정값은 이름 있는 상수로 분리 |
| 함수 | 하나의 책임. 불필요한 중첩은 조기 반환으로 줄임 |
| 주석 | 무엇을 하는지보다 이유·제약·주의점을 설명 |
| 비밀정보 | 토큰·비밀번호·인증키는 코드에 쓰지 않음 |
| 환경변수 | 필요한 키는 `.env.example`에 값 없이 안내 |
| 로그 | 비밀정보·개인정보를 출력하지 않음 |
| 오류 처리 | 빈 `catch`로 무시하지 않음 |
| 의존성 | 새 라이브러리는 필요성과 기존 도구로 대체 가능한지 먼저 확인 |
| 변경 범위 | 담당 작업과 관련된 코드만 변경 |

## Frontend — React·TypeScript
| 대상 | 규칙 | 예시 |
|---|---|---|
| 컴포넌트·파일 | PascalCase | `ProductCard.tsx` |
| 커스텀 훅·파일 | use + camelCase | `useProductList.ts` |
| 함수·변수 | camelCase | `fetchProducts` |
| 타입·인터페이스 | PascalCase | `ProductResponse` |
| 상수 | UPPER_SNAKE_CASE | `MAX_CART_QUANTITY` |
| 이벤트 처리 함수 | handle + 동작 | `handleSubmit` |
| 이벤트 콜백 props | on + 동작 | `onSubmit` |
| boolean | is·has·can·should | `isLoading`, `hasNextPage` |

- 함수형 컴포넌트와 TypeScript를 쓴다.
- props와 API 요청·응답에 타입을 정의한다.
- `any` 대신, 외부의 불확실한 값은 `unknown`으로 받아 검증한다.
- 화면 표현, API 호출, 재사용 로직을 역할별로 분리한다.
- 현재 값에서 계산할 수 있는 데이터는 상태로 중복 저장하지 않는다.
- `useEffect`는 외부 시스템 동기화에만 쓰고, 의존성 경고를 임의로 무시하지 않는다.
- 목록 `key`에는 안정적인 식별자를 쓴다.
- 데이터 조회 화면은 로딩·빈 결과·오류 상태를 처리한다.
- 클릭 동작은 `button`, 페이지 이동은 링크 요소를 쓴다.
- 포매팅과 import 정렬은 ESLint·Prettier에 맡긴다.

## Backend·AI
| 대상 | Python | Java |
|---|---|---|
| 파일 | `snake_case.py` | 주 클래스와 같은 `PascalCase.java` |
| 함수·메서드·변수 | snake_case | camelCase |
| 클래스 | PascalCase | PascalCase |
| 상수 | UPPER_SNAKE_CASE | UPPER_SNAKE_CASE |
| 포매터 | Ruff 등 저장소 지정 도구 | spotless |

- 요청·응답 DTO(스키마)와 내부 데이터 모델의 역할을 구분한다.
- 입력값은 시스템 진입 지점에서 검증한다.
- API 계층과 비즈니스 로직을 분리한다.
- 오류 응답 형식과 오류 코드를 통일한다(`api-convention` 참고).
- Python 공개 함수에는 매개변수·반환 타입을 명시한다.
- 비동기 처리 중에 동기 I/O로 실행 흐름을 막지 않는다.
- DB 스키마를 바꾸면 마이그레이션과 관련 명세를 함께 수정한다.

AI·에이전트 코드는 `ai-agent-rules`도 따른다.

## 커밋 전 확인
- 저장소에서 정한 포매팅·린트·타입 검사를 통과한다.
- 변경한 동작에 필요한 테스트를 수행한다.
- 임시 디버깅 코드와 쓰지 않는 코드를 제거한다.
- API·환경변수·사용 방법이 바뀌면 관련 문서를 수정한다.
- 작업 보고에 실제로 실행한 검증과 실행하지 못한 검증을 구분해서 쓴다.
- 실행하지 않은 테스트를 성공했다고 기록하지 않는다.
