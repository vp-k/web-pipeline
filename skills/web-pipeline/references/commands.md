# Commands & Lifecycle

모든 프로젝트 명령은 프로젝트 루트에서 `python -m web_pipeline <command>` 로 실행한다 (`--root` 기본값 `.`).
출력은 stdout JSON. 실패는 stderr `{"status":"FAIL","error":"..."}` + exit 1. 인자 오류(argparse)는 exit 2.

## 0. lean 모드: check와 기능 목록

`workflow: lean` 프로젝트의 명령이다. 규칙과 출력 키의 뜻, `feature done` 조건은 프로젝트의 `Docs/Runbooks/LEAN.md` 한 곳에만 있다. 여기에는 명령 형태만 적는다.

```console
python -m web_pipeline check                  # 커밋 전. 컴포넌트가 있으면 Task, 없으면 Full
python -m web_pipeline check --profile Fast   # 구현 중 반복
python -m web_pipeline check --profile Full   # 릴리스나 병합 전
python -m web_pipeline check --base-ref main  # 비교 기준 지정. 기본은 진행 중 기능의 시작 커밋, 없으면 HEAD
python -m web_pipeline feature add "회원 가입"   # 만들 순서대로 추가. F-001, F-002 ...
python -m web_pipeline feature list             # 목록과 다음 할 일
python -m web_pipeline feature next             # 첫 TODO 시작. 진행 중이면 그 기능을 다시 알려 줌
python -m web_pipeline feature review --decision Docs/Work/review-F-001.json  # 게이트 check의 리뷰 기록
python -m web_pipeline feature done             # 진행 중 기능 완료. LEAN.md의 조건을 만족해야 한다
```

`feature review`는 `commit_gate`가 `ready`일 때 그 check의 리뷰를 기록한다. 결정 파일은 `Docs/Work/` 아래에 둔다. 다른 곳에 두면 트리가 바뀌어 check를 다시 돌려야 한다. 엔진 2.19부터 `feature done`은 이 기록을 요구한다.

check는 준비된 프로젝트에서만 돈다. `Docs/Work`에 task를 만들지 않고 승인을 기록하지 않는다. `feature`는 추적 프로젝트에서 거부된다.

## 1. Task 상태 다이어그램

```
new ─► DRAFT ─(transition READY)─► READY ─(IN_PROGRESS)─► IN_PROGRESS ─(VERIFYING)─► VERIFYING
        ▲                                                   ▲                           │ (REVIEW)
        │ revise (어느 상태에서든, revision+1)                 └──(IN_PROGRESS: 재작업)── REVIEW ─(DONE)─► DONE ─► archive
        │
   모든 비-DONE 상태 ─(BLOCKED)─► BLOCKED ─(READY | IN_PROGRESS)─► 복귀
```

| 전이 | 명령 | 통과해야 하는 gate |
|---|---|---|
| (없음)→DRAFT | `new` | task_id 형식, tier/domains 유효, 아카이브 이력 없는 id |
| DRAFT 봉인 | `prepare` | 문서 완비(placeholder 없음), CLARIFICATIONS `CLEAR`, ACCEPTANCE의 check가 enabled + `Full`/`Policy` 프로필, `base_ref` 존재, 개발 필수 check가 켜짐 → `fingerprint`/`implementer` 기록. T4에 필요한 Release check가 꺼져 있으면 경고 |
| DRAFT 증거 | `run --profile Baseline` | fingerprint 최신, DRAFT 상태 → `baseline_run` 기록 |
| DRAFT→READY | `transition --status READY` | project 모드(kit 불가), 문서 완비, implementer, fingerprint 최신, 유효한 Baseline, design 승인(필요 시) |
| READY→IN_PROGRESS, →VERIFYING | `transition` | 위 gate 전부 재검증 |
| VERIFYING→REVIEW | `transition --status REVIEW` | completion run(`full_run`) PASS + **현재 트리와 일치**, 모든 acceptance check가 PASS/NOT_APPLICABLE |
| REVIEW→DONE | `transition --status DONE` | 위 + review gate: standard 비보호 T1/T2 = `review` 기록, T0 = 없음, 그 외 = Reviewer 승인 |
| REVIEW→IN_PROGRESS | `transition --status IN_PROGRESS` | `full_run`/`release_run` 초기화, 완료 검증 재실행 필요 |
| *→BLOCKED | `transition --status BLOCKED` | 분류 오류만 검사 |
| *→DRAFT | `revise --reason` | `transition --status DRAFT` 는 거부됨. revision+1, fingerprint·approvals·exceptions·모든 run 포인터 초기화 (iteration 카운터는 유지). task 자신의 `CLARIFICATIONS.json`과 ADR은 새 revision으로 넘어가고 `REVISION_HISTORY`에 `carried`로 남는다 |

