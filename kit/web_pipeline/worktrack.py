"""What the session that finished a piece of work still owes on it, for the Stop hook.

A task whose completion run passed, or a lean check that opened the commit gate, leaves
steps that belong to the agent: verification, the fresh-context review, and the final
transition or feature done. An agent that ends its turn by announcing "the review remains"
leaves them undone. cli.main records one entry per piece of work after each command the
agent types, in .pipeline-locks/work/. The Stop hook blocks the same session's stop with
a fixed instruction while an entry is armed.

Only commands typed through cli.main record entries. The loop calls the engine directly
and speaks for its own work through the loop marker. Steps that need a person, such as a
signed review, an approval or a protected-path decision, are never armed. BLOCKED, DONE,
loop stop and WEB_PIPELINE_NO_AUTORESUME=1 clear or skip the entry.

Every write here is best effort. A failure never changes the result of the command.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .common import PipelineError, atomic_json, canonical_hash, load_config, read_state, safe_path, utc_now

WORK = '.pipeline-locks/work'
OPT_OUT = 'WEB_PIPELINE_NO_AUTORESUME'
LEAN = 'lean'


def _session() -> str | None:
    return os.environ.get('CLAUDE_CODE_SESSION_ID') or None


def _opted_out() -> bool:
    return str(os.environ.get(OPT_OUT) or '').strip().lower() in {'1', 'true', 'yes', 'on'}


def _path(root: Path, name: str) -> Path:
    return safe_path(root, f'{WORK}/{name}.json')


def _clear(root: Path, name: str) -> None:
    path = _path(root, name)
    if path.is_file() and not path.is_symlink():
        path.unlink()


def _record(root: Path, name: str, entry: dict[str, Any] | None) -> None:
    session = _session()
    if entry is None or session is None or _opted_out():
        _clear(root, name)
        return
    folder = safe_path(root, WORK)
    folder.mkdir(parents=True, exist_ok=True)
    stall = canonical_hash({key: entry.get(key) for key in sorted(entry)})
    atomic_json(_path(root, name), {'version': 1, **entry, 'resume': True, 'session': session,
                                     'stall_key': stall, 'at': utc_now()})


def _task_step(root: Path, config: dict[str, Any], state: dict[str, Any]) -> str | None:
    status = state['status']
    if status == 'VERIFYING' or (status == 'IN_PROGRESS' and state.get('full_run')):
        return 'verify'
    if status != 'REVIEW':
        return None
    from .local_review import ordinary_work, validate_review
    if not ordinary_work(config, state):
        return None  # a signed review or an approval belongs to people
    if state['risk_tier'] == 'T0':
        return 'done'
    try:
        validate_review(root, config, state)
    except (PipelineError, OSError, ValueError, KeyError):
        return 'review'
    return 'done'


def task(root: Path, task_id: str) -> None:
    """Record or clear what the session owes on task_id after a command."""
    try:
        root = Path(root).resolve()
        try:
            config, state = load_config(root), read_state(root, task_id)
        except (PipelineError, OSError, ValueError):
            _clear(root, f'task-{task_id}')  # archived, renamed or unreadable: nothing to finish here
            return
        step = _task_step(root, config, state)
        entry = None if step is None else {
            'kind': 'task', 'task_id': task_id, 'status': state['status'], 'step': step,
            'revision': state.get('revision'), 'run_id': state.get('full_run')}
        _record(root, f'task-{task_id}', entry)
    except Exception:  # noqa: BLE001 - the entry only feeds the hook; the command result stands
        pass


def lean(root: Path) -> None:
    """Record or clear what the session owes on the lean commit gate after check or feature."""
    try:
        root = Path(root).resolve()
        config = load_config(root, kit=True)
        from .lean import workflow
        if workflow(config) != 'lean':
            return
        from . import features
        step, entry = None, None
        backlog = safe_path(root, features.BACKLOG).is_file()
        feature = features.active(root) if backlog else None
        run, reason = features._gate(root, config, feature)
        if (reason is None and run is not None and (feature or not backlog)
                and not run.get('decisions') and not run.get('weakened_checks')):
            reviewed = features.reviewed(root, config, run)
            step = 'done' if reviewed and feature else (None if reviewed else 'review')
        if step and run is not None:
            entry = {'kind': LEAN, 'task_id': None, 'feature_id': feature['id'] if feature else None,
                     'status': 'ACTIVE' if feature else 'PASS', 'step': step, 'run_id': run['run_id']}
        _record(root, LEAN, entry)
    except Exception:  # noqa: BLE001 - the entry only feeds the hook; the command result stands
        pass


def pause(root: Path) -> None:
    """The user paused: nothing this project records is owed any more."""
    try:
        folder = safe_path(Path(root).resolve(), WORK)
        if folder.is_dir() and not folder.is_symlink():
            for path in folder.glob('*.json'):
                if path.is_file() and not path.is_symlink():
                    path.unlink()
    except Exception:  # noqa: BLE001 - a pause still stands without the cleanup
        pass
