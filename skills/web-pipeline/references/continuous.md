# 큐로 계속 개발하기 (`loop`)

사용자가 "계속 개발해", "끝날 때까지 반복해", 또는 기존 큐 재개를 요청했을 때 쓴다. 단발성 리뷰·상태 요청을 구현으로 바꾸지 않는다. 엔진 동작의 세부는 프로젝트의 `Docs/Runbooks/CONTINUOUS.md`.

## 큐 만들기 또는 재개

- `Docs/Work/AUTOPILOT.json`이 이미 있으면 `python -m web_pipeline loop status`로 확인하고 **재개**한다. 새로 시작하지 않는다.
- 커밋 방식을 묻느라 멈추지 않는다. 사용자의 상시 지시나 프로젝트 CLAUDE.md가 task별 커밋을 요구할 때만 task마다 커밋한다. 그 밖에는 커밋하지 않고 제안된 메시지를 최종 보고에 모은다.
- 범위 안의 DRAFT 작업과 문서를 만든다. 없는 기능을 지어내지 않는다.
- 새로 도입한 프로젝트의 첫 구현은 [adoption.md](adoption.md)의 "첫 기능을 끝까지"를 먼저 따른다. 첫 기능과 선행 작업만 큐에 넣거나, 이후 기능이 첫 기능의 Phase/작업에 `depends_on`하도록 한다.

계획 파일은 `Docs/Work/` 아래에 둔다:

```json
{
  "objective": "합의된 프로필 기능과 테스트 완료",
  "max_steps": 100,
  "elapsed_minutes": 120,
  "tasks": [
    {"task_id": "WEB-101", "depends_on": []},
    {"task_id": "WEB-102", "depends_on": ["WEB-101"]}
  ]
}
```

- 빈 `depends_on`은 "독립적으로 스케줄 가능"이라는 뜻이지, 공유 코드 변경의 영향을 받지 않는다는 뜻이 아니다.
- 의존성은 상태 문자열이 아니라 **현재 유효한 DONE**(필요한 승인 포함)을 요구한다. 진행하려고 의존성을 빼지 않는다.
- 작은 연결 기능은 하나의 task로 처리할 수 있다. 의도적으로 분할한 멤버가 프론트·백엔드 양쪽의 구현을 필요로 할 때는 `implementation_groups`를 쓴다(`Docs/Runbooks/IMPLEMENTATION_GROUPS.md`): 계약·범위 정의 → 모든 멤버와 Phase `prepare` → 모든 멤버 Baseline·진입 게이트 → 그룹 `order`대로 백엔드, 프론트 구현 → 멤버별 Fast/Task/리뷰 → Phase 검증·리뷰. 그룹 내부의 `depends_on`은 거부된다.

```console
python -m web_pipeline loop start --plan Docs/Work/loop-plan.json
python -m web_pipeline loop next
```

워커 라벨 기본값 `claude`는 실행 라벨이지 사람이 아니다. `--trust`는 strict이거나 기존 서명 기록이 있을 때만 준다.

## 반복 절차

1. `loop next` — 정당한 전이와 실제 Baseline/Fast, 설정된 Task/Phase/Full 검증을 에이전트 작업이 필요해질 때까지 진행한다.
2. `ACTION_REQUIRED`면 작업, 현재 증거, 액션을 확인한다.

   | 액션 | 할 일 | 완료 outcome |
   | --- | --- | --- |
   | `PLAN` | 문서·계약·수용 기준 매핑·등급에 필요한 ADR 초안 작성 후 CLI로 `prepare`. Baseline 전에 제품 코드를 바꾸지 않는다 | `prepared` |
   | `IMPLEMENT` | 준비된 범위만 구현 | `implemented` |
   | `REPAIR` | 응답의 `repair`부터 읽는다. 실패한 check와 로그, 또는 변경을 요구한 리뷰 결정이 들어 있다. 가설을 세워 고치고 테스트와 범위를 보존한다. 같은 명령을 그냥 다시 돌리지 않는다 | `implemented` |
   | `REVIEW` | 소스를 고치지 않고 코드·수용 기준·완료 증거를 검토한다. 사용 가능한 `pipeline-reviewer`에 맡긴다. 기능이 없으면 별도 로컬 검토를 수행하고 자체 리뷰로 기록한다 | `reviewed` 또는 `changes_required` |

   진행할 수 없으면 정직한 사유와 함께 `blocked`.