DONE 은 종착 상태다. DONE 이후 변경은 `revise` 로만 가능하다.

DONE 은 이력이다. DONE 전이는 완료 봉인을 기록한다. 봉인은 완료 시점의 거버넌스, 인용한 계획 문서, 경계 계약을 담는다. 이후 다른 task가 소스나 설정을 바꿔도 DONE task의 progress 검사는 봉인으로 판정한다. 승인도 기록된 시점 기준으로 평가한다. merge gate 는 그대로 엄격하다. 여러 task를 합치려면 현재 트리에서 Phase 실행이 필요하다.

## 2. 최소 시퀀스 (standard, 비보호 T0–T2)

| # | 명령 / 작업 | 에이전트가 작성할 파일 (`Docs/Work/<TaskId>/`) |
|---|---|---|
| 1 | `new --task <id> --title "<t>" --tier T1 --domains frontend,backend` (`--base-ref` 생략 시 현재 HEAD 커밋) | 엔진 생성: `STATE.md`, `BRIEF.md`(TBD), `DOR.md`, `ACCEPTANCE.json`(`{"criteria":[]}`), `CLARIFICATIONS.json`(빈 템플릿), T2+ `PLAN.md`, T3+ `EXEC_PLAN.md`, T4 `RELEASE.md` |
| 2 | 계획 문서 작성 | `BRIEF.md`, `DOR.md`, (T2) `PLAN.md`: 단독 줄 `TBD`/`TODO`/`UNSET` 제거. `ACCEPTANCE.json`, `CLARIFICATIONS.json` 채움. 선택: `DOD.md`, `SCOPE.json` |
| 3 | `clarification-report --task <id>` | `CLEAR`(exit 0) 가 될 때까지 질문을 사용자에게 묻고 resolution 기록 |
| 4 | `prepare --task <id> --implementer claude` | 이후 task 문서, 결정 기록, 인용한 계획 문서, 경계 계약, 승인 규칙을 바꾸면 fingerprint stale. 그 밖의 설정 편집과 인용하지 않은 문서는 무관 |
| 5 | `run --task <id> --profile Baseline` | 코드 변경 **전** 실행. 비-policy check 의 FAIL 은 허용(캡처됨), exit 1 이어도 STATE 의 `baseline_run` 이 채워졌으면 성공 |
| 6 | `transition --task <id> --status READY` → `--status IN_PROGRESS` | — |
| 7 | 구현, 필요 시 `run --profile Fast` 반복 | 제품 코드 |
| 8 | `transition --status VERIFYING` → `run --profile <completion>` | completion = `verification-plan --task <id>` 의 `profile` |
| 9 | `transition --status REVIEW` | run 이후 소스를 바꾸지 않는다 |
| 10 | T1/T2: `review --task <id> --decision <file>` (T0 생략) | decision JSON (§6) |
| 11 | `transition --status DONE` → `validate --task <id>` → `archive --task <id>` | — |

파일 요건:
- `ACCEPTANCE.json`: `{"criteria":[{"id","description","checks":["<command id>",...]}]}` — criteria ≥1, id 유일, checks ≥1, 모두 config 의 enabled command.
- `CLARIFICATIONS.json`: `schema_version "1.0"`, `task_id`, `revision`(현재 값), `analysis` 6개 영역(`goal_scope`,`user_flow`,`exceptions`,`data_integrations`,`constraints`,`acceptance`) 각각 `finding` + `sources` ≥1, `questions[].resolution` 은 `null` 금지(`answer`,`source`,`acceptance_ids`). source = `{"kind":"document"|"user_message","reference","excerpt"}`; `document` 는 파일이 존재하고 excerpt 가 그 안에 그대로 있어야 한다.
- `SCOPE.json` (`verification.scopes` 설정 시에만): `{"level":"task"|"phase","components":[...],"members":[...]}` — `phase` 는 members ≥1, `task` 는 members 0.
- 보호 변경/T3+: `attach --kind adr` 는 `prepare` 전에, 승인은 `approval-request` → 사용자 동의 → `approve` (design 은 READY 전, review 는 REVIEW 에서).

