# Changelog

## 2.23.0 — 검사도 엔진을 띄운 venv에서 돈다

엔진을 venv의 python 경로로 부르면 검사도 그 venv에서 돈다.
2.22.0은 엔진을 venv 경로로 부르라고 했다. 그런데 검사 명령의 `python`은 셸의 PATH에서 찾았다.
그래서 `python -m pytest` 같은 검사가 venv 밖의 Python으로 돌았다. 거기에 pytest가 없으면 검사가 실패했다.
2.22.0 문서에는 결함이 하나 더 있었다. Windows 경로를 역슬래시로 적었는데 Git Bash에서는 그 명령을 찾지 못한다.

| 대상 | 변경 |
|---|---|
| 엔진 검사 실행 | 엔진이 venv에서 돌고 활성화한 venv가 없으면 그 venv의 실행 폴더를 PATH 맨 앞에 넣는다 |
| 엔진 검사 실행 | `VIRTUAL_ENV`도 설정한다. 그 venv를 활성화한 것과 같고, venv가 프로젝트 밖에 있어도 같다 |
| 엔진 검사 실행 | venv를 활성화한 셸에서 엔진을 띄우면 PATH를 그대로 둔다 |
| `PIPELINE.md`, 스킬 본문, quickstart | Windows 경로를 `.venv/Scripts/python`으로 바꿨다. Git Bash는 역슬래시를 지운다 |
| `PIPELINE.md` | 검사도 엔진의 venv에서 도구를 찾는다고 적었다 |
| 설정 예시 | 활성화한 셸에서 엔진을 돌려야 한다는 문장을 새 동작으로 바꿨다 |
| `Docs/Runbooks/UPDATES.md` | 2.19, 2.21, 2.23으로 올릴 때 복사할 문서를 적었다 |
| 2.21.0, 2.22.0 기록 | 업그레이드가 문서를 바꾼다는 틀린 문장을 고쳤다 |

업그레이드:

- 업그레이드는 엔진 폴더만 바꾼다. `PIPELINE.md`와 `Docs/`는 그대로다.
- 새 문서는 `Docs/Runbooks/UPDATES.md`의 2.19, 2.21, 2.23 절대로 복사한다.
- 검사가 venv 밖의 도구를 쓰고 있었다면 이제 venv의 것을 먼저 찾는다.

MINOR로 올린 이유는 검사가 도구를 찾는 곳이 바뀌어서다.
Windows에서 실제 venv를 만들어 확인했다. macOS에서는 돌려 보지 않았다.

## 2.22.0 — 엔진은 venv의 python을 경로로 부른다

엔진 명령을 프로젝트 `.venv`의 인터프리터 경로로 부르도록 문서를 바꿨다.
에이전트의 셸 명령은 매번 새 셸에서 돈다. 그래서 venv를 활성화해도 다음 명령에 이어지지 않는다.
그러면 `python -m web_pipeline`이 venv 밖의 Python으로 돈다. 거기에 의존성이 없으면 `jsonschema` import에서 실패한다.
macOS에는 `python` 명령이 없어서 첫 명령부터 실패한다.
엔진 코드는 그대로다. 업그레이드는 버전 번호만 바꾸고 `PIPELINE.md`는 건드리지 않는다.

| 대상 | 변경 |
|---|---|
| `PIPELINE.md` | `python`은 `.venv/bin/python`, Windows는 `.venv\Scripts\python`이라고 적었다 |
| `PIPELINE.md` | `.venv`가 없으면 의존성을 깐 Python 3.11+를 하나 정해 계속 쓴다고 적었다 |
| 스킬 본문 | 같은 규칙을 실행 방법 표 아래에 적었다 |
| quickstart | venv 활성화에 기대던 문장을 경로 호출로 바꿨다. macOS는 `python3`로 venv를 만든다고 적었다 |

MINOR로 올린 이유는 에이전트가 엔진을 부르는 명령이 바뀌어서다.
이 문서로 macOS에서 실제 프로젝트를 돌려 보지 않았다.

## 2.21.0 — DB 테스트는 원격 테스트 DB에서

DB 테스트를 원격 테스트 DB의 실제 엔진에서 돌리도록 문서를 바꿨다.
로컬 Docker나 testcontainers로 DB를 띄우지 않는다. 개발 PC 메모리를 많이 먹어서다.
엔진 코드는 그대로다. 업그레이드는 버전 번호만 바꾸고 `Docs/Runbooks/DATABASE.md`는 건드리지 않는다.

| 대상 | 변경 |
|---|---|
| `Docs/Runbooks/DATABASE.md` | 2단계를 원격 테스트 DB로 바꿨다. 접속 정보는 gitignore된 `.env.test.local`에 둔다 |
| `Docs/Runbooks/DATABASE.md` | 실행마다 접두사와 난수로 이름 지은 새 데이터베이스를 만들고 그것만 지운다 |
| `Docs/Runbooks/DATABASE.md` | 원격 테스트 DB가 없으면 막힘으로 보고하고 묻는다. 로컬 컨테이너로 대신하지 않는다 |
| 설정 예시 (c), (e) | `integration`과 `migrate-dry-run` 설명을 원격 테스트 DB 기준으로 바꿨다 |

