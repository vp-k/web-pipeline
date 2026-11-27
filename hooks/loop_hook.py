"""Claude Code hook that keeps a web-pipeline loop going while work remains for the agent.

The engine writes `.pipeline-locks/loop-state.json` after every loop command. Its
`resume` field is true only while some wait or action belongs to the agent; waits
that need a person (approvals, questions, repeated stalls) set it false.

Stop: block the stop only when resume is true, the marker was written by this
session, no background task is running, the user has not opted out with
WEB_PIPELINE_NO_AUTORESUME=1, and the same unchanged loop state has not been
pushed three times in a row. SessionStart: tell the same session to continue
after a compaction or resume; other sessions only get a status hint.

The marker sits in the project tree, so a cloned repository can ship one. Its free
text reaches the model only when its session id matches this session, which a
repository author cannot know in advance. Everything else is reduced to counts and a
status token.

The block counter is the only file the hook writes. It goes through a fresh temporary
file in the project's own lock folder, and never through a link: a linked folder or
counter means no write, and without a counter the hook does not block.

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
BLOCK_LIMIT = 3
ENGINE = 'python -m web_pipeline'
STATUS = re.compile(r'[A-Z][A-Z_]{0,31}')


def _opted_out(env):
    return str(env.get('WEB_PIPELINE_NO_AUTORESUME') or '').strip().lower() in {'1', 'true', 'yes', 'on'}


def _count(value):
    return str(value) if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else '?'


def _progress(marker):
    status = marker.get('status')
    status = status if isinstance(status, str) and STATUS.fullmatch(status) else '?'
    return f"{_count(marker.get('done'))}/{_count(marker.get('total'))} tasks DONE, last status {status}"


def _own(marker, payload):
    session = marker.get('session')
    return bool(session) and session == payload.get('session_id')


def decide(event, marker, payload, env, counter):
    """Pure decision: returns (hook output or None, the new block counter)."""
    if not isinstance(marker, dict) or not isinstance(payload, dict):
        return None, counter
    if event == 'Stop':
        if (_opted_out(env) or not marker.get('resume') or not _own(marker, payload)
                or payload.get('background_tasks')):
            return None, counter
        key = marker.get('stall_key')
        blocks = counter.get('blocks', 0) + 1 if counter.get('stall_key') == key else 1
        counter = {'stall_key': key, 'blocks': blocks}
        if blocks > BLOCK_LIMIT:
            # The loop state did not change across three pushes: let the turn end.
            return None, counter
        instruction = marker.get('instruction') or 'Follow the last loop result.'
        return {'decision': 'block', 'reason': (
            f'The web-pipeline loop still has work for you ({_progress(marker)}). {instruction} '
            f'Then run `{ENGINE} loop next` and keep going until it reports COMPLETE or a wait owned by the user. '
            f'Only if the user asked to pause: `{ENGINE} loop stop --reason "<their words>"`.')}, counter
    if event == 'SessionStart':
        if marker.get('status') == 'COMPLETE' and not marker.get('resume'):
            return None, counter
        own = _own(marker, payload)
        instruction = marker.get('instruction') if own and isinstance(marker.get('instruction'), str) else ''
        if marker.get('resume') and own and not _opted_out(env):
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
    return None, counter


def _read(path):
    try:
        value = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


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
        if marker is None:
            return 0
        counter = _read(root / COUNTER) or {}
        output, updated = decide(event, marker, payload, os.environ, counter)
        if updated != counter:
            _save(root, updated)
        if output:
            sys.stdout.write(json.dumps(output))
    except Exception:  # noqa: BLE001 - a hook failure must never trap the session
        return 0
    return 0


if __name__ == '__main__':
    sys.exit(main())