## 3. 명령 표

| 명령 | 목적 | 쓰기 | 주요 플래그 | exit |
|---|---|---|---|---|
| `status` | 엔진 버전, mode/ready, approval policy, 전체 task, lock, queue, lean 기능 목록, `last_check`, `commit_gate`, `next` 힌트 | 아니오 | `--task` | 0 |
| `check` | lean 작업 트리 검사 (§0) | 보고서만 | `--profile Fast\|Task\|Full`, `--base-ref` | PASS=0, FAIL=1 |
| `feature` | lean 기능 목록 (§0) | `add`/`next`/`done` | `add <title>`, `list`, `next`, `done` | 0 |
| `locks` | `.pipeline-locks/*.lock` 의 pid/started_utc/alive | `--clear-stale` 만 | `--clear-stale` | 0 |
| `validate` | 정책 gate 검사 | 아니오 | `--task`, `--gate progress\|merge`, `--base-ref`, `--kit`, `--trust` | PASS=0, FAIL=1 |
| `new` | task 생성 | 예 | `--task --title --domains`(필수) `--tier`(기본 T1) `--protected --migration --base-ref` | 0 |
| `prepare` | DRAFT 봉인(fingerprint) | 예 | `--task`, `--implementer`, `--base-ref`(설정·수리) | 0 |
| `clarification-report` | 계획 질문 진단 | 아니오 | `--task` | `CLEAR`=0, 그 외 1 |
| `run` | 검증 프로필 실행 | 예 | `--task --profile`, `--run-id`, `--trust` | PASS=0, 그 외 1 |
| `verification-plan` | 실행될 check/scope 미리보기 | 아니오 | `--task`, `--profile` | 0 |
| `fingerprint` | 현재 fingerprint 계산 | 아니오 | `--task` | 0 |
| `transition` | 상태 전이 | 예 | `--task --status`, `--trust` | 0 |
| `revise` | DRAFT 로 되돌리고 revision+1 | 예 | `--task --reason` | 0 |
| `review` | self-review 기록 (standard 비보호 T1/T2, REVIEW 상태) | 예 | `--task --decision <json>` | 0 |
| `approval-request` | 필요한 사용자 승인 범위 조회 | 아니오 | `--task --phase design\|review\|release\|exception`, `--check-id` | 0 |
| `approve` | 사용자 동의를 receipt 로 기록 | 예 | `--task --record <json>` | 0 |
| `attach` | adr/approval/exception 레코드 등록(승인 아님) | 예 | `--task --kind --path` | 0 |
| `archive` | DONE task 를 `Docs/Archive/<id>-r<rev>` 로 이동. 실행 요약, 해시 확인된 산출물, 설정을 `EVIDENCE.zip` 에 담음 | 예 | `--task` \| `--recover`, `--include-members` | 0 |
| `init` | 프로젝트에 엔진 도입 (kit 쪽 엔진에서 실행) | 예 | `--target`, `--preview`, `--domains a,b`, `--ci` | 0 |
| `inspect` | 도입/도구 진단 | 아니오 | `--target` | 0 |
| `upgrade` | 관리 엔진 파일 업그레이드 (kit 쪽 엔진에서 실행) | `--apply` 만 | `--target`, `--baseline`, `--apply` | 0 |
| `restore` | 업그레이드 트랜잭션 복원 | 예 | `--target --transaction` | 0 |
| `loop start` | 큐 생성 | 예 | `--plan <json>` | 0 |
| `loop status` | 큐/lease/budget 조회 | 아니오 | — | 항상 0 (읽기 전용) |
| `loop next` | 다음 행동 선택·기계 단계 자동 실행 | 예 | `--worker` | `WAITING`/`BUSY`/`PAUSED_LIMIT`/`FAIL`=1 |
| `loop complete` | 에이전트 행동 결과 보고 | 예 | `--token --outcome --decision <json>` | 0 |
| `loop recover` | 중단된 lease 정산(재실행 안 함). 다음 `next`가 액션을 다시 제안 | 예 | `--token --reason` | 0 |
| `loop retry` | 에이전트가 원인을 고친 waiting 해제. 사용자 몫 waiting은 거부 | 예 | `--task --reason` | 0 |
| `loop stop` | 사용자가 요청한 자동 재개 일시 정지. 큐는 그대로, 다음 `next`가 재개 | 예 | `--reason` | 0 |
| `loop reconcile` | `revise` 된 task 를 큐에 다시 수용 | 예 | `--task --reason` | 0 |
| `loop renew` | 추가 실행 예산, 또는 task가 닿은 실패 정지 해제. 승인이 아니다 | 예 | `--task` \| `--queue`, 그리고 `--auto --decision <진단.json>` 또는 `--reason`과 `--extra-minutes`/`--extra-attempts` | 0 |

