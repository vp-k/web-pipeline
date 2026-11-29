# web-pipeline

Claude Code 플러그인 **`web-pipeline`**: 웹 프로젝트에서 기능을 먼저 만들고, 커밋 전에 실제 검사로 문제를 잡는 파이프라인 엔진과 그 운용 스킬.

- 기본 흐름은 `lean`이다. 기능 하나를 테스트와 함께 만들고 `check`를 돌린 뒤 리뷰 한 번을 거쳐 커밋한다.
- `check`는 켜진 실제 검사를 돌린다. 켜지지 않은 검사, 줄어든 검사, 의존성 변경은 결과에 남긴다.
- 인증, 결제, 스키마, 비밀 값처럼 위험한 경로는 위험 등급(T0–T4)으로 올려 사용자 결정을 받는다.
- 추적 작업(`Docs/Work/<TaskId>/`), 승인 게이트, 작업 큐는 T4와 Release 같은 작업에 쓴다.

- 엔진은 **프로젝트 안에 복사**된다(`python -m web_pipeline …`). 플러그인이 새 버전이 되어도 프로젝트의 엔진은 명시적 `upgrade` 전까지 바뀌지 않는다.
- 플러그인 자체는 도입·진단·업그레이드·복원만 담당한다(`scripts/pipeline.py`).

## 설치

```text
/plugin marketplace add vp-k/devncat
/plugin install web-pipeline@devncat
```

요구 사항: Python 3.11+, Git, 그리고 도입된 프로젝트에 `requirements-pipeline.txt`(`jsonschema`, `cryptography`, `Pillow`).

2.15.0부터 lean 프로젝트는 켜진 검사로 바로 시작한다. 경로 규칙은 단어 단위로 위험 경로를 잡는다. [제품 우선 도입 기준](skills/web-pipeline/references/product-first.md)을 참고한다. 기존 프로젝트는 관리형 업그레이드 전까지 이전 엔진과 설정을 유지한다. 업그레이드 뒤 설정 이전은 `/web-pipeline:upgrade` 안내를 따른다.

## 구성

| 항목 | 내용 |
| --- | --- |
| `/web-pipeline:adopt [path] [--domains a,b] [--ci] [--workflow lean\|tracked]` | 프로젝트에 엔진 도입. 미리보기 → 충돌 없음 확인 → 복사. 기존 파일은 덮어쓰지 않는다 |
| `/web-pipeline:status [TaskId]` | 세션 시작 시 읽기 전용 현황(준비 상태, 작업, 락, 큐, 다음 할 일) |
| `/web-pipeline:check <기능>` | lean 모드 기능 개발. 테스트와 구현, 커밋 전 `check`, 리뷰 1회, 결과표를 넣은 커밋. 프로젝트 전체는 기능 목록(`feature add/next/done`)으로 순서대로 진행 |
| `/web-pipeline:task <TaskId>` | 작업 1건을 생성·준비·구현·검증·리뷰·완료까지 |
| `/web-pipeline:loop [plan]` | 큐로 여러 작업을 정지 조건까지 계속. 횟수·시간 한도는 묻지 않고 진척이나 진단으로 스스로 갱신 |
| `/web-pipeline:upgrade [path] [--apply] [--allow-edition-change]` | 도입된 프로젝트의 엔진 업그레이드(백업·복원 포함). Codex판 엔진은 동의 플래그가 있어야 바꾼다 |
| 스킬 `web-pipeline` | 위 작업의 규칙·레퍼런스(`skills/web-pipeline/`). 요청에 따라 자동 로드 |
| 에이전트 `pipeline-reviewer` | tracked T1/T2 로컬 리뷰와 lean 기능별 커밋 전 리뷰에 사용. 기능 부재 시 별도의 실제 자체 리뷰를 기록 |
| 훅 `SessionStart`, `Stop` | 에이전트 몫이 남은 루프와 작업을 이어 가게 한다. 도입된 프로젝트에는 세션을 시작할 때 글쓰기 규칙(`rules/writing-rules.md`)을 넣는다. 규칙만 끄려면 `WEB_PIPELINE_NO_WRITING_RULES=1` |
| 에이전트 `pipeline-diagnostician` | 큐가 횟수·시간 한도에 닿았을 때 원인을 독립적으로 진단. 루프는 자기 가설과 맞춰 고치고 다시 확인한 뒤 스스로 갱신한다. 승인자가 아니다 |

## 저장소 구조

```text
.claude-plugin/plugin.json   플러그인 매니페스트 (버전은 kit/web_pipeline/__init__.py에서 동기화)
commands/  agents/  skills/  Claude Code 구성 요소
hooks/  rules/               세션 훅과 훅이 넣는 글쓰기 규칙
kit/                         프로젝트로 복사되는 엔진·스키마·스크립트·문서 (유일한 원본)
kit-manifest.json            kit 파일 해시. doctor가 무결성 검사에 사용
scripts/pipeline.py          플러그인 부트스트랩 (doctor | adopt | inspect | upgrade | restore)
tests/                       엔진·배포 테스트 (python tools/test.py)
tools/release.py             버전 동기화 + 매니페스트 재생성
docs/history/                이전(Codex판) 결정 기록. 배포되지 않음
```

## 개발

```console
python tools/test.py                 # 전체 (파일 단위 병렬, 워커는 CPU 절반·최대 4개, 약 20분)
python tools/test.py friction cli    # 이름에 포함된 파일만
python tools/release.py              # kit 수정 후 반드시. 매니페스트·plugin.json 갱신
python tools/release.py --check      # CI/테스트가 쓰는 검사
python scripts/pipeline.py doctor
```

`kit/` 안의 파일을 바꿨다면 `python tools/release.py`를 돌려야 `doctor`와 `tests/test_distribution.py`가 통과한다. 버전은 `kit/web_pipeline/__init__.py`의 `__version__` 한 곳에서만 올린다(엔진 업그레이드 호환성 때문에 메이저는 2를 유지).

## Codex판에서 온 프로젝트

이전 `codex-web-pipeline`으로 도입한 프로젝트도 `/web-pipeline:upgrade`로 엔진을 올린다. 아래처럼 Codex판으로 잡히면 사용자 동의를 받고 `--allow-edition-change`를 붙인다. `PIPELINE.md`를 `kit/PIPELINE.md`에서 복사하고 `CLAUDE.md`에 `@PIPELINE.md` 한 줄을 추가하면 Claude Code가 같은 규칙을 읽는다. 기존 `AGENTS.md`는 그대로 둬도 된다.

Codex판은 이 플러그인이 갈라져 나온 뒤에도 따로 릴리스된다. 업그레이드 도구는 엔진 파일에 Codex 세션 변수(`CODEX_THREAD_ID`, `CODEX_SESSION_ID`)나 기본값 `'codex'`가 있는지 보고 Codex판을 알아본다. 갈라지기 전 판인 2.10 이하도 여기에 걸린다. 미리보기는 `edition` 필드로 알리고, `--apply`는 `--allow-edition-change` 없이는 거부한다. 판을 바꾸면 Codex판에만 있던 동작이 사라지므로 사용자가 정한다.
