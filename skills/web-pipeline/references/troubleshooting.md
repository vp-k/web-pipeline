# Troubleshooting

오류는 stderr 의 `{"status":"FAIL","error":"..."}` (exit 1), check 의 `reason`, 또는 `loop next` 의 `tasks[].reason` 으로 나온다. 아래 문자열(또는 고정 접두부)로 찾는다.
먼저 볼 것: `python -m web_pipeline status` · `python -m web_pipeline validate --task <id>` · `Reports/Pipeline/<run_id>/summary.json` 과 `logs/`.

## 설정 / 프로젝트 준비

| 문자열 | 원인 | 복구 |
|---|---|---|
| `Project is NOT_READY; configure sources, commands and Git baseline` | `project.mode` 가 `project` 가 아니거나 `project.ready` 가 `true` 가 아님 | `pipeline.config.yaml` 에서 `sources`, `verification.commands`, `project.supported_domains` 를 채우고 첫 commit 후 `ready: true` → `python -m web_pipeline validate` |
| `Required project commands are disabled: <ids>` | `tracked` 프로젝트에서 `policy_checks` 또는 지원 도메인의 필수 check 가 `enabled: false` | 해당 id 에 `enabled: true` + 실제 `argv`. 쓰지 않는 도메인이면 `supported_domains` 에서 제거. task 없이 기능을 만들 거면 `"workflow": "lean"` 과 `Docs/Runbooks/LEAN.md` |
| `No enabled check runs in <profile>` | lean `check` 가 돌릴 실제 check 가 없음 | lint, typecheck, unit, build 중 하나 이상을 실제 `argv` 로 켠다 |
| `<label>/<profile>: <check> cannot execute in required profile` | 필수 check 의 `profiles` 에 해당 프로필 없음 | 그 check 의 `profiles` 에 프로필 추가 |
| `Configuration must be JSON-compatible YAML` | config 는 JSON 문법만 허용 | YAML 전용 문법(주석, 따옴표 없는 키) 제거 |
| `compound shell execution forbidden for <id>; use an explicit script file` | `argv` 가 `cmd`, `sh -c`, `powershell -Command` 등 | 도구를 직접 호출(`["npm","run","lint"]`)하거나 `["pwsh","-NoProfile","-File","Scripts/x.ps1"]` / `["bash","Scripts/x.sh"]` |
| `A ready project requires Git history to inspect output exclusions` | commit 없는 저장소 | `git init` → `git add -A` → `git commit` |
| `Output exclusion contains tracked source: <name>` | `generated_paths`/report root 안에 Git 추적 파일 존재 | `git rm -r --cached <path>` + commit, 또는 그 경로를 `generated_paths` 에서 제거 |
| `Output exclusions cannot hide governance or source documents` | 제외 경로가 `Docs/`·`sources` 문서를 덮음 | `generated_paths` 를 빌드 산출물 디렉터리로 한정 |
| `Link paths are forbidden: <rel>` | 경로에 symlink/junction | 실제 디렉터리로 교체. `pnpm` 링크 등은 `node_modules` 안에만 둔다 |

## 상태 파일 / 잠금 / 유지보수

| 문자열 | 원인 | 복구 |
|---|---|---|
| `STATE.md must contain exactly one state block` / `Invalid state JSON` | STATE.md 를 손으로 편집해 블록이 깨짐 | `git checkout -- Docs/Work/<id>/STATE.md` 로 마지막 정상본 복원. 값을 직접 고치지 않는다 |
| ``Another operation holds lock <name> (pid N, since <utc>); run `locks` to inspect it`` | 살아 있는 다른 엔진 프로세스가 같은 작업을 잡고 있다(죽은 프로세스의 락은 자동 회수되므로 보통 실제 실행 중) | `python -m web_pipeline locks` → `alive: true` 면 끝날 때까지 대기. `false` 로 남아 있다면 `locks --clear-stale` |
| `Engine maintenance is active; retry after it completes` | `.pipeline-locks/upgrade.lock` 존재 | upgrade/restore 종료 대기. 죽은 PID 면 `locks --clear-stale` 후 `upgrade`/`restore` 상태 확인 |
| `Interrupted archive requires archive --recover before continuing` | `Docs/Work/ARCHIVE_PENDING.json` 잔존 | `python -m web_pipeline archive --recover` 후 archive 재시도 |
| `Unfinished Git integration: <marker>...` | merge/rebase/cherry-pick/revert 미완료, unmerged index | 충돌 해결 후 `git merge --continue` 등으로 마치거나 사용자 확인 후 `--abort`. 변경을 버려서 우회하지 않는다 |

