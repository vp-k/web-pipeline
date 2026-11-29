"""Claude Code hook that keeps web-pipeline work going while a step still belongs to the agent.

Two records feed it, both written by the engine in the project's lock folder:

- `.pipeline-locks/loop-state.json`, after every loop command. Its `resume` field is
  true only while some wait or action of the loop belongs to the agent; waits that need
  a person (approvals, questions, repeated stalls) set it false.
- `.pipeline-locks/work/*.json`, after a command the agent typed for a single task or a
  lean feature. An entry is armed while finished work still owes the agent a step:
  verification after a passing completion run, the fresh-context review, or the final
  transition or feature done. Steps that need a person are never armed.

Stop: block only the session that wrote the record, unless the user opted out with
WEB_PIPELINE_NO_AUTORESUME=1, or a background subagent or engine run is still running,
whose notification wakes the agent. Other background shells, such as a dev server, do not
let the turn end; their ids join the stall key, so one finishing counts as progress. The
same unchanged state is pushed at most three times. An armed loop decides first, and a
newer user wait of the loop lets older work entries rest. SessionStart: tell the same
session to continue after a compaction or resume; other sessions only get a status hint.

SessionStart also gives every adopted project, one with `pipeline.config.yaml` and
`web_pipeline/__init__.py`, the plugin's writing rules (`rules/writing-rules.md`), loop or
not. They follow any resume text. The rules are read from the plugin folder only, never
from the project, and WEB_PIPELINE_NO_WRITING_RULES=1 turns them off. Stop never adds them.

The records sit in the project tree, so a cloned repository can ship them. Their free
text reaches the model only when the session id matches this session, which a repository
author cannot know in advance. Work entries carry no free text at all: the hook builds
their instruction from tokens it checks, and ignores an entry the task state no longer
matches.

The block counter is the only file the hook writes. It goes through a fresh temporary
file in the project's own lock folder, and never through a link: a linked folder or
counter means no write, and without a counter the hook does not block. Work entries are
never read through a link.

Standard library only. Every failure lets Claude stop normally (fail open).
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path

MARKER = '.pipeline-locks/loop-state.json'
COUNTER = '.pipeline-locks/loop-hook.json'
WORK = '.pipeline-locks/work'
RULES = Path(__file__).resolve().parents[1] / 'rules' / 'writing-rules.md'
RULES_LIMIT = 8000  # characters; a larger file is damaged, not a rule set to put in every session
BLOCK_LIMIT = 3
MAX_ENTRIES = 64
ENGINE = 'python -m web_pipeline'
STATUS = re.compile(r'[A-Z][A-Z_]{0,31}')
TASK_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{1,63}')
FEATURE_ID = re.compile(r'F-[0-9]{3,9}')
STEPS = {'task': ('verify', 'review', 'done'), 'lean': ('review', 'done')}
FINISHED = {'completed', 'failed', 'killed', 'stopped', 'cancelled', 'canceled', 'error', 'done'}
STATE_BLOCK = re.compile(r'<!-- PIPELINE_STATE_BEGIN -->\s*(?:```|~~~)json\s*(.*?)\s*(?:```|~~~)\s*'
                         r'<!-- PIPELINE_STATE_END -->', re.S)


def _flag(env, name):
    return str(env.get(name) or '').strip().lower() in {'1', 'true', 'yes', 'on'}


def _opted_out(env):
    return _flag(env, 'WEB_PIPELINE_NO_AUTORESUME')


def _count(value):
    return str(value) if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else '?'


def _progress(marker):
    status = marker.get('status')
    status = status if isinstance(status, str) and STATUS.fullmatch(status) else '?'
    return f"{_count(marker.get('done'))}/{_count(marker.get('total'))} tasks DONE, last status {status}"


def _own(record, payload):
    session = record.get('session')
    return bool(session) and session == payload.get('session_id')


def _background(payload):
    """(whether a run the agent waits for is in the background, ids of the other running shells)."""
    tasks = payload.get('background_tasks')
    if not isinstance(tasks, list):
        return bool(tasks), ()
    shells = []
    for task in tasks:
        if not isinstance(task, dict):
            continue
        status = task.get('status')
        if isinstance(status, str) and status.lower() in FINISHED:
            continue
        command = task.get('command')
        if task.get('type') != 'shell' or (isinstance(command, str) and 'web_pipeline' in command):
            return True, ()  # a subagent, an engine run or an unknown kind: its notification wakes the agent
        shells.append(str(task.get('id')))
    return False, tuple(sorted(shells))


def _key(base, shells):
    return str(base) if not shells else f"{base}|{','.join(shells)}"


def _valid(entry):
    """A work entry whose tokens the hook can put into an instruction."""
    kind, step, status = entry.get('kind'), entry.get('step'), entry.get('status')
    if kind not in STEPS or step not in STEPS[kind] or not isinstance(status, str) or not STATUS.fullmatch(status):
        return False
    if kind == 'task':
        task_id = entry.get('task_id')
        return isinstance(task_id, str) and bool(TASK_ID.fullmatch(task_id))
    feature = entry.get('feature_id')
    return feature is None or (isinstance(feature, str) and bool(FEATURE_ID.fullmatch(feature)))


def _owed(work, marker, payload, env):
    """This session's armed work entries, newest first."""
    if _opted_out(env):
        return []
    wait = None
    if marker and _own(marker, payload) and not marker.get('resume') and marker.get('status') != 'COMPLETE':
        wait = marker.get('at') if isinstance(marker.get('at'), str) else None
    owed = []
    for entry in work:
        if not isinstance(entry, dict) or entry.get('resume') is not True or not _own(entry, payload):
            continue
        if not _valid(entry):
            continue
        at = entry.get('at') if isinstance(entry.get('at'), str) else ''
        if wait and wait > at:
            continue  # the loop handed the user a wait after this entry: the user decides first
        owed.append(entry)
    return sorted(owed, key=lambda entry: str(entry.get('at') or ''), reverse=True)