3. 결정 JSON을 **그 작업의 `Docs/Work/<TaskId>/` 안에** 쓴다. 필수 필드: `choice`, `rationale`, `alternatives`(실제로 고려한 대안 1개 이상), `risks`. 의미 있는 대안이 없으면 지어내지 말고 왜 없는지 쓴다. 자격 증명·개인정보를 넣지 않는다.
4. `python -m web_pipeline loop complete --token <token> --outcome implemented --decision Docs/Work/WEB-101/decision-001.json`
   outcome은 작업을 PASS나 DONE으로 만들지 않는다. 엔진이 선행 조건을 검증한다.
5. `CONTINUE`면 **턴을 끝내거나 계속할지 묻지 말고** 바로 `loop next`. 짧은 진행 보고만 남긴다. 실패 수리, 리뷰 재작업, 다음 작업 선택은 모두 같은 요청의 일부다.
6. `loop next` 응답에 `commit_point`가 있으면 DONE task만 작업 트리에 있는 시점이다. task별 커밋이 요구된 경우에만 `git status`를 확인하고 `message`로 커밋한 뒤 계속한다. 묻지 않는다. 같은 revision은 한 번만 제안된다.
   - 커밋은 task 증거를 바꾸지 않는다. `base_ref`는 고정된 커밋이고 tree digest는 파일 내용만 본다.
   - 다른 task가 구현을 시작했으면 제안이 나오지 않는다. 섞인 트리를 커밋하지 않는다.

standard의 보호되지 않은 T1/T2에서 `reviewed`는 소스에 묶인 로컬 리뷰를 남겨 로컬 리뷰 게이트를 충족한다. 이는 자기 리뷰·자문 증거이며 독립된 사람 승인이 아니다. 보호 변경·T3/T4는 별도의 사용자 영수증(standard) 또는 서명(strict)이 필요하다 → [approvals.md](approvals.md).

## 실제 정지 조건

| 결과 | 의미 | 할 일 |
| --- | --- | --- |
| `COMPLETE` | 큐의 모든 리비전이 현재 유효한 DONE 증거와 승인을 갖췄다 | 보고한다. 큐 완료는 배포도 머지도 하지 않는다. 기본 `completion_gate: "queue"`에서 merge_gate는 `NOT_APPLICABLE`(PASS 아님). 머지 준비 확인을 명시적으로 요청받았을 때만 `"merge"` |
| `WAITING` | 안전하게 진행할 작업이 없다 | 대기마다 `owner`를 본다. `agent`면 `instruction`대로 원인을 고친 뒤 retry/next. 한도에 닿은 task는 `auto_renew`를 따른다. `user`와 `dependency` 대기만 보고로 모은다. 변화 없이 next를 반복하지 않는다 |
| `PAUSED_LIMIT` | 큐 예산 소진 | `auto_renew`를 따른다. `allowed`가 false일 때만 `why`와 함께 보고하고 멈춘다. 아래 "예산" 참고 |
| `BUSY` | 다른 세션의 에이전트 액션이나 살아 있는 프로세스가 큐를 점유 | 두 번째 워커를 돌리지 않는다. 아래 "복구" 참고 |
| Git 통합 미완료 | 머지·리베이스 등이 진행 중이거나 실패 | 새 기능 작업을 보류하고 기존 요청 범위에서 변경을 보존하며 충돌을 해결한다. 내용 선택이 불명확하거나 변경 폐기가 필요할 때만 결정을 구한다. 실패를 건너뛰거나 큐를 새로 만들지 않는다 |

사용자의 명시적 중지, 권한 철회, 호스트 실행 불가도 정지 조건이다.