## prepare / transition

| 문자열 | 원인 | 복구 |
|---|---|---|
| `missing or empty required task document: <name>` | tier 에 필요한 문서 없음(T2+ `PLAN.md`, T3+ `EXEC_PLAN.md`, T4 `RELEASE.md`) | 문서를 실제 내용으로 작성 → `prepare` |
| `unfilled template placeholder in required task document: <name>` | `TBD`/`TODO`/`UNSET` 만 있는 줄 | 그 줄을 실제 내용으로 교체 |
| `ACCEPTANCE.json must contain populated criteria with checks` / `acceptance references unknown checks: [...]` | 기준에 check 가 없거나 config 에 없는 id | 각 criterion 의 `checks` 를 `verification.commands` 의 id 로 |
| `Acceptance check <id> must be enabled and executable in Full` | 참조 check 가 disabled 이거나 `profiles` 에 `Full` 없음 | config 에서 enable + `Full` 추가 |
| `base_ref defaults to the current commit, but this repository has no commit yet` | 커밋이 하나도 없는 저장소에서 `new` | 엔진·설정·문서를 한 번 커밋한 뒤 `new` |
| `project tasks require a Git base_ref: rerun prepare with --base-ref <revision>` | 옛 task 에 `base_ref` 가 없음 | DRAFT 에서 `prepare --task <id> --base-ref <rev>`. 보통 task 를 시작한 커밋 |
| `cannot inspect diff from base_ref '<ref>': ...` / `base_ref '<ref>' does not name a commit in this repository` | ref 가 저장소에 없음 | `git rev-parse <ref>` 로 확인 후 fetch. ref 자체가 틀렸으면 DRAFT 에서 `prepare --base-ref <rev>`, 그 뒤 상태면 `revise` 후 같은 방법 |
| `base_ref '<ref>' must be a git revision, not an option` | `-`로 시작하는 값(`--output=…` 등)을 base_ref 로 넘김 | 커밋 해시·브랜치·태그만 쓴다 |
| `only DRAFT tasks can be prepared; revise the task first` | DRAFT 가 아님 | `python -m web_pipeline revise --task <id> --reason "<why>"` → `prepare` |
| `task fingerprint is stale; revise the task` / `<id>: source fingerprint is stale` / `task must be prepared with a current fingerprint; revise after changing scope or docs` | `prepare` 이후 task 문서, ADR, `CLARIFICATIONS.json` 이 인용한 문서, 경계 계약, 승인 규칙(`approval_policy`, 보호 rule 의 `tier`·`roles`), 분류(path rule 승격 포함)가 변함. 그 밖의 config 편집은 무관 | 의도한 변경이면 `revise` → `prepare` → Baseline 부터. 의도하지 않았으면 그 파일을 되돌린다 |
| `READY requires a Baseline run` / `Baseline run is required` | Baseline 미캡처 | DRAFT 에서 `python -m web_pipeline run --task <id> --profile Baseline` |
| `Baseline is frozen after DRAFT; revise the task before recapturing it` | DRAFT 밖에서 Baseline 시도 | 변경 후 재캡처는 금지. 정말 필요하면 변경을 분리(stash/branch)하고 `revise` |
| `<Profile> requires IN_PROGRESS or VERIFYING state` / `<Profile> is forbidden while task is DRAFT` | 상태와 프로필 불일치 | `status --task <id>` 의 `next` 를 따른다 |
| `invalid transition: A -> B` / `Use revise to return to DRAFT and increment revision` | 허용되지 않는 전이 | 전이표대로 한 단계씩. DRAFT 복귀는 `revise` 뿐 |
| `T3/T4 task requires an accepted ADR` / `protected scope lacks an accepted ADR: [...]` / `ADR is not ACCEPTED: ` / `stale or mismatched ADR: ` | ADR 없음·`PROPOSED`·scope 부족·옛 revision | ADR 작성(현재 `task_id`/`revision`, `status: ACCEPTED`, 보호 변경 전부를 scope 에) → DRAFT 에서 `attach` → `prepare` |