MINOR로 올린 이유는 도입된 프로젝트에서 DB 테스트를 돌리는 곳이 바뀌어서다.
이 문서로 실제 프로젝트를 돌려 보지 않았다.

## 2.20.0 — 글쓰기 규칙과 Codex판 구분

도입된 프로젝트의 세션에 글쓰기 규칙을 넣는다. 업그레이드 도구는 이제 Codex판 엔진을 알아본다. 프로젝트로 복사되는 엔진 코드는 그대로다. 프로젝트를 업그레이드하면 버전 번호만 바뀐다.

플러그인 훅:

- SessionStart 훅이 `rules/writing-rules.md`를 컨텍스트에 넣는다. 루프나 작업 기록이 없어도 넣는다.
- 대상은 `pipeline.config.yaml`과 `web_pipeline/__init__.py`가 모두 있는 프로젝트다. Stop에서는 넣지 않는다.
- 규칙은 플러그인 폴더에서만 읽는다. 프로젝트에 같은 이름의 파일이 있어도 쓰지 않는다.
- 런처는 이 경우에만 SessionStart에서 Python을 띄운다. 루프가 없는 프로젝트의 Stop은 전처럼 Python 없이 끝난다.
- 규칙만 끄려면 `WEB_PIPELINE_NO_WRITING_RULES=1`을 설정한다.

글쓰기 규칙:

- humanizer와 im-not-ai의 패턴 가운데 한국어 업무 글에 맞는 것만 골랐다. auto-complete-loop 보고 규칙과 같은 항목이다.
- 연결어미 뒤 쉼표와 장식용 굵게를 쓰지 않는다. 셋 이상 묶은 가운뎃점, 막연한 동사, 끝인사, 자문자답도 쓰지 않는다.
- 고쳐 쓸 때 숫자, 이름, 명령, 서법을 바꾸지 않는다. 돌리지 않은 검사를 통과로 쓰지 않는다.

업그레이드:

- `scripts/pipeline.py upgrade`가 대상 엔진이 Codex판인지 먼저 본다. 엔진 파일에 Codex 세션 변수나 기본값 `'codex'`가 있으면 Codex판이다.
- 미리보기는 결과에 `edition` 필드를 더한다. `--apply`는 `--allow-edition-change` 없이는 아무것도 쓰지 않고 거부한다.
- 갈라지기 전의 판도 Codex판으로 잡힌다. 이런 프로젝트도 사용자 동의를 받은 뒤 같은 플래그로 옮긴다.

## 2.19.1 — Windows 콘솔 호스트 오탐

Windows에서 정상 종료한 검사가 실패로 기록되던 문제를 고쳤다. 실패 사유는 "command left running descendant processes"였다. 명령이 끝난 직후에 Job Object 안에 시스템 콘솔 호스트가 잠깐 남아 있었고, 엔진이 이것을 남은 자식 프로세스로 셌다. CPU 경합이 있을 때 더 자주 일어난다. 도입 프로젝트 세 곳이 이 검사를 각자 고쳐 쓰고 있었다.

엔진:

- 남은 멤버가 모두 `System32\conhost.exe`이면 최대 1초 기다린다. 그 안에 끝나면 통과한다.
- 다른 이미지가 하나라도 살아 있으면 지금처럼 바로 실패한다. 콘솔 호스트도 1초가 지나면 실패한다.
- 종료 중인 멤버는 이미지 조회에 "접근 거부"로 답할 수 있다. 이런 멤버는 최대 1초 동안 끝나기를 기다린다. 끝나지 않으면 알 수 없는 자식으로 보고 실패한다.

업그레이드:

- 이 검사를 직접 고친 프로젝트는 업그레이드가 그 파일을 "로컬 수정"으로 막는다. 고친 파일을 기록된 기준본으로 되돌린 뒤 업그레이드한다.

## 2.19.0 — 리뷰를 알리고 멈추지 않는다

구현을 마친 뒤 리뷰를 하지 않고 "리뷰가 남았다"고만 알리고 끝나는 흐름을 막았다. 루프 밖의 단일 task와 lean 기능도 이제 Stop 훅이 이어 간다. 개발 서버가 백그라운드에서 돌면 훅이 꺼지던 결함도 고쳤다.

엔진, 단일 task와 lean 작업 추적:

- 에이전트가 직접 친 엔진 명령 뒤에 `.pipeline-locks/work/`에 작업 기록을 남긴다. 루프는 지금처럼 루프 마커로만 말한다.
- 기록은 에이전트 몫의 단계가 남았을 때만 켜진다. 완료 run 뒤의 검증 전이, 새 컨텍스트 리뷰, 마지막 DONE이나 `feature done`이다. 사람이 정할 단계는 켜지 않는다.
- 세션 id가 없거나 `WEB_PIPELINE_NO_AUTORESUME=1`이면 기록하지 않는다. BLOCKED와 `loop stop`은 기록을 지운다.