- 에이전트 몫의 대기를 고쳤으면 `loop retry --task <TaskId> --reason "..."` 후 `next`. retry는 카운터를 초기화하지 않는다.
- 사용자 몫의 대기에는 retry가 거부된다. 사용자의 답을 받은 뒤 `loop renew --task <TaskId> --reason "<사용자의 말>"`로 푼다.
- 누락된 승인은 매번 다시 계산된다. 승인이 기록되면 retry 없이 `next`가 이어 간다.
- 사용자가 범위를 바꾸면 `revise` 후 `loop reconcile --task <TaskId> --reason "..."`. 큐의 리비전을 몰래 바꾸지 않는다.
- 다른 작업이 공유 소스를 바꾸면 REVIEW 단계의 증거는 낡을 수 있다. 큐는 닫힌 쪽으로 실패한다. 옛 승인을 재사용하지 말고 재검증한다.
- DONE은 이력이다. 완료 봉인이 그 시점의 승인 규칙과 인용 문서를 기록하므로 이후 변경으로 낡지 않는다.
- merge gate는 그대로 엄격하다. 여러 task를 합친 결과는 현재 트리의 Phase 실행으로 확인한다.

## 멈추지 않고 이어 가기

엔진은 루프 명령마다 `.pipeline-locks/loop-state.json`에 결과를 남긴다. `resume`은 에이전트 몫의 대기나 액션이 남았을 때만 true다. 승인, 질문, 반복된 정체처럼 사람이 풀 대기는 false다.

| 응답 필드 | 뜻 | 할 일 |
| --- | --- | --- |
| `resume: true` | 에이전트가 할 일이 남았다 | 턴을 끝내지 않는다. `instruction`을 따르고 `loop next` |
| `tasks[].owner` | 그 대기를 풀 주체. `agent`, `user`, `dependency` | `agent`만 지금 고친다. `dependency`는 스스로 풀린다 |
| `handoff` | `resume`이 false일 때 사용자에게 보고할 항목 | 한 메시지로 모아 보고하고 끝낸다 |

플러그인 훅 두 개가 이 파일을 읽는다.

- Stop 훅은 에이전트 몫이 남았는데 턴이 끝나려 하면 막고 다음 지시를 돌려준다. 그 상태를 쓴 세션에만 그렇다.
- 같은 상태로 세 번 막아도 변화가 없으면 놓아준다. 서브에이전트나 엔진 실행이 백그라운드에서 도는 동안에는 막지 않는다.
- 개발 서버 같은 다른 백그라운드 셸은 종료 사유가 아니다. 셸 목록이 바뀌면 진척으로 보고 다시 센다.
- 루프 밖의 단일 task와 lean 기능도 같다. 엔진 명령 뒤 `.pipeline-locks/work/`에 남은 단계가 기록되고, 훅이 그 단계를 알려 준다. 엔진 2.19부터다.
- SessionStart 훅은 컴팩션이나 재개 뒤 같은 세션에 루프를 이어 가라고 알린다. 다른 세션에는 상태만 알린다.
- 상태 파일의 지시문은 그 파일을 쓴 세션에만 전한다. 저장소에 심어 둔 상태 파일이 지시를 넣지 못하게 하려는 것이다.
- 훅은 PATH에 있는 Python으로만 돈다. PATH에 Python이 없으면 훅은 아무것도 하지 않는다.
- 사용자가 멈추라고 하면 `loop stop --reason "<사용자의 말>"`을 부른다. 큐와 task는 바뀌지 않고 다음 `loop next`가 재개한다.
- 훅을 끄려면 환경 변수 `WEB_PIPELINE_NO_AUTORESUME=1`을 둔다.
- 도입된 프로젝트에서는 SessionStart 훅이 플러그인의 글쓰기 규칙도 넣는다. 루프가 없어도 넣는다. 끄려면 `WEB_PIPELINE_NO_WRITING_RULES=1`을 둔다.

에이전트 몫의 실패가 진척 없이 세 번 이어지면 그 task는 사용자 몫이 된다. 중단된 액션도 같이 센다. task가 다음 단계로 넘어가거나 사용자가 갱신하면 다시 센다.

