: << 'CMDBLOCK'
@echo off
rem cmd half of a cmd/bash polyglot. Quiet no-op unless this project has a web-pipeline loop marker or work record,
rem or the session starts in an adopted project, which gets the writing rules.
rem Python comes from PATH only. Nothing in the project tree may choose the program that runs,
rem because a cloned repository can ship the marker; cmd would otherwise search the current folder first.
setlocal
set "NoDefaultCurrentDirectoryInExePath=1"
set "WP_ROOT=%CLAUDE_PROJECT_DIR%"
if "%WP_ROOT%"=="" set "WP_ROOT=%CD%"
rem No goto: label lookup is unreliable in a batch file with LF line endings.
set "WP_RUN="
if /i "%~1"=="SessionStart" if exist "%WP_ROOT%\pipeline.config.yaml" if exist "%WP_ROOT%\web_pipeline\__init__.py" set "WP_RUN=1"
if exist "%WP_ROOT%\.pipeline-locks\loop-state.json" set "WP_RUN=1"
if exist "%WP_ROOT%\.pipeline-locks\work\*.json" set "WP_RUN=1"
if not defined WP_RUN exit /b 0
rem Try each name; a stub that cannot start, such as the Store alias, is skipped.
for %%P in (python python3 py) do (
  %%P -c "" <nul >nul 2>&1 && (
    %%P "%~dp0loop_hook.py" %*
    exit /b 0
  )
)
exit /b 0
CMDBLOCK

# bash half: same behaviour. Only absolute PATH hits, so an empty or "." PATH entry cannot pick a project file.
ROOT="${CLAUDE_PROJECT_DIR:-$PWD}"
adopted() { [ "$1" = SessionStart ] && [ -f "$ROOT/pipeline.config.yaml" ] && [ -f "$ROOT/web_pipeline/__init__.py" ]; }
adopted "$1" || [ -f "$ROOT/.pipeline-locks/loop-state.json" ] || [ -d "$ROOT/.pipeline-locks/work" ] || exit 0
DIR="$(cd "$(dirname "$0")" && pwd)"
for name in python3 python py; do
  py="$(command -v "$name" 2>/dev/null)" || continue
  case "$py" in
    /*) "$py" -c "" </dev/null >/dev/null 2>&1 && exec "$py" "$DIR/loop_hook.py" "$@" ;;
  esac
done
exit 0