def _work_text(entry):
    pause = f'Only if the user asked to pause: `{ENGINE} loop stop --reason "<their words>"`.'
    ask = ('Do not end the turn by announcing that this remains. '
           'If a person must decide something, ask now with the AskUserQuestion tool.')
    if entry['kind'] == 'task':
        task, status = entry['task_id'], entry['status']
        steps = {
            'verify': (f'Task {task} has a passing completion run but is still {status}. In this turn, compare the '
                       f'evidence with `{ENGINE} verification-plan --task {task}`, then run '
                       f'`{ENGINE} transition --task {task} --status VERIFYING` and `--status REVIEW`, '
                       'and continue with the review.'),
            'review': (f'Task {task} is in REVIEW without a recorded review. In this turn, run the pipeline-reviewer '
                       'agent on its diff and completion report, record the result with '
                       f'`{ENGINE} review --task {task} --decision <file>`, then '
                       f'`{ENGINE} transition --task {task} --status DONE`.'),
            'done': (f'Task {task} has its review recorded. Finish it now: '
                     f'`{ENGINE} transition --task {task} --status DONE`.')}
        blocked = (f'If a cause outside the project blocks it, run `{ENGINE} transition --task {task} '
                   '--status BLOCKED` and say why.')
        return f"{steps[entry['step']]} {ask} {blocked} {pause}"
    feature = entry.get('feature_id')
    finish = f'then `{ENGINE} feature done` and commit with the check table' if feature \
        else 'then commit with the check table'
    name = f'feature {feature}' if feature else 'this change'
    steps = {
        'review': (f'The check that finishes {name} passed, but its review is not recorded. In this turn, run the '
                   'pipeline-reviewer agent on it, record the result with '
                   f'`{ENGINE} feature review --decision <file>`, {finish}.'),
        'done': f'{name[0].upper() + name[1:]} is checked and reviewed. Finish it now: {finish[5:]}.'}
    return f"{steps[entry['step']]} {ask} {pause}"


def _stop(marker, payload, env, counter, work):
    if _opted_out(env):
        return None, counter
    waiting, shells = _background(payload)
    if marker and marker.get('resume') and _own(marker, payload):
        if waiting:
            return None, counter
        key = _key(marker.get('stall_key'), shells)
        blocks = counter.get('blocks', 0) + 1 if counter.get('stall_key') == key else 1
        counter = {**counter, 'stall_key': key, 'blocks': blocks}
        if blocks > BLOCK_LIMIT:
            # The loop state did not change across three pushes: let the turn end.
            return None, counter
        instruction = marker.get('instruction') or 'Follow the last loop result.'
        return {'decision': 'block', 'reason': (
            f'The web-pipeline loop still has work for you ({_progress(marker)}). {instruction} '
            f'Then run `{ENGINE} loop next` and keep going until it reports COMPLETE or a wait owned by the user. '
            f'Only if the user asked to pause: `{ENGINE} loop stop --reason "<their words>"`.')}, counter
    owed = _owed(work, marker, payload, env)
    if not owed or waiting:
        return None, counter
    key = _key('+'.join(str(entry.get('stall_key')) for entry in owed), shells)
    slot = counter.get('work') if isinstance(counter.get('work'), dict) else {}
    blocks = slot.get('blocks', 0) + 1 if slot.get('stall_key') == key else 1
    counter = {**counter, 'work': {'stall_key': key, 'blocks': blocks}}
    if blocks > BLOCK_LIMIT:
        return None, counter
    more = (f' {len(owed) - 1} more piece(s) of finished work also owe a step; this hook names the next one '
            'when this one is finished.' if len(owed) > 1 else '')
    return {'decision': 'block',
            'reason': f'Finished web-pipeline work still owes you a step. {_work_text(owed[0])}{more}'}, counter


