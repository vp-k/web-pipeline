---
description: Drive the durable work queue - keep acting on loop next until the queue is complete or a real stop condition is reached
argument-hint: "[queue plan path | resume]"
---

# 연속 개발 루프

큐는 추적 task를 다룬다. `workflow: lean` 프로젝트의 일반 기능 개발에는 쓰지 않는다.

인자: `$ARGUMENTS`. `web-pipeline` 스킬의 `references/continuous.md`와 `references/commands.md`(루프 절)를 읽는다.

```console
python -m web_pipeline loop status
python -m web_pipeline loop start --plan <plan.json>     # 큐가 없을 때만
python -m web_pipeline loop next
python -m web_pipeline loop complete --token <token> --outcome <outcome> --decision <decision.json>
```

## 규칙

- 커밋 방식을 묻느라 멈추지 않는다. 사용자의 상시 지시나 프로젝트 CLAUDE.md가 task별 커밋을 요구하면 그대로 따른다. 그런 지시가 없으면 커밋하지 않고 제안된 메시지를 최종 보고에 모은다.
- 응답에 `commit_point`가 있으면 DONE task만 작업 트리에 있는 시점이다. task별 커밋이 요구된 경우에만 `git status`를 보고 `message`로 커밋한다. 커밋은 task 증거를 바꾸지 않는다.
- `loop next`가 돌려준 **그 액션 하나**를 수행하고 `loop complete`로 닫은 뒤 다시 `loop next`. 중간 보고, 테스트 1회 통과, 참고용 리뷰는 멈출 이유가 아니다.
- `ACTION_REQUIRED`는 에이전트가 수행할 작업이다. `WAITING`/`FAIL`은 원인을 읽고 요청 범위 안의 수리·환경·기록 문제를 해결한 뒤 같은 큐를 재개한다. 실제 미해결 사용자 결정·외부 권한·`auto_renew.allowed`가 false인 한도·사용자 중지에서만 멈춘다. `COMPLETE`면 결과를 보고한다. 아래 "멈추지 않고 이어 가기"를 따른다.
- REPAIR 액션에는 `repair`가 붙는다. 실패한 실행의 check와 로그, 또는 변경을 요구한 리뷰 결정이 들어 있다. 그 원인부터 고친다.
- 루프의 단위는 기능이다. 구현하고 관련 검사로 확인한 뒤 다음 액션으로 간다. 절차 메모를 쓰는 데 턴을 쓰지 않는다.
- 같은 실패가 되풀이되면 엔진의 반복 한도가 멈춘다. 실패 시도 한도는 실패한 가장 넓은 프로필 이상의 PASS가 나오면 0으로 돌아간다. 테스트를 먼저 써서 한 번 실패하는 것은 한도를 소모하지 않는다. Full 실패 뒤의 Fast PASS는 그 실패를 지우지 않고, 같은 실패 반복 횟수도 끊지 않는다.
- 횟수·시간 한도는 사용자에게 물을 질문이 아니다. 응답의 `auto_renew`가 다음 행동을 정한다. `allowed`가 true면 에이전트가 스스로 이어 간다.
- `auto_renew.mode`가 `progress`면 마지막 갱신 뒤 검증된 진척이 있다는 뜻이다. 그냥 `loop next`를 부르면 엔진이 소진된 예산을 스스로 늘린다.
- `mode`가 `diagnosed`면 원인을 진단한 뒤에만 이어 간다. 아래 "한도에 닿았을 때" 절차를 따른다.
- `allowed`가 false면 `why`와 함께 사용자에게 보고한다. 다른 task는 계속 진행하고, 남은 정지는 한 번에 모아 보고한다.
- `time_budget_mode: warn`의 시간 경고는 정지나 renew 사유가 아니다. 개별 명령 timeout은 유지한다.
- 결정 JSON(`--decision`)은 저장소 작업 트리 밖이 아니라 해당 작업 폴더(`Docs/Work/<TaskId>/`)에 둔다. 작업 트리의 다른 곳에 쓰면 소스 지문이 바뀌어 증거가 무효가 된다.
- 리뷰 액션은 사용 가능한 `pipeline-reviewer`에 맡긴다. 기능이 없으면 별도의 로컬 검토를 수행하고 자체 리뷰임을 명시한다. 실제 결과를 `reviewed` 또는 `changes_required`로 기록한다.
- 실패한 큐를 버리고 새 큐로 갈아타거나 변경을 폐기해 우회하지 않는다. 막히면 `loop recover`/`retry`/`reconcile`의 용도를 `references/troubleshooting.md`에서 확인한다.

## 멈추지 않고 이어 가기

