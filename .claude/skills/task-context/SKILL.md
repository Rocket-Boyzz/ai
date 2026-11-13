---
name: task-context
description: Jira Task 하나를 시작할 때 docs-reader로 필요한 팀 문서 내용을 불러온다. 사용자가 /task-context ROC-123 으로 직접 실행한다.
argument-hint: [Jira 키]
disable-model-invocation: true
---

# 작업 시작: $ARGUMENTS

1. Jira 키가 비어 있으면 사용자에게 묻는다.
2. 지금 작업 중인 저장소 이름을 확인한다(예: `git remote get-url origin`).
3. `docs-reader` 서브에이전트에 세션 시작 보고를 요청한다.
   > Jira $ARGUMENTS 작업을 시작한다. 작업 저장소: {저장소 이름}. 세션 시작 보고를 해 달라.
   - 이 세션에서 이미 docs-reader를 실행했다면 새로 만들지 않고 그 서브에이전트를 이어서 부른다.
4. 보고를 받으면 사용자에게 짧게 알린다: 받은 문서, 반영한 ADR, 확인 필요 항목.

## 이 세션 동안
- 문서 내용이 더 필요하면 보고의 "문서 인덱스"를 보고, 같은 `docs-reader`를 이어서 불러 묻는다(SendMessage로 재개). 새 docs-reader를 만들지 않는다.
- implementer·reviewer에게 일을 넘길 때, 받은 문서 내용 중 그 작업에 필요한 부분을 출처와 함께 넘긴다.
- "확인 필요" 항목을 정하게 되면 `adr` 스킬로 기록할지 사용자에게 묻는다.