## 복구 (`BUSY`, 세션이 죽은 뒤)

리스는 실행 전에 기록된다. 맹목적 재실행은 없다.

- 기계 액션은 `loop next`가 잠금을 쥔 채 끝까지 돈다. 다음 `loop next`가 만난 기계 리스는 프로세스가 죽은 것이다. 엔진이 중단된 검증 예약을 정산하고 `RECOVER` 이벤트를 남긴 뒤 액션을 다시 제안한다.
- 같은 세션이 받은 에이전트 리스는 그대로 다시 내준다. 작업 트리를 확인하고 액션을 마친 뒤 `loop complete`로 닫는다.
- 다른 세션이나 끝난 세션의 에이전트 리스는 `BUSY`다. 그 세션이 더 일하지 않는지 확인한 뒤 아래를 부른다. 다음 `loop next`가 액션을 다시 제안하므로 retry는 필요 없다.

```console
python -m web_pipeline loop recover --token <token> --reason "확인한 내용"
python -m web_pipeline loop next
```

복구는 작업을 되돌리거나 다시 실행하지 않고 예산도 초기화하지 않는다. 호스트가 리스를 잡은 채 종료됐다면 그 구간 전체가 사용 시간으로 계산된다. 평소에 세션을 떠날 때는 액션을 `blocked`로 완료해 둔다.

`holds lock` 오류는 `python -m web_pipeline locks`로 확인한다. 프로세스가 죽은 락은 다음 실행 때 자동으로 회수된다. 살아 있는 프로세스의 락은 지우지 않는다.

## 예산 (`loop renew`)

새 도입은 누적 시간 `time_budget_mode: warn`이므로 시간 초과만으로 멈추거나 renew하지 않는다. 개별 명령 timeout은 유지한다. 기존 설정/큐에서 키가 없으면 `enforce`를 유지한다. 새 큐는 생성 시 프로젝트 기본값을 고정한다.

큐의 활성 시간·스텝과 작업별 실패 시도·시간 예산은 별개다. 한도는 사용자에게 물을 질문이 아니다. 기본 설정 `autonomy.renewals: autonomous`에서는 루프가 스스로 이어 간다. 응답의 `auto_renew`가 방법을 알려 준다.

| `auto_renew.mode` | 뜻 | 할 일 |
| --- | --- | --- |
| `progress` | 마지막 갱신 뒤 검증된 진척이 있다. 큐 스텝은 DONE task만, 시간은 PASS 실행이나 기록된 결과도 진척으로 친다 | `loop next`. 엔진이 소진된 예산을 기본 크기만큼 스스로 늘린다 |
| `diagnosed` | 진척 없이 소진됐거나 같은 실패·실패 시도·외부 재시도 한도에 닿았다 | 아래 진단 절차를 마치고 `command`를 실행한다 |
| `user` 또는 `allowed: false` | 자동 갱신이 막혔다 | `why`와 함께 보고한다. 다른 task는 계속하고 남은 정지는 한 번에 모아 보고한다 |

### 진단 절차

1. `repair`의 실패 실행과 로그를 읽고 자기 가설을 먼저 적는다.
2. `pipeline-diagnostician` 에이전트에 TaskId, 정지 사유, `repair`만 넘겨 독립 가설을 받는다. 자기 가설은 넘기지 않는다.
3. 두 가설이 다르면 반박을 한 번 받는다. 그다음 둘을 가르는 실험 하나를 돌린다.
4. 합의한 원인을 고치고 실패한 check의 명령을 직접 돌려 통과를 확인한다. 정지가 걸린 동안 파이프라인 검증은 거부된다.
5. 결정 JSON을 `Docs/Work/<TaskId>/`에 저장한다. 큐 예산이면 막힌 task의 폴더에 둔다. 필수 필드에 더해 `evidence`와 `consulted`를 쓴다.
6. `auto_renew.command`를 실행한 뒤 `loop next`.