## Clarification

| 문자열 | 원인 | 복구 |
|---|---|---|
| `planning analysis must cover each required area exactly once` / `planning analysis incomplete: <area>` | 분석 area 누락·중복 | 모든 area 를 한 번씩 기록 |
| `unresolved material clarification <id>: <question>` | material 질문 미해결 | 사용자에게 그 질문을 묻고 답을 기록. 추측으로 채우지 않는다 |
| `planning record task/revision is stale; retain answers and reanalyze this revision` | `revise` 후 기록이 옛 revision | 답은 유지하고 `revision` 갱신 + 재분석 |
| `planning source excerpt no longer matches: <ref>` | 인용한 문서가 바뀜 | 현재 문서에서 excerpt 재인용, 의미가 바뀌었으면 재분석 |

## 검증 run / 증거

| 문자열 | 원인 | 복구 |
|---|---|---|
| `missing, disabled, or not enabled for profile` (`NOT_RUN`) | 선택된 check 가 config 에서 실행 불가 | check 를 enable/프로필 추가. config 변경이므로 `revise` 필요 |
| `source changed during verification` (check `source-stability`) | check 가 트리에 파일을 쓰거나 실행 중 편집 | 산출물을 `$PIPELINE_EVIDENCE_DIR` 또는 `generated_paths` 로 보내고, run 중 편집 금지 → 재실행 |
| `command left running descendant processes` | check 가 dev server/watch 를 남김 | 테스트 스크립트가 자식 프로세스를 직접 종료하도록 수정(watch 모드 금지) |
| `timeout` / `exit code N` | check 실패 | `logs/<id>.log` 를 읽고 **코드**를 고친 뒤 재실행. 같은 실패 3회 전에 접근을 바꾼다 |
| `Test evidence invalid: ...` (`Insufficient executed tests (zero/skip-only is not PASS)`, `Test skip allowance exceeded`, `Required test groups were not executed`) | test report 가 정책 미달 | 테스트를 실제로 실행·추가. skip 으로 통과시키지 않는다 |
| `frontend completion/Release requires screenshots/manifest.json` | frontend task 의 completion run 에 manifest 없음 | check 가 `$PIPELINE_EVIDENCE_DIR/screenshots/manifest.json` 에 `[{kind,path,width,height,url}]` 기록 |
| `both desktop and mobile screenshots are required` / `wrong declared <kind> screenshot dimensions` / `wrong decoded screenshot dimensions: ` | 크기·종류 불일치 | `desktop` 1440x900, `mobile` 390x844 (config `evidence`) 로 실제 PNG 캡처 |
| `Pillow is required to validate screenshot evidence` | 의존성 누락 | `python -m pip install -r requirements-pipeline.txt` |
| `run code snapshot is stale` / `run task/source fingerprint is stale` / `verification policy changed since run` | run 이후 코드·task 문서·검증 정책이 변함 | 코드나 검증 정책만 변했으면 completion 프로필 재실행. fingerprint 면 `revise`. DONE task 는 봉인으로 판정하므로 이 오류가 나지 않는다 |
| `Completion requires <expected> or Full evidence` / `Completion run is required` | `full_run` 이 없거나 잘못된 프로필 | `verification-plan --task <id>` 의 프로필 또는 `Full` 실행 |
| `acceptance criteria lack PASS evidence: ` / `acceptance criteria reference checks absent from evidence: ` | 기준의 check 가 run 에서 PASS 가 아님 | 해당 check 를 통과시키고 completion run 재실행 |
| `artifact integrity failure: <rel>` / `check log is not hash-bound` | `Reports/Pipeline/<run>` 파일이 수정·삭제됨 | 증거는 복구 불가. 새 run 을 실행 |
| `policy gate failed: <errors>` | `secret-detection`/`dependency-policy` 등 실패 | 나열된 오류를 고친다. 예외는 사용자 `exception` 승인뿐 |