check 명령의 `argv[0]` 는 PATH/PATHEXT 로 해석되므로 Windows 에서도 `npm`, `npx`, `pnpm` 을 `.cmd` 없이 쓴다.

## 4. Verification 프로필

| 프로필 | 허용 상태 | 용도 | 포인터 |
|---|---|---|---|
| `Policy` | DRAFT 제외 | `policy_checks` 만. 시도 횟수 미차감 | — |
| `Baseline` | DRAFT (prepare 후) | 변경 전 증거. policy check 는 PASS 필수, 나머지는 실제 실행된 FAIL 허용. DRAFT 이후 동결 | `baseline_run` |
| `Fast` | IN_PROGRESS, VERIFYING | 빠른 피드백 | — |
| `Task` | IN_PROGRESS, VERIFYING | scopes 설정 + task 수준 scope 의 completion | `full_run` |
| `Phase` | IN_PROGRESS, VERIFYING | `SCOPE.json` level `phase` 의 completion. members 전원 DONE 필요 | `full_run` |
| `Full` | IN_PROGRESS, VERIFYING | 프로젝트 전체. scopes 미설정 시 completion. 항상 completion 으로 인정됨 | `full_run` |
| `Release` | DONE + T4 | 현재 completion 증거 + release 승인 필요 | `release_run`, `release_status=READY` |

- completion 프로필: `verification.scopes` 없음 → `Full`; 있음 → `Phase`(SCOPE level phase) 또는 `Task`.
- Fast/Task/Phase/Full 은 실행 전 policy gate 와 budget 을 검사하고 attempt 를 1 차감한다. 실패한 가장 넓은 profile 이상의 PASS 면 failed_attempts 를 0 으로 되돌린다. 더 좁은 PASS 는 자기 예약분만 환불한다. 순수 시간 예산 중단이면 예약분만 환불하고 결과는 BLOCKED 로 남는다. 같은 profile 의 직전 run 과 check, task 리비전, 승인된 예외, 트리, 검증 설정이 모두 같으면 결과와 요약의 `repeat` 에 그 run 이 남는다. 같은 실패 반복 횟수도 그 실패들 이상 넓은 profile 의 PASS 에서만 0 이 된다. completion 프로필 시작 시 기존 `full_run` 은 지워진다.
- T4, broad path(`pipeline.config.yaml`, `package.json`, lock 파일 등), 소유 component 가 모호한 경로는 scope 를 프로젝트 전체로 확장한다. Fast 는 T4 여도 확장하지 않는다.
- T3·보호 변경은 확장하지 않는다. 대신 Baseline/Task/Phase 에 그 task 도메인과 보호 규칙의 필수 check 를 더한다. 프로젝트 전체 검증은 통합 시점의 Phase·Full·Release 에서 한다.

## 5. `loop` 자동 진행

```
loop start --plan plan.json
repeat:
  loop next --worker claude
    ACTION_REQUIRED → action 수행 → loop complete --token <t> --outcome <o> --decision d.json → (CONTINUE) → 다시 next
    COMPLETE        → 종료
```

`loop next` 는 Baseline, READY, IN_PROGRESS, Fast, VERIFYING, completion run, REVIEW 전이, DONE 을 스스로 실행하고, 에이전트가 필요한 지점에서만 멈춘다.

| `action` | 할 일 | 허용 outcome |
|---|---|---|
| `PLAN` | task 문서 작성 후 직접 `prepare` 실행 | `prepared`, `blocked` |
| `IMPLEMENT` / `REPAIR` | 제품 코드만 수정. task 문서·STATE 변경, 수동 `run`/`transition` 금지 | `implemented`, `blocked` |
| `REVIEW` | 소스를 바꾸지 않고 completion 보고서와 diff 검토 | `reviewed`(T1/T2 는 decision 이 self-review 로 기록됨), `changes_required`(→IN_PROGRESS, REPAIR), `blocked` |

