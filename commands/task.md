---
description: Run one tracked pipeline task end to end (classify, prepare, baseline, implement, verify, review, done)
argument-hint: "<what to build or fix> | <existing TaskId>"
---

# 추적 작업 1건 수행

요청: `$ARGUMENTS`

`workflow: lean` 프로젝트에서 이 명령은 T4 작업이나 사용자가 추적 기록을 요청한 작업에만 쓴다. 일반 기능은 `/web-pipeline:check` 흐름으로 한다.

`web-pipeline` 스킬을 불러오고 `references/commands.md`의 최소 명령 순서를 따른다. 모든 명령은 프로젝트 루트에서 `python -m web_pipeline <command>`로 실행한다 (플러그인에 든 엔진이 아니라 **프로젝트 로컬 엔진**).

1. `python -m web_pipeline status` — 준비 상태, 진행 중인 작업, 잡힌 락을 먼저 본다. 인자가 기존 TaskId면 그 작업을 이어서 하고, 새로 만들지 않는다.
2. **질문은 계획 단계에서 한 번에** — 기존 코드·문서로 답이 정해지지 않는 범위/동작/데이터/수용 기준만 묶어서 묻고, 실제 답을 받은 뒤 진행한다. 침묵이나 에이전트의 제안은 답이 아니다. `CLARIFICATIONS.json`에 기록한다.
3. `new` → 문서 작성(`BRIEF.md`, `ACCEPTANCE.json`, 필요 시 `PLAN.md`/`SCOPE.json`) → `prepare` → `run --profile Baseline` → `transition --status READY`. 변경 **전에** Baseline을 잡는다. 변경 후 Baseline을 다시 잡아 사전 증거로 쓰지 않는다.
4. 구현 → `run --profile Fast` 반복 → `verification-plan --task <id>`가 가리키는 완료 프로파일(Task/Phase/Full) 실행. Fast는 바뀐 component만 검사한다. `run` 결과의 `repeat`가 null이 아니면 같은 프로필의 직전 run과 check, task 리비전, 승인된 예외, 트리, 검증 설정이 모두 같다. 그 run이 실패였으면 원인을 고친 뒤 다시 돌린다. 코드를 안 바꾸고 다시 돌리려면 바뀐 환경을 먼저 밝힌다. 실패 시도·같은 실패·외부 재시도 한도에 닿아도 사용자에게 묻지 않는다. `references/continuous.md`의 "진단 절차"대로 원인을 고친 뒤 `loop renew --task <id> --auto --decision <json>`으로 풀고 완료 프로파일을 다시 돌린다.
5. **리뷰** — 완료 프로파일이 통과하면 **같은 턴에** `transition --status VERIFYING`과 `--status REVIEW`로 옮기고 바로 리뷰한다. T1/T2는 `pipeline-reviewer` 서브에이전트에 diff와 수용 기준을 넘겨 새 컨텍스트에서 검토시킨 뒤, 그 결과를 `review --decision`으로 기록한다. 서브에이전트 기능이 없으면 별도의 로컬 검토를 수행하고 자체 리뷰임을 기록한다. 이것은 로컬 리뷰 기록이지 사람의 승인이 아니다.
6. 보호 변경·T3/T4·예외·Release는 `approval-request`로 필요한 결정을 확인하고, `NO_APPROVAL_REQUIRED`/`SATISFIED`이면 계속한다. 그 외에는 기존 대화의 동의와 증거를 먼저 확인·복구하고, 실제 새 결정만 **한 번에 묶어** `AskUserQuestion` 도구로 묻는다. 질문에는 `approval-request`가 돌려준 범위를 그대로 담는다. `references/approvals.md` 참고.
7. `transition --status DONE` 후 작업 ID/리비전, 실제 상태, 실행된 check와 결과, 증거 경로, 실패와 남은 승인을 보고한다.

**턴을 끝내는 조건** — DONE, 사용자에게 `AskUserQuestion`으로 물은 결정, 프로젝트 밖 원인으로 `--status BLOCKED`, 사용자가 멈추라고 한 경우뿐이다. "리뷰가 남았다", "승인이 필요하다"고 알리기만 하고 끝내지 않는다. 엔진 2.19부터 Stop 훅이 이런 종료를 막고 남은 단계를 알려 준다. 사용자가 멈추라고 했으면 `loop stop --reason "<사용자 말>"`을 실행한다.

금지: STATE.md의 상태·카운터 수기 편집, PASS를 얻기 위한 테스트 약화/삭제/범위 축소, 위험 등급 하향, 승인·리뷰·로그 위조, 요청 없는 배포·운영 데이터 변경.