lean, 게이트 강화:

- `feature review --decision <파일>`을 추가했다. `commit_gate`가 `ready`일 때 그 check의 리뷰를 보고서 폴더에 기록한다. 기록은 check 요약의 해시에 묶인다.
- `feature done`은 이제 그 기록을 요구한다. 2.18까지는 리뷰 없이도 끝낼 수 있었다. 새 check에는 새 리뷰가 필요하다.
- `commit_gate`에 `reviewed`를 추가했다. `ready`의 뜻은 바뀌지 않는다. 완료한 기능에는 `review`로 기록 경로가 남는다.
- 결정 파일은 `Docs/Work/` 아래에 둔다. 트리 해시가 읽지 않는 곳이라 check가 그대로 유효하다.

플러그인 훅:

- Stop 훅이 이 세션의 작업 기록을 읽는다. 남은 단계를 고정 문구로 알려 주고 턴을 이어 가게 한다. 기록의 자유 텍스트는 쓰지 않고, task 상태와 맞지 않는 기록은 무시한다.
- 백그라운드 작업 예외를 좁혔다. 서브에이전트와 엔진 실행만 종료를 허용한다. 개발 서버 같은 셸은 허용하지 않고, 셸 목록이 바뀌면 진척으로 센다.
- 켜진 루프가 먼저 판단한다. 루프가 사용자 대기를 넘긴 뒤의 오래된 작업 기록은 막지 않는다. 같은 상태는 지금처럼 세 번까지만 막는다.
- 런처가 루프 마커가 없어도 작업 기록이 있으면 훅을 띄운다.

문서:

- task, check, loop 명령과 스킬이 같은 턴의 리뷰를 요구한다. 사용자 결정은 `AskUserQuestion` 도구로 묻게 했다. "승인이 남았다"는 알림으로 끝내지 않는다.

업그레이드:

- 각 프로젝트의 엔진이 2.19여야 작업 기록이 생긴다. `/web-pipeline:upgrade`로 올린다.
- 완료 run 없이 IN_PROGRESS에서 멈추는 경우는 기록이 켜지지 않는다. 이 경우는 문서 규칙으로만 막는다.

## 2.18.0 — 한도에서 묻지 않고 진단하며, 멈추지 않고 이어 간다

큐가 횟수·시간 한도에 닿을 때마다 사용자에게 추가 예산을 묻던 흐름을 바꿨다. 한도는 그대로 남고, 푸는 주체만 바뀐다. 진척이 있으면 엔진이 스스로 늘리고, 진척이 없으면 독립 진단을 거친 뒤에만 에이전트가 푼다. 승인 게이트는 바뀌지 않는다.

에이전트가 풀 수 있는 대기에서 턴이 끝나지 않게 했다. 대기마다 푸는 주체를 붙이고, 플러그인 훅이 그 판단으로 세션을 이어 간다. 사람이 답할 대기만 한 번에 모아 보고한다.

엔진:

- `loop next`와 `loop status`가 한도 정지에 `auto_renew`를 붙인다. `allowed`, `mode`, `why`, `command`가 들어 있다. `mode`는 `progress`, `diagnosed`, `user` 중 하나다.
- 큐 스텝 한도는 마지막 갱신 뒤 DONE이 된 task가 있으면 `loop next`가 원래 한도만큼 스스로 늘린다. 시간 한도는 PASS run이나 기록된 준비·구현·리뷰 결과로도 늘린다.
- task의 시간 한도도 그 task에 같은 진척이 있으면 `loop next`가 스스로 늘린다. 두 갱신 모두 `mode: progress`로 기록된다.
- `loop renew --task|--queue --auto --decision <json>`을 추가했다. 결정 파일은 원인과 수정, 진 가설, 근거 run 경로, 상담한 진단자를 담아야 한다. 근거 중 하나는 이 task의 실제 run 요약이어야 한다. 기록에는 결정 파일의 해시가 남는다.
- 같은 실패는 진단 후 `autonomy.same_failure_releases`번까지 풀린다. 기본값은 2다. 사용자 갱신 사이의 진단 갱신은 `autonomy.max_auto_renewals`번까지다. 기본값은 4다. 중단된 검증 예약과 옛 회계 이관은 계속 사용자 갱신만 받는다.
- 설정에 `autonomy: {renewals: autonomous|user, max_auto_renewals: 1..10, same_failure_releases: 1..10}`를 추가했다. 기본은 `autonomous`다. `user`면 2.17처럼 사용자 요청으로만 푼다.
- 한도 메시지가 진단 절차와 `--auto` 명령을 안내한다. WAITING의 task 정지에도 `repair`와 진단 지시가 붙는다.
- task 갱신은 사용자든 자동이든 큐가 있으면 큐 이력에 RENEW로 남고, 그 task의 캐시된 한도 대기를 지운다. 자동 갱신 횟수는 사용자 갱신에서 다시 센다.