| `loop next` status | 의미 | 대응 |
|---|---|---|
| `ACTION_REQUIRED` | lease 발급(`token`,`task_id`,`action`). REPAIR 는 `repair` 에 원인을 담는다 | 수행 후 `loop complete`. 턴을 끝내지 않는다 |
| `CONTINUE` | (`complete`/`retry`/`reconcile` 응답) 확인일 뿐 | `loop next` |
| `COMPLETE` | 모든 task DONE + gate 통과 | 보고, 필요 시 `archive` |
| `WAITING` | `scope: workspace`(미완료 Git 작업) 또는 `tasks[].reason`. 대기마다 `owner`와 `instruction` | `owner`가 `agent`면 원인을 고치고 `instruction`대로 retry 또는 `next`. `user`와 `dependency`는 보고로 모은다 |
| `BUSY` | 다른 세션의 에이전트 lease, 또는 아직 살아 있는 프로세스 | 그 세션이 끝났음을 확인한 뒤 `loop recover` → `next`. 죽은 기계 lease는 `next`가 스스로 정산한다 |
| `PAUSED_LIMIT` | queue budget 소진 | 묻지 않는다. `auto_renew`를 따른다. `progress`면 `loop next`, `diagnosed`면 진단 후 `command` 실행. `allowed`가 false일 때만 보고. warn 시간은 중단 아님 |
| `RECOVERED` | (`recover` 응답) lease 정산 | `resume`이 true면 `loop next`, false면 `handoff` 보고 |
| `STOPPED` | (`stop` 응답) 자동 재개 일시 정지 | 사용자가 재개를 요청하면 `loop next` |
| `FAIL` | stderr 오류 | `troubleshooting.md` |

- `owner`: 대기마다 붙는다. `agent`는 에이전트가 풀 대기, `user`는 사람이 답할 대기, `dependency`는 스스로 풀리는 대기다. 에이전트 몫 실패가 진척 없이 세 번 이어지면 `user`가 된다.
- `resume`: 에이전트 몫의 일이 남았는지. true인 동안 턴을 끝내지 않는다. 플러그인 Stop 훅도 이 값을 본다.
- `handoff`: `resume`이 false일 때 붙는다. 사용자에게 한 번에 보고할 항목이다.
- `repair`: 실패한 실행의 `run_id`, `profile`, 실패 check의 `id`·`status`·`reason`·`exit_code`·`log`. 또는 변경을 요구한 리뷰 결정 `review`.
- `auto_renew`: 한도에 닿은 큐(`PAUSED_LIMIT`, `loop status`)와 WAITING의 task 정지에 붙는다. `allowed`, `mode`(`progress`/`diagnosed`/`user`), `why`, `command`를 담는다. 정지에는 `repair`와 진단 절차를 담은 `instruction`도 붙는다. 절차는 [continuous.md](continuous.md) "예산".
- `commit_point`: DONE task만 트리에 있고 다른 task가 아직 구현을 시작하지 않은 시점에 붙는다. `tasks`, `message`, `instruction`을 담는다. 같은 revision은 한 번만 제안된다. 상시 지시나 프로젝트 CLAUDE.md가 task별 커밋을 요구할 때만 이때 커밋한다. 묻지 않는다. 커밋은 증거를 바꾸지 않는다.

revision 이 바뀐 task 는 `loop reconcile` 전까지 진행되지 않는다. 완료된 큐는 다음 `loop start` 때 `Docs/Work/AUTOPILOT-<queue_id>.json` 으로 보존된다.

## 6. JSON 형식

plan (`loop start --plan`):
```json
{"objective": "왜 이 큐를 도는가",
 "tasks": [{"task_id": "A-001", "depends_on": []}, {"task_id": "A-002", "depends_on": ["A-001"]}],
 "completion_gate": "queue", "max_steps": 100, "elapsed_minutes": 120,
 "implementation_groups": [{"phase": "PH-1", "order": ["A-001", "A-002"]}]}
```
필수는 `objective`, `tasks` 뿐. `completion_gate`: `queue`(기본) | `merge`. 기본 `max_steps` 100, `elapsed_minutes` 120. 큐에 넣는 Phase 는 모든 member 를 `depends_on` 에 명시해야 한다. `implementation_groups` 는 scopes 설정, order ≥2, 전원 DRAFT + prepare 완료가 조건이다.

decision (`loop complete --decision`, `review --decision`):
```json
{"choice": "무엇을 결정했는가", "rationale": "근거", "alternatives": ["검토한 대안 ≥1"], "risks": []}
```
모든 문자열은 공백만으로 채울 수 없다. `blocked` outcome 에서는 `rationale` 이 waiting 사유로 기록된다.