## Budget / loop

| 문자열 | 원인 | 복구 |
|---|---|---|
| `failed-attempt limit reached; use loop renew --task` / `iteration active-time limit reached; use loop renew --task` | task budget 소진 | 묻지 않는다. `loop next`/`loop status`의 `auto_renew`를 따른다. 시간만 소진되고 진척이 있으면 `loop next`가 스스로 늘린다. 실패 시도 소진은 진단 절차([continuous.md](continuous.md) "진단 절차") 후 `loop renew --task <id> --auto --decision <json>`. `allowed`가 false일 때만 보고한다 |
| `queue step limit reached; use loop renew --queue --extra-attempts` / `queue active-time limit reached; use loop renew --queue --extra-minutes` | queue budget 소진(`PAUSED_LIMIT`) | 묻지 않는다. `auto_renew.mode`가 `progress`면 `loop next`. `diagnosed`면 task가 끝나지 않은 원인을 진단한 뒤 `loop renew --queue --auto --decision <json>`. `allowed`가 false일 때만 보고한다 |
| `Interrupted verification reservation; inspect processes then loop renew --task to settle budget` | run 도중 프로세스가 죽음 | 남은 check 프로세스와 소유권 확인 → 종료된 실행의 효과 조사 → 이미 승인된 복구/예산 요청 범위에서 `loop renew --task`. 살아 있는 다른 작업은 종료하지 않음 |
| `same-failure limit reached` / `external retry limit reached` | 동일 failure fingerprint 3회 / 외부 BLOCKED 연속 2회 | 시험 삼아 고치기를 멈춘다. 자기 가설을 적고 `pipeline-diagnostician`의 독립 가설과 맞춘 뒤 원인을 고친다. check 명령을 직접 돌려 확인하고 `loop renew --task <id> --auto --decision <json>`. `auto_renew.allowed`가 false인 정지나 프로젝트 밖 원인은 사용자에게 보고한다. `autonomy.renewals: user`면 사용자 요청으로만 푼다 |
| `An agent action from another or an ended session is unfinished` (`BUSY`) | 다른 세션이 받은 에이전트 lease | 그 세션이 더 일하지 않는지 확인한다. `loop recover --token <t> --reason "<inspection notes>"` → `loop next`. 액션이 다시 제안된다 |
| `Unfinished action must be completed or recovered first` | lease가 열린 채 retry/renew | 같은 세션이면 `loop next`가 액션을 다시 내준다. 마치고 `loop complete`. 끊긴 세션이면 `loop recover` |
| `Task state changed during action; recover explicitly` / `Task revision changed...` / `Task scope changed...` | lease 중 수동 `run`/`transition`/`revise`/문서 편집 | `loop recover` → `loop next`. lease 중에는 코드만 편집한다 |
| `<id> is waiting on the user; report to the user` | 사용자 몫 대기에 retry. 승인 대기, `blocked` 완료, 진척 없는 실패 3회가 그 예다 | 사용자에게 보고한다. 답을 받은 뒤 `loop renew --task <id> --reason "<사용자의 말>"` → `loop next` |
| `This same failure was already released N time(s) after a diagnosis` | 진단 후 같은 실패가 `autonomy.same_failure_releases`번 넘게 되풀이 | 진단 결정 파일들과 실패 run을 사용자에게 보고한다. 수정이 원인을 잡지 못한 것이다 |
| `automatic releases since the last user renewal reached the cap` | 자동 갱신이 `autonomy.max_auto_renewals`번에 닿음 | 진척과 남은 원인을 사용자에게 보고한다. 사용자 갱신 뒤 다시 센다 |
| `Review changed source; do not approve unverified changes` | REVIEW action 중 트리가 변함(outcome 과 무관하게 거부) | 리뷰 중 만든 편집을 되돌린 뒤 `--outcome changes_required` 로 complete → 수정은 이어지는 `REPAIR` action 에서 |
| `Revision differs from authorized queue; scope must be reconciled explicitly` | queue 시작 후 `revise` | `loop reconcile --task <id> --reason "<why>"` (`revise` 로 만든 DRAFT revision 이어야 함) |
| `Queue already exists; resume it, or use loop renew...; never reset history` | `loop start` 중복 | `loop next` 로 이어간다. `AUTOPILOT.json` 삭제 금지 |
| `Baseline did not establish valid pre-change evidence` | Baseline 이 검증 불가(예: `NOT_RUN`/`BLOCKED`) | summary 의 원인을 고치고 `loop retry` |