엔진, 멈추지 않는 루프:

- WAITING의 대기마다 `owner`가 붙는다. `agent`, `user`, `dependency` 중 하나이고, `instruction`이 할 일을 알려 준다.
- 루프 응답에 `resume`이 붙는다. 에이전트 몫이 남았을 때만 true다. false면 사용자에게 보고할 항목을 `handoff`로 모은다.
- 루프 명령마다 결과를 `.pipeline-locks/loop-state.json`에 남긴다. 세션 id가 있으면 함께 남는다.
- `loop next`가 만난 기계 액션 리스는 프로세스가 죽은 것이다. 엔진이 중단된 검증 예약을 정산하고 RECOVER를 남긴 뒤 액션을 다시 제안한다.
- 같은 세션이 받은 에이전트 리스는 BUSY 대신 같은 액션으로 다시 내준다. 다른 세션의 리스만 BUSY다.
- `loop recover` 뒤에는 retry가 필요 없다. 다음 `loop next`가 그 액션을 다시 제안한다.
- 승인 대기는 캐시하지 않고 매번 다시 계산한다. 승인이 기록되면 retry 없이 이어진다.
- 기계 액션의 실패와 중단이 진척 없이 3번 이어지면 그 task는 사용자 몫이 된다. task가 다음 단계로 가거나 사용자가 갱신하면 다시 센다.
- 사용자 몫 대기에는 `loop retry`가 거부된다. 사용자의 답을 받은 뒤 사유를 붙인 `loop renew --task`로 푼다.
- 기계 액션이 만난 같은 실패나 외부 재시도 한도는 예산 정지로 남는다. 정체로 세지 않으므로 진단 갱신 경로를 그대로 쓴다.
- `loop stop --reason`을 추가했다. 사용자가 요청한 자동 재개 일시 정지다. 큐와 task는 바뀌지 않고 다음 `loop next`가 재개한다.

플러그인:

- 에이전트 `pipeline-diagnostician`을 추가했다. 새 컨텍스트에서 실패 run을 읽고 독립 가설, 반증 조건, 가르는 실험을 돌려준다. 읽기 전용이고 승인자가 아니다.
- `/web-pipeline:loop`와 스킬이 한도를 질문으로 다루지 않는다. 자기 가설을 먼저 적고 진단자와 맞춘 뒤 원인을 고친다. 실패한 check 명령을 직접 돌려 확인하고 갱신한다. 정지가 걸린 동안은 파이프라인 검증이 거부되기 때문이다.
- 커밋 방식을 묻느라 멈추지 않는다. 상시 지시나 프로젝트 CLAUDE.md가 요구할 때만 task별로 커밋하고, 아니면 제안된 메시지를 최종 보고에 모은다.
- Stop 훅을 추가했다. 그 상태를 쓴 세션에 에이전트 몫이 남았으면 턴 종료를 막고 다음 지시를 돌려준다. 같은 상태로 3번 막아도 변화가 없으면 놓아준다.
- 백그라운드 작업이 도는 동안과 `WEB_PIPELINE_NO_AUTORESUME`이 설정된 동안에는 막지 않는다. 훅이 실패하면 막지 않는다.
- SessionStart 훅을 추가했다. 컴팩션이나 재개 뒤 같은 세션에 루프를 이어 가라고 알린다.
- 훅은 데몬이 아니다. 살아 있는 세션 안에서만 일하고, 종료된 세션을 깨우지 못한다.
- 상태 파일의 지시문은 그 파일을 쓴 세션에만 전한다. 다른 세션에는 개수와 상태 토큰만 보인다.
- 훅은 PATH의 Python으로만 돈다. 프로젝트 안의 파일이 실행할 프로그램을 고르지 못한다.

바뀌지 않는 것:

- 보호 변경, T3/T4, 예외, Release는 사용자 영수증이나 서명이 계속 필요하다. 자동 갱신은 실행 예산일 뿐 승인이 아니다.
- 사용량, 첫 시각, 이전 갱신은 리셋되지 않는다. 한도 아래의 실패 횟수도 그대로다.
- 업그레이드는 `Docs/`를 바꾸지 않는다. 복사할 문서는 플러그인 kit의 `UPDATES.md` 2.18 절에 있다.

## 2.17.0 — 스크립트로 잡는 반복과 허위 완료

lean 규칙을 한 곳으로 모으고, 스크립트로 판단할 수 있는 것은 엔진이 판단한다. 막는 것은 확정된 문제뿐이다. 나머지는 `next` 안내와 리뷰 항목으로 남긴다.

lean check:

- 같은 프로필을 같은 트리, 같은 설정 파일 전체, 같은 비교 기준으로 다시 돌리면 `repeat`가 이전 run을 알린다. 실패한 run을 되풀이했으면 `next`가 코드를 먼저 바꾸라고 안내한다.
- `same_failure`가 같은 실패가 이어진 횟수를 센다. Full 실패 뒤의 Fast PASS는 이 횟수를 끊지 않는다. `iteration_limits.same_failure`에 닿으면 `next`가 원인 분석이나 사용자 확인을 요구한다. 기본값은 3이다.
- `test_changes`가 기준 이후의 테스트 변경을 나열한다. 지운 테스트 파일, 추가된 skip과 only 표시, 줄어든 테스트 수다. 리뷰가 하나씩 확인한다.
- `test_report`를 선언한 check는 보고서가 없거나 기준에 못 미치면 FAIL이다. 이전에는 lean에서 종료 코드만 봤다.
- `weakened_checks`가 `test_report` 삭제와 완화도 잡는다. 대상은 `min_tests`, `max_skipped`, `required_groups`다.
- `notices`가 check 명령의 `argv`와 `cwd` 변경을 알린다. check가 부르는 `package.json` 스크립트와 그 pre, post 스크립트 변경도 알린다.
- `feature next`가 시작 커밋을 `base_commit`으로 남긴다. check의 기본 비교 기준이 된다. 기능 중간 커밋이 앞선 변경을 가리지 못한다.
- check는 기준과 HEAD의 merge-base에서 비교하고 그 커밋을 `base_commit`으로 남긴다. 기준 브랜치가 앞서 나가도 그 커밋들을 이번 변경으로 세지 않는다.
- `feature done`은 마지막 check 뒤에 코드나 설정 파일의 어느 부분이든 바뀌었으면 거부한다. 기능 시작 커밋보다 늦은 `--base-ref`로 돌린 check도 거부한다.
- 기준 시점의 설정 파일을 비교할 수 없는 형태면 멈추지 않고 `warnings`에 남긴다.
- `status`가 `last_check`로 마지막 check와 현재 트리 일치 여부를 보여 준다. 대화가 요약된 뒤에도 다시 돌릴지 판단할 수 있다.
- `status`가 `commit_gate`로 `feature done`의 판정을 미리 보여 준다. 쓸 check, 비교 기준, 안 되는 이유가 나온다. backlog가 없는 프로젝트도 같은 규칙을 쓴다.
- Fast check가 통과하면 `next`가 커밋 전 check를 안내한다. Fast PASS로는 기능을 끝낼 수 없다.

tracked:

- 실패 시도 한도는 실패한 가장 넓은 프로필 이상의 PASS가 나오면 0으로 돌아간다. 테스트를 먼저 써서 실패시킨 뒤 통과시키는 작업이 한도를 쓰지 않는다.
- Full 실패 뒤의 Fast PASS는 그 실패를 지우지 않고 자기 예약분만 돌려받는다. 같은 실패 반복 횟수도 끊지 않는다.
- 요약 없이 중단된 run은 예약한 프로필의 실패로 남는다. 그보다 좁은 PASS가 그 실패를 지우지 못한다.
- `run` 결과와 run 요약에 `repeat`가 남는다. 같은 프로필의 직전 run과 check, task 리비전, 승인된 예외, 트리, 검증 설정이 모두 같을 때다. 사이에 다른 프로필 run이 있어도 찾는다.
- scopes를 쓰면 run 요약에 `outside_scope`가 붙는다. task가 선언하지 않았고 선언한 component에 의존하지도 않는 component만 소유한 변경 경로다.
- 같은 실패나 외부 재시도 한도에 닿은 task는 사용자가 요청한 `loop renew --task`로 다시 진행한다. 추가 예산 없이 사유만으로 되고, 푼 횟수가 기록에 남는다. 한도 아래의 횟수는 그대로다.
- 외부 재시도는 외부 원인으로 연달아 막힌 run만 센다. 외부 차단 없이 명령이 실행된 run이 나오면 0으로 돌아간다.

문서와 리뷰:

- lean 규칙을 `LEAN.md` 한 곳으로 모았다. `PIPELINE.md`, 스킬, `/web-pipeline:check`는 그 파일을 가리킨다. 검사 출력 표가 각 필드의 뜻과 할 일을 정한다.
- `pipeline-reviewer`가 엔진이 찾은 사실을 요약에서 읽고 판단한다. lean은 `commit_gate`가 `ready`일 때만 승인한다. `feature done`과 같은 판정이라 둘이 엇갈리지 않는다. 사용자 결정은 호출자가 넘긴 답으로 판단하고, check를 직접 돌리지 않는다.
- 업그레이드는 `Docs/`를 바꾸지 않는다. 복사할 문서와 순서는 플러그인 kit의 `UPDATES.md` 2.17 절에 있다.
- 2.17 전에 기록된 lean check는 `current`가 아니다. 기능을 끝내기 전에 check를 한 번 다시 돌린다.

저장소 도구:

- `tools/test.py`의 기본 워커 수를 CPU 절반, 최대 4로 낮췄다.

## 2.16.0 — 프로젝트 전체를 끝까지

설치본으로 앱 하나를 처음부터 Release까지 진행해 본 결과를 반영했다.

버그 수정:

- `new`가 `--base-ref` 없이 현재 커밋을 기준으로 잡는다. DRAFT task는 `prepare --base-ref`로 기준을 정하거나 고친다. 이전에는 기준 없는 task를 버리고 새 ID로 다시 만들어야 했다.
- 도입이 `.gitattributes`에 엔진, 스키마, 문서, 설정의 LF 고정 줄을 넣는다. upgrade, restore, doctor는 CRLF로 받은 사본을 내용으로 비교한다. 실제 편집은 계속 막는다.
- `prepare`가 task에 필요한 개발 check가 꺼져 있으면 실패한다. T4에 필요한 Release check가 꺼져 있으면 경고한다. 이전에는 완료 직전 run에서야 `NOT_RUN`으로 드러났다.
- 큐의 REPAIR 액션이 `repair`로 원인을 준다. 실패한 run의 check별 사유, 종료 코드, 로그, 또는 수정을 요구한 리뷰 결정이다.
- `prepare`가 revise 사유를 `blockers`에서 지운다. 사유는 `REVISION_HISTORY`에 남는다.

설계 변경:

- lean 기능 목록을 추가했다. `feature add`, `list`, `next`, `done`이 `Docs/Work/FEATURES.json`에 순서와 진척을 남긴다. `feature done`은 기능 시작 뒤의 Task 또는 Full check PASS가 필요하다.
- lean `check`의 기본 프로필이 scopes가 있으면 `Task`다. 바뀐 component와 그 소비자의 check만 돈다. broad 경로, 소유자 없는 경로, T4는 Full과 같은 범위로 넓힌다. 결과에 `scope`가 붙는다.
- lean 프로젝트는 scopes의 `Phase` check와 `phase_checks`를 비워 둘 수 있다. tracked는 계속 필요하다.
- fingerprint v2: task 문서와 범위, 승인 규칙, CLARIFICATIONS가 인용한 문서, 경계 계약만 묶는다. 일반 설정 변경은 task를 stale로 만들지 않는다. 대신 완료 run을 다시 돌려야 한다.
- DONE은 이력이다. DONE 전이 때 completion seal을 남기고, 이후 프로젝트 변경은 DONE task를 다시 열지 않는다. merge gate는 그대로 엄격하다.
- `revise`가 CLARIFICATIONS와 ADR을 새 revision으로 옮기고 `carried`로 기록한다. 답한 질문과 결정을 다시 받지 않는다.
- 큐가 커밋 시점을 알린다. DONE task만 트리에 있고 다음 task가 구현을 시작하기 전이면 `loop next`가 `commit_point`를 준다.
- archive가 `EVIDENCE.zip`을 남긴다. run 요약, 해시를 확인한 산출물, 그 시점 설정이 들어간다.
- 2.16 전에 준비한 task는 revise 전까지 v1 fingerprint를 유지하고 seal이 없다. 업그레이드는 `.gitattributes`를 고치지 않는다. `UPDATES.md`를 따른다.

## 2.15.1 — 지침 정리

- `PIPELINE.md`의 증거 절이 엔진이 만들지도 읽지도 않는 `VERIFICATION.md`를 가리켰다. 수용 기준은 `ACCEPTANCE.json`의 check ID로 증명한다고 고쳤다. 쓰이지 않던 `Templates/VERIFICATION_TEMPLATE.md`는 지웠다. 이미 도입된 프로젝트의 사본은 업그레이드가 건드리지 않는다.
- 스킬 트리거에 lean 기능 작업과 커밋 전 check를 넣었다. 이전에는 tracked 작업만 지목해 새 도입 기본값인 lean 작업에서 스킬이 불리지 않았다.
- 스킬의 lean 규칙 8번을 `LEAN.md`와 맞췄다. 파괴적 마이그레이션, 의미상 T4, 감사 증거 요청도 추적 task를 쓴다.

## 2.15.0 — 기능 우선 검사

- lean 프로젝트는 실제 check가 하나라도 켜져 있으면 시작한다. 켜지지 않은 필수 check는 `status`와 `check`의 `missing_checks`, 결과표의 `Not enabled` 줄로 남는다. tracked는 기존 준비 조건을 유지한다.
- `status`가 설정 오류를 미리 보여 준다. `ready_error`에 명령이 실패할 이유가 나오고, tracked 프로젝트에는 lean 전환 방법을 안내한다.
- `check --profile Fast`가 도메인의 Fast 요구 check와 정책 check만 돌린다. 정책 check는 모든 lean 프로필에서 돈다.
- `check`가 `--base-ref`의 설정과 비교해 꺼지거나 빠진 check, 줄어든 요구, 빠진 보호 rule을 `weakened_checks`로 보고한다. 사용자 결정이 필요하다.
- path rule에 `match`(`word`/`name`/`path`/`glob`), 패턴 목록, `except`, `notice`를 추가했다. `match`가 없는 rule은 예전처럼 대소문자 구분 glob이다.
- 기본 rule을 단어 단위로 바꿨다. `useOAuth.ts`, `SignIn.tsx`는 인증으로 잡고 `AuthorCard.tsx`, `BlockList.tsx`는 잡지 않는다. `.sql`, `.prisma`, `.env` 류, 키 파일, Dockerfile, compose, 배포 설정도 해당 보호 변경으로 잡는다.
- 의존성 manifest와 lock 파일은 T3 결정 대신 T0 notice다. seed, `.env` 류, `pipeline.config.yaml` 변경도 notice로 리뷰가 확인한다. 엔진 파일은 계속 T3 `core_architecture`다.
- `.tsx`, `.jsx`, `.vue`, `.svelte`, `.astro`, 스타일 파일은 frontend, `app/api`·`pages/api`·`server` 경로와 `.go`·`.php`·`.rb`·`.java`·`.kt`는 backend 도메인을 받는다.
- `pipeline-reviewer`가 notice와 `weakened_checks`를 확인한다.