```json
{
  "choice": "로그인 폼 테스트가 이전 테스트의 세션 쿠키에 의존했다. 테스트마다 쿠키를 비우도록 고쳤다",
  "rationale": "단독 실행은 통과하고 전체 실행에서만 401이 난다. 쿠키를 비우자 전체 실행도 통과했다",
  "alternatives": ["진단 에이전트 가설: 서버 세션 만료 시간이 짧다. 만료를 늘려도 실패해 기각"],
  "risks": ["다른 테스트도 같은 공유 상태에 기대고 있을 수 있다"],
  "evidence": ["Reports/Pipeline/20261127T083419Z-3f9a1c2b7d/summary.json", "Reports/Pipeline/20261127T083419Z-3f9a1c2b7d/logs/unit.log"],
  "consulted": "pipeline-diagnostician"
}
```

```console
python -m web_pipeline loop renew --task WEB-101 --auto --decision Docs/Work/WEB-101/diagnosis-001.json
python -m web_pipeline loop renew --queue --auto --decision Docs/Work/WEB-102/diagnosis-001.json
python -m web_pipeline loop next
```

엔진이 거는 한계:

- `--auto`는 양을 받지 않는다. 소진된 예산만 설정의 기본 크기로 늘린다.
- 같은 실패는 진단 후 `autonomy.same_failure_releases`번까지 풀린다. 기본 2번이다. 그 뒤에도 같은 실패가 나면 진단들을 사용자에게 보고한다.
- 진단 갱신은 사용자 갱신 사이에 `autonomy.max_auto_renewals`번까지다. 기본 4번이다. 큐는 task가 DONE이 되면 다시 센다.
- 진단의 `evidence`는 그 task의 기록된 실행 파일을 하나 이상 가리켜야 한다.
- 중단된 검증 예약과 옛 회계 방식은 자동으로 풀지 않는다. 프로세스를 확인한 뒤 사용자 갱신이 필요하다.
- 원인이 프로젝트 밖이면 보고한다. 자격 증명, 외부 서비스, 유료 한도, 제품 결정, 보호 변경이 그 예다.

자동 갱신은 실행 예산만 늘리고 승인을 만들지 않는다. 보호 변경, T3/T4, 예외, Release 게이트는 그대로 사용자 영수증이나 서명이 필요하다. 낡은 증거 게이트도 그대로다.

### 사용자 갱신

`autonomy.renewals: user`인 프로젝트, 자동 갱신이 막힌 정지, 사용자가 직접 재개를 요청한 경우에 쓴다. 사용자 갱신은 자동 갱신 횟수를 다시 센다.

```console
python -m web_pipeline loop renew --queue --reason "사용자가 기존 큐 재개를 요청" --extra-minutes 120
python -m web_pipeline loop renew --task WEB-101 --reason "사용자가 추가 시도를 요청" --extra-attempts 5
python -m web_pipeline loop next
```

- 대상은 정확히 하나(`--queue` 또는 `--task`), 양수의 분·시도, 실질적인 사유. `--trust`는 받지 않는다. 큐의 `--extra-attempts`는 스케줄링 스텝이다.
- 시간만 소진됐는데 시도 횟수를 늘리지 않는다. 응답의 `remaining_limit`을 확인한다.
- 동일 실패나 외부 재시도 한도는 추가 예산 없이 사유만으로 `loop renew --task`를 한 번 해서 푼다. 한도 아래의 횟수는 renew로 바뀌지 않는다.
- 사용자 몫이 된 대기도 같은 명령으로 푼다. 사용자의 실제 답을 사유로 쓴다.

두 방식 모두 열린 리스를 먼저 완료하거나 복구해야 한다. 초기 한도를 고치거나, 큐를 지우거나, 작업을 새로 만들어 사용량을 초기화하지 않는다. 엔진이 2.18 미만이면 `--auto`가 없다. 열린 리스가 없을 때 `/web-pipeline:upgrade`를 먼저 돌린다.

큐 체크포인트는 세션을 넘어 재개할 수 있지만, 이 플러그인은 데몬이 아니다. 훅은 살아 있는 세션 안에서만 일하고, 종료된 Claude Code 세션을 깨우지 못한다. 무인 24/7 운영이라고 말하지 않는다.