## Review / approval

| 문자열 | 원인 | 복구 |
|---|---|---|
| `Current local review required: review --task <id> --decision <JSON>, or loop reviewed completion` | standard T1/T2 의 self-review 없음 | diff 와 completion report 를 검토 → `python -m web_pipeline review --task <id> --decision <file>` |
| `Local review is stale; review the verified source and completion report` | review 후 코드/run 변경 | completion run 재실행 → 다시 `review` |
| `missing valid <phase> approval for exact role <role> ...` | 필요한 승인 없음·stale | `approval-request` → 현재 STATE·기존 대화·기록 대조 → 같은 범위의 실제 동의 전사 또는 증거 복구 → 새 결정이 남을 때만 질문 |
| `Stale or mismatched approval request: <key>` / `User approval fingerprint is stale` / `User approval does not bind the completion summary bytes` | 레코드가 현재 request 와 다름 | 현재 request와 이전 동의의 바인딩을 대조. 단순 전사 오류는 원문대로 복구. 실제 범위·리비전·증거 변경이면 변경점을 제시한 뒤 새 동의 |
| `Design approval must precede implementation` | IN_PROGRESS 이후 design 승인 시도 | design 승인은 `DRAFT`/`READY`/`BLOCKED` 에서만 기록된다. `revise` → `prepare` → design 승인 → 진행 |
| `Strict policy requires signed approvals; user receipts are not accepted` / `an external trust file is required (--trust or WEB_PIPELINE_TRUST)` | strict policy | 사람 승인자의 서명 레코드 + 프로젝트 외부 trust 파일. 에이전트가 키를 만들지 않는다 |

## init / upgrade / archive