## 2.14.0 — lean 모드

- 설정에 `workflow`(`lean`/`tracked`)를 추가했다. 새 도입은 `lean`이다. 값이 없는 기존 프로젝트는 `tracked`로 동작이 바뀌지 않는다.
- `check` 명령을 추가했다. task 없이 작업 트리에서 활성 check를 돌리고 커밋 메시지용 결과표를 낸다. 실패하면 exit 1이다.
- `check`는 변경 경로를 분류해 사용자 결정이 필요한 보호 변경(`decisions`)과 T4 여부(`tracked_required`)를 알려 준다.
- lean 모드는 기능 단위로 구현하고, 커밋 전 check와 리뷰 1회를 거친다. `Docs/Work` 기록은 T4 작업에만 쓴다.
- `/web-pipeline:check` 명령, `LEAN.md` 런북, `status`의 `workflow` 표시와 안내, `adopt --workflow`를 추가했다.

## 2.13.0 — 기능 단위 검증

- T3·보호 변경이 더 이상 모든 검사를 프로젝트 전체로 확장하지 않는다. 바뀐 component 검사에 그 task 도메인과 보호 규칙의 필수 check를 더한다. Baseline은 도메인의 Baseline 요구, Task/Phase는 Full 요구를 쓴다.
- Fast는 위험 등급 때문에 확장하지 않는다. T4의 Baseline/Task/Phase는 계속 프로젝트 전체다. Full·Release와 broad path·모호한 경로의 확장은 그대로다.
- 지침에 작업 리듬을 추가했다. 기능 구현, 관련 검사, 다음 기능 순서다. 같은 원인으로 막힌 검증 반복과 엔진이 요구하지 않는 절차 메모를 금지한다.

## 2.12.1 — 진단 회귀 수정

- `loop status`/`loop next`가 설정 파일이 구조적으로 깨진 상태(JSON 문법 오류, 활성 명령의 `cwd` 부재 등)에서 예외로 끝나 활성 리스를 가리던 2.12.0 회귀를 고쳤다. 작업별 누적 시간 경고를 계산할 수 없으면 `Task time warnings unavailable: …` 경고만 남기고 BUSY/리스를 그대로 보여 준다. 실행(`loop complete` 등)은 여전히 정상 설정 검증에서 막힌다.

## 2.12.0 — 반복 중단 완화와 제품 중심 도입

- 일반 개발 준비에서 Release 전용 check 활성화를 요구하지 않는다. Release 실행 시 필수 검사·승인·NOT_RUN 판정은 유지한다.
- 새 도입은 누적 시간 `warn`, 기존 미지정 설정/큐는 `enforce` 유지. 명령별 timeout과 실패·반복·외부 재시도·스텝 한도는 유지한다. 순수 시간 중단은 실패 시도 예약만 환불하고 BLOCKED와 사용량을 보존한다.
- 승인 진단에 `CHECK_EXISTING_CONSENT`, 기획 진단에 `REPAIR_RECORD`/`CHECK_EXISTING_REQUIREMENTS`를 제공해 기록 문제를 새 사용자 질문으로 처리하지 않는다.
- 복구 가능한 실패·리스·Git 문제는 기존 요청 안에서 해결한다. 선택적 보관·리뷰 도구 부재·세션 전환이 반복 허락 질문을 만들지 않도록 지침을 통일했다. 보호 결정·예외·Release·운영 승인은 유지한다.
- 도입은 실제 도메인·기존 문서/명령을 재사용하고 요청된 첫 기능으로 검증한다. 도입 전용 요청의 시범 기능과 작은 연결 기능의 강제 task/Phase 분할을 없앴다.
- 기존 프로젝트의 엔진·설정·거버넌스는 자동으로 덮어쓰지 않는다. 상세 점검과 이행 기준은 `docs/FRICTION_AUDIT.md`.

## 2.11.0 — Claude Code plugin

첫 Claude Code 판. 엔진은 `codex-web-pipeline` 2.10.1에서 이어진다.