def _session_start(marker, payload, env, counter, work):
    own_loop = bool(marker and marker.get('resume') and _own(marker, payload) and not _opted_out(env))
    owed = [] if own_loop else _owed(work, marker, payload, env)
    if owed:
        text = f'Continue the web-pipeline work this session finished before. {_work_text(owed[0])}'
    elif marker is None or (marker.get('status') == 'COMPLETE' and not marker.get('resume')):
        return None, counter
    else:
        own = _own(marker, payload)
        instruction = marker.get('instruction') if own and isinstance(marker.get('instruction'), str) else ''
        if own_loop:
            text = (f'Continue the web-pipeline loop now ({_progress(marker)}). '
                    f'{instruction} Run `{ENGINE} loop next` and keep going.')
        elif marker.get('resume') and not own:
            text = (f'A web-pipeline loop in this project has agent work pending ({_progress(marker)}), '
                    f'started by another session. Run `{ENGINE} loop status` before acting on it.')
        else:
            text = (f'A web-pipeline loop in this project is paused ({_progress(marker)}). '
                    f'{instruction} `{ENGINE} loop status` shows what it waits for.')
    text = ' '.join(text.split())
    return {'hookSpecificOutput': {'hookEventName': 'SessionStart', 'additionalContext': text}}, counter


def decide(event, marker, payload, env, counter, work=(), rules=''):
    """Pure decision: returns (hook output or None, the new block counter)."""
    if not isinstance(payload, dict):
        return None, counter
    marker = marker if isinstance(marker, dict) else None
    work = list(work or ())
    rules = rules if event == 'SessionStart' and isinstance(rules, str) else ''
    if marker is None and not work and not rules:
        return None, counter
    if event == 'Stop':
        return _stop(marker, payload, env, counter, work)
    if event == 'SessionStart':
        output, counter = _session_start(marker, payload, env, counter, work)
        if rules:
            text = f"{output['hookSpecificOutput']['additionalContext']}\n\n{rules}" if output else rules
            output = {'hookSpecificOutput': {'hookEventName': 'SessionStart', 'additionalContext': text}}
        return output, counter
    return None, counter


def _writing_rules(root, env):
    """The plugin's writing rules for an adopted project, or '' (fail open)."""
    if _flag(env, 'WEB_PIPELINE_NO_WRITING_RULES'):
        return ''
    try:
        if not ((root / 'pipeline.config.yaml').is_file() and (root / 'web_pipeline' / '__init__.py').is_file()):
            return ''
        text = RULES.read_text(encoding='utf-8-sig').strip()
    except (OSError, UnicodeError):
        return ''
    return text if len(text) <= RULES_LIMIT else ''


def _read(path):
    try:
        value = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _task_status(root, task_id):
    try:
        text = (root / 'Docs' / 'Work' / task_id / 'STATE.md').read_text(encoding='utf-8-sig')
        blocks = STATE_BLOCK.findall(text)
        state = json.loads(blocks[0]) if len(blocks) == 1 else None
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict) or state.get('task_id') != task_id:
        return None
    return state.get('status')


def _still_owed(root, entry):
    """Whether the task or feature still is where the entry says, so a stale entry blocks nothing."""
    if entry['kind'] == 'task':
        return _task_status(root, entry['task_id']) == entry['status']
    feature = entry.get('feature_id')
    if feature is None:
        return True
    backlog = _read(root / 'Docs' / 'Work' / 'FEATURES.json') or {}
    features = backlog.get('features')
    return isinstance(features, list) and any(
        isinstance(item, dict) and item.get('id') == feature and item.get('status') == 'ACTIVE' for item in features)


def _work(root):
    folder = root / WORK
    inside = os.path.normcase(os.path.join(os.path.realpath(root), '.pipeline-locks', 'work'))
    try:
        if not folder.is_dir() or os.path.normcase(os.path.realpath(folder)) != inside:
            return []
        entries = []
        for path in sorted(folder.glob('*.json'))[:MAX_ENTRIES]:
            if path.is_symlink() or not path.is_file():
                continue
            entry = _read(path)
            if entry and _valid(entry) and _still_owed(root, entry):
                entries.append(entry)
        return entries
    except OSError:
        return []


def _save(root, counter):
    folder = root / '.pipeline-locks'
    target = root / COUNTER
    inside = os.path.normcase(os.path.join(os.path.realpath(root), '.pipeline-locks'))
    if os.path.normcase(os.path.realpath(folder)) != inside or target.is_symlink():
        raise OSError('the lock folder or the counter is a link')
    descriptor, temporary = tempfile.mkstemp(prefix='.loop-hook.', suffix='.tmp', dir=folder)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            stream.write(json.dumps(counter))
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        event = argv[0] if argv else ''
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            return 0
        root = Path(os.environ.get('CLAUDE_PROJECT_DIR') or payload.get('cwd') or os.getcwd())
        marker = _read(root / MARKER)
        work = _work(root)
        rules = _writing_rules(root, os.environ) if event == 'SessionStart' else ''
        if marker is None and not work and not rules:
            return 0
        counter = _read(root / COUNTER) or {}
        output, updated = decide(event, marker, payload, os.environ, counter, work, rules)
        if updated != counter:
            _save(root, updated)
        if output:
            sys.stdout.write(json.dumps(output))
    except Exception:  # noqa: BLE001 - a hook failure must never trap the session
        return 0
    return 0


if __name__ == '__main__':
    sys.exit(main())