| 문자열 | 원인 | 복구 |
|---|---|---|
| `init would overwrite existing files: <list>` | 대상에 동명 파일 존재 | `init --target <dir> --preview` 의 `conflicts` 확인 → 사용자와 상의해 이동/병합. 덮어쓰지 않는다 |
| `Locally modified/missing managed files: <list>` | 영수증에 기록된 엔진 파일(`web_pipeline/`, `Schemas/`, `Scripts/`의 엔진 파일)을 수정·삭제함. `Scripts/` 에 프로젝트가 **추가한** 파일은 `project_owned` 로 보존되어 해당 없음 | `git checkout -- <file>` 로 원복 후 `upgrade`. 엔진 수정은 kit 에서 |
| `Project files collide with new engine files; rename them first: <list>` | 프로젝트가 `Scripts/` 에 추가한 파일이 새 엔진 파일과 같은 이름 | 프로젝트 파일 이름을 바꾼 뒤 `upgrade` |
| `Legacy install requires --baseline with its known original engine directory` | `.pipeline-install.json` 없는 설치 | `upgrade --target <dir> --baseline <original-kit-dir>` |
| `Only compatible 2.6+ upgrades supported; no downgrade or implicit migration` | 2.6 미만이거나 downgrade | 지원 안 됨. 사용자에게 보고 |
| `Stop active pipeline operations before maintenance: <names>` | `upgrade`/`restore` 중 살아 있는 프로세스의 lock 존재(죽은 락은 자동 정리됨) | `locks` 로 PID 확인 → 그 작업이 끝날 때까지 대기 |
| `Unfinished upgrade requires restore: <txn>` / `Project changed during upgrade; restore transaction <txn>` | 중단된 upgrade | `python -m web_pipeline restore --target <dir> --transaction <txn>` |
| `only a DONE task can be archived: ` / `Phase evidence must be archived together: archive --task <phase> --include-members` | 대상 오류 | 메시지의 명령 그대로 |
| `Refusing to archive a potential local credential file: <rel>; isolate credentials before verification` | 트리에 `.env*`, `*.pem`, `*.key` 등(ignore 여부 무관) | 파일을 프로젝트 밖으로 옮김 → tree digest 가 변하므로 completion run 부터 다시 |

## Windows

- **CRLF**: fingerprint, 승인 receipt, 엔진 manifest 는 줄바꿈을 무시한다. 도입은 엔진·`Docs`·설정에 `eol=lf` 를 `.gitattributes` 에 병합한다. 제품 코드의 tree digest 는 여전히 바이트 해시다. checkout 마다 줄바꿈이 바뀌면 `run code snapshot is stale` 가 난다 → `git config core.autocrlf false` + `.gitattributes` 에 `* text=auto eol=lf`.
- **BOM**: 엔진의 모든 JSON/텍스트 읽기(config, STATE.md, `ACCEPTANCE.json`, `CLARIFICATIONS.json`, `SCOPE.json`, ADR, `--plan`/`--decision`/`--record`)가 UTF-8 BOM 을 허용한다(2.11+). 다만 BOM 은 tree digest 에 포함되는 바이트이므로, 파일을 다시 저장하며 BOM 을 붙였다 뗐다 하면 fingerprint 가 stale 해진다 → 한 가지 방식(BOM 없음 권장)으로 통일.
- **명령**: `argv[0]` 는 PATH/PATHEXT 로 해석된다. `["npm","run","test"]` 그대로, `.cmd` 나 `cmd /c` 불필요(후자는 금지).
- **프로세스**: image name 으로 죽이지 않는다(`taskkill /IM node.exe` 금지). `python -m web_pipeline locks` 또는 log 에서 PID 확인 → `taskkill /PID <pid> /T`.
- 경로의 junction(`mklink /J`)도 `Link paths are forbidden` 대상.

## What never to do to get unstuck

- `STATE.md` 의 status, run pointer, `iteration` 카운터, `AUTOPILOT.json` 을 손으로 편집
- 테스트/lint 규칙을 약화·삭제·skip 하거나 `min_tests`·`timeout_seconds` 를 통과용으로 조정
- 변경을 넣은 뒤 Baseline 재캡처, 또는 증거(`Reports/Pipeline/*`, `LOCAL_REVIEW-*`, `USER_APPROVAL-*`) 삭제·수정
- 진단 없이 `loop renew --auto`, `--auto` 없이 사용자 지시도 없는 `loop renew`, 사용자가 말하지 않은 동의로 `approve`
- `.pipeline-locks/*.lock` 을 PID 확인 없이 삭제, `ARCHIVE_PENDING.json`·`.pipeline-upgrades/` 삭제
- 막힌 task 를 지우고 같은 id 로 재생성, `web_pipeline/` 엔진 파일 수정