### 플러그인
- `.claude-plugin/plugin.json`, 명령 `adopt`/`status`/`task`/`loop`/`upgrade`, 스킬 `web-pipeline`(레퍼런스 9종), 에이전트 `pipeline-reviewer`.
- 부트스트랩 `scripts/pipeline.py`: `doctor | adopt | inspect | upgrade | restore`. 번들 해시(`kit-manifest.json`) 검증, 링크·플러그인 내부 대상 거부. 이전의 `project` 모드는 제거 — 프로젝트 안에서는 `python -m web_pipeline`만 쓴다.
- `tools/release.py`로 버전·매니페스트 단일화. `tools/test.py` 병렬 러너(30분 → 약 6분).

### 엔진 (실사용에서 확인된 마찰 수정)
- **Windows `.cmd` 심**: check 명령의 첫 인자를 PATH/PATHEXT로 해석해 `npm`, `pnpm`, `npx`가 셸 없이 실행된다(이전에는 `WinError 2`).
- **죽은 프로세스의 락**: 기록된 PID가 확실히 사라진 `.pipeline-locks/*.lock`은 다음 실행이 회수한다. 새 명령 `locks [--clear-stale]`. 오류 문구에 PID·시작 시각 포함.
- **UTF-8 BOM**: 엔진의 모든 JSON/텍스트 읽기가 BOM을 허용한다(PowerShell이 쓴 파일).
- **새 명령 `status [--task]`**: 도입 여부·준비 상태·작업·락·큐·다음 할 일. 미도입 디렉터리에서도 예외 없이 힌트를 준다.
- **도입(`init`)**: 엔진 파일만 충돌로 취급. `Docs/`·`Templates/`는 없는 파일만 복사, `CLAUDE.md`에 `@PIPELINE.md` 임포트 추가, `.gitignore`는 없는 줄만 추가, `requirements-pipeline.txt`로 분리. README·tests·examples는 복사하지 않는다. `--domains`, `--ci` 옵션.
- **업그레이드**: 프로젝트가 `Scripts/` 아래에 추가한 파일은 `project_owned`로 보존(충돌 시 `collide` 오류). 죽은 락은 유지보수를 막지 않는다.
- **`project.respect_gitignore`**(기본 `true`): git이 무시하는 추적되지 않은 파일(`.turbo/`, `*.tsbuildinfo` 등)을 소스 핑거프린트에서 제외.
- **경로 규칙**: `*lock*`(BlockList.tsx까지 T3로 올리던 규칙)을 실제 잠금 파일 패턴 7개로 교체.
- **`validate` 가 task 없이도 설정을 검사**: `no tasks found` 는 progress 게이트에서 경고(`--gate merge` 에서만 오류). 도입 직후 설정 검증이 가능해졌다.
- **`base_ref` 검증**: `-`로 시작하는 값(`--output=…` 등)은 `new`·`validate --base-ref`·diff 검사에서 git 에 닿기 전에 거부된다. git diff 호출에 120초 타임아웃.
- **CI 워크플로(`--ci`)**: 도입된 프로젝트에서는 `requirements-pipeline.txt`를 설치한다(있으면). 이전에는 프로젝트 자신의 `requirements.txt`를 설치하거나 실패했다.
- **`loop status` 는 항상 exit 0**: 읽기 전용 조회가 `BUSY`/`PAUSED_LIMIT`에서 1을 반환하지 않는다. `loop next` 등 액션의 exit 의미는 그대로.
- `status` 힌트 순서 수정(`ready=true` → `validate`; `validate`는 NOT_READY 프로젝트를 거부한다). `.gitignore` 시드에 `build/ .next/ coverage/ test-results/ playwright-report/` 추가(`generated_paths` 기본값과 일치).
- 리뷰 반영: `upgrade`·`restore`가 죽은 프로세스의 락을 실제로 회수한다(이전에는 회수한 락 이름을 그대로 차단 사유로 보고했고, `restore`는 아예 회수하지 않았다). `restore`는 미완료 업그레이드 검사를 하지 않는다(그것을 해결하는 명령이므로). `base_ref` 오류 문구를 `must be a git revision, not an option`으로 통일. `plugin.json`의 `skills`를 `./skills` 디렉터리로.
- 리뷰 반영: 설정에 `respect_gitignore` 키가 없는 이전 프로젝트도 기본값 `true`로 동작(이전엔 조용히 꺼짐). `ci.py`의 base_ref 검사를 `policy.option_shaped`로 통일. `scripts/pipeline.py`·`tools/release.py`도 BOM 허용. POSIX PATH 해석 테스트 추가.
- 사용하지 않던 코드 제거(`runner.FORBIDDEN_SHELL_FLAGS`/`SHELLS`, `scopes._closure`, 미사용 import). `ruff check --select F` · `mypy` 클린.
- 실행 라벨 기본값 `codex` → `claude`. `AGENTS.md`+`PLANS.md` → `PIPELINE.md` 하나로.
- 저장소 전체 LF 통일(`.gitattributes`), 문서에서 버전 서사·standard/strict 모순 정리.