- 응답의 `resume`이 true인 동안은 턴을 끝내지 않는다. 에이전트 몫의 일이 남았다는 뜻이다.
- `WAITING`의 대기마다 `owner`가 붙는다. `agent`면 그 `instruction`대로 원인을 고치고 `loop next`를 부른다. `user`와 `dependency` 대기는 최종 보고로 모은다.
- `resume`이 false면 `handoff` 항목을 한 메시지로 모은다. 사용자가 정할 결정은 `AskUserQuestion` 도구로 묻는다. 물을 결정이 없는 대기만 보고하고 끝낸다. 사용자가 답하면 `loop next`가 이어 간다.
- 플러그인 Stop 훅이 같은 판단을 한다. 에이전트 몫이 남았는데 턴을 끝내려 하면 막고 다음 지시를 돌려준다. 같은 상태로 세 번 막아도 변화가 없으면 놓아준다.
- 서브에이전트나 엔진 실행이 백그라운드에서 돌 때만 훅이 종료를 허용한다. 완료 알림이 에이전트를 깨우기 때문이다. 개발 서버 같은 다른 백그라운드 셸은 종료 사유가 아니다.
- 루프 밖의 단일 task와 lean 기능도 같다. 완료 run 뒤 검증 전이, 리뷰, DONE이나 `feature done`이 남았으면 훅이 막는다. 엔진 2.19부터다.
- 컴팩션이나 `claude --resume` 뒤에는 SessionStart 훅이 루프를 이어 가라고 알린다.
- 기계 액션 도중 죽은 리스는 다음 `loop next`가 정산하고 액션을 다시 제안한다. 같은 세션의 에이전트 리스는 그대로 다시 내준다.
- 에이전트 몫의 실패가 진척 없이 세 번 이어지면 사용자 몫이 된다. 그때는 `loop retry`가 거부된다. 사용자의 답을 받은 뒤 `loop renew --task <id> --reason "<사용자의 말>"`로 푼다.
- 사용자가 멈추라고 하면 `loop stop --reason "<사용자의 말>"`을 부른다. 큐와 task는 그대로이고 다음 `loop next`가 재개한다.

## 한도에 닿았을 때 (진단 후 자동 갱신)

같은 실패 반복, 실패 시도 소진, 외부 재시도 소진, 진척 없는 시간·스텝 소진이 여기에 해당한다. 같은 명령을 그냥 다시 돌리지 않는다.

1. 응답의 `repair`에서 실패한 실행과 로그를 읽고 **자기 가설을 먼저 적는다**.
2. `pipeline-diagnostician` 에이전트에 TaskId, 정지 사유, `repair`만 넘긴다. 자기 가설은 넘기지 않는다. 독립 가설이 돌아온다.
3. 두 가설이 다르면 내 가설을 보내 반박을 한 번 받는다. 그다음 둘을 가르는 실험 하나를 돌린다.
4. 합의한 원인을 고친다. 실패한 check의 명령을 직접 돌려 통과를 확인한다. 정지가 걸린 동안 파이프라인 검증은 거부되기 때문이다.
5. 결정 JSON을 `Docs/Work/<TaskId>/`에 저장한다. `choice`에 원인과 수정, `alternatives`에 진 가설, `evidence`에 실행 파일 경로, `consulted`에 `pipeline-diagnostician`을 쓴다.
6. `auto_renew.command`를 실행한다. 예: `loop renew --task WEB-101 --auto --decision Docs/Work/WEB-101/diagnosis-001.json`. 그다음 `loop next`가 검증을 다시 돈다.

엔진이 거는 한계는 다음과 같다.

- 같은 실패는 진단 후 `autonomy.same_failure_releases`번까지 풀린다. 기본은 2번이다. 그 뒤에도 같은 실패가 나면 진단들을 사용자에게 보고한다.
- 진단 갱신은 사용자 갱신 사이에 `autonomy.max_auto_renewals`번까지다. 기본은 4번이다.
- 진단 증거는 이 task의 실제 실행 파일을 하나 이상 가리켜야 한다.
- 원인이 프로젝트 밖이면 사용자에게 보고한다. 자격 증명, 외부 서비스, 유료 한도, 제품 결정, 보호 변경이 그 예다.

자동 갱신은 실행 예산만 늘린다. 승인을 만들지 않는다. 보호 변경, T3/T4, 예외, Release 게이트는 그대로 사용자 영수증이나 서명이 필요하다. 예전처럼 사용자만 갱신하게 하려면 설정에 `autonomy: {renewals: user}`를 둔다.

엔진이 2.18 미만인 프로젝트는 `--auto`를 모른다. 열린 리스가 없을 때 `/web-pipeline:upgrade`를 먼저 돌린다.
