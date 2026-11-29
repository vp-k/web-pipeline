"""Durable scheduling for the active coding agent; never a human approver.

Only queue commands cooperate with this lease. External filesystem writers and
independent engine invocations still require host/workspace isolation.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import uuid

from .approval import validate_approvals
from .common import (ApprovalRequired, PipelineError, atomic_json, canonical_hash, code_snapshot, hash_file,
                     load_config, lock, parse_time, read_state, safe_path, source_fingerprint,
                     utc_now, validate_schema)
from .common import write_state
from .budget import (STOP_PREFIXES, BudgetLimit, additions, autonomy, grant, migrate_queue, migrate_task,
                     reached_stops, release_stops, new_accounting, same_failure_releases, seconds_between,
                     settle_interrupted, task_remaining, time_mode, time_warnings)
from .runner import _enforce_iteration_limits, run_profile, validate_completion
from .state import _roles, policy_check, transition
from .local_review import ordinary_work, record_review, validate_decision
from .git_state import require_settled_checkout

QUEUE = 'Docs/Work/AUTOPILOT.json'
# Read by the plugin's Stop and SessionStart hooks; the lock folder is never part of the tree digest.
MARKER = '.pipeline-locks/loop-state.json'
# Written by loop stop when the user asks for a pause; any loop next removes it.
STOP_FILE = '.pipeline-locks/loop-stop.json'
# Interruptions or machine failures of one task, without progress between them, before it waits on the user.
STALL_LIMIT = 3
OPT_OUT = 'WEB_PIPELINE_NO_AUTORESUME'
APPROVAL_HELP = ('Report this to the user: a human approval is missing. They review the scope with approval-request '
                 'and record it with approve (or a signed approval under the strict policy). loop next then continues '
                 'without a retry.')


class _Wait(PipelineError):
    """A loop wait together with the party who can end it: agent, user or dependency."""

    def __init__(self, reason, owner, instruction):
        super().__init__(reason)
        self.owner, self.instruction = owner, instruction


def _agent_help(task_id):
    return (f"Read the error, find and fix its cause in the project, then run loop retry --task {task_id} "
            "--reason '<what you fixed>' and loop next. Do not end the turn here.")


def _user_help(task_id):
    return (f"Report this to the user and wait for their answer. Then run loop renew --task {task_id} "
            "--reason '<their words>' and loop next.")


def _stalls(queue, task_id):
    """Interruptions and agent-owned machine failures of a task since it last moved or the user renewed it."""
    count = 0
    for event in reversed(queue['events']):
        if event.get('task_id') != task_id:
            continue
        kind = event['kind']
        if kind in {'EXECUTED', 'DECISION', 'RECONCILE'}:
            break
        if kind == 'RENEW' and not (event.get('grant') or {}).get('mode'):
            break  # a user renewal; automatic ones carry a mode
        if (kind == 'WAIT' and event.get('owner') == 'agent') or (kind == 'RECOVER' and event.get('action')):
            count += 1
    return count


def _opted_out():
    return str(os.environ.get(OPT_OUT) or '').strip().lower() in {'1', 'true', 'yes', 'on'}


def _write_marker(root, result, queue=None):
    """Record the last loop result for the hooks. A marker failure never fails the loop."""
    try:
        folder = safe_path(root, '.pipeline-locks')
        folder.mkdir(exist_ok=True)
        if queue is None and safe_path(root, QUEUE).exists():
            queue = json.loads(safe_path(root, QUEUE, True).read_text(encoding='utf-8-sig'))
        items = (queue or {}).get('items', [])
        done = 0
        for item in items:
            try:
                done += read_state(root, item['task_id'])['status'] == 'DONE'
            except (PipelineError, OSError, ValueError, KeyError):
                pass
        status = result.get('status')
        key = canonical_hash({'steps': (queue or {}).get('steps'), 'done': done, 'status': status,
                              'items': [[i.get('task_id'), i.get('waiting'), i.get('cursor'), i.get('owner')]
                                        for i in items]})
        armed = bool(result.get('resume')) and not _opted_out() and not safe_path(root, STOP_FILE).exists()
        marker = {'version': 1, 'status': status, 'resume': armed,
                  'steps': (queue or {}).get('steps'), 'done': done, 'total': len(items),
                  'queue_id': (queue or {}).get('queue_id'), 'stall_key': key,
                  'instruction': result.get('instruction'), 'at': utc_now(),
                  'session': os.environ.get('CLAUDE_CODE_SESSION_ID') or None}
        atomic_json(safe_path(root, MARKER), marker)
    except Exception:  # noqa: BLE001 - the marker only feeds the hooks; the loop result stands
        pass
    return result


def _save(root, queue):
    validate_schema(root, 'autopilot', queue)
    atomic_json(safe_path(root, QUEUE), queue)


def _load(root):
    queue = json.loads(safe_path(root, QUEUE, True).read_text(encoding='utf-8-sig'))
    validate_schema(root, 'autopilot', queue)
    if queue.get('schema_version') != '1.0':
        raise PipelineError('Unsupported autopilot checkpoint')
    validate_schema(root, 'autopilot-plan', queue['plan'])
    if [item['task_id'] for item in queue['items']] != [item['task_id'] for item in queue['plan']['tasks']]:
        raise PipelineError('Queue task inventory mismatch')
    additions(root, queue)
    if [event['sequence'] for event in queue['events']] != list(range(1, len(queue['events']) + 1)):
        raise PipelineError('Queue event sequence is incomplete')
    # Task renewals live in task state; their queue events carry the task id.
    if queue.get('budget_version') == 1 and [r['id'] for r in queue['renewals']] != [
            e.get('grant', {}).get('id') for e in queue['events'] if e['kind'] == 'RENEW' and e['task_id'] is None]:
        raise PipelineError('Queue renewals do not match their audit events')
    return queue


def _event(queue, kind, task_id=None, **details):
    queue['events'].append({'sequence': len(queue['events']) + 1, 'at': utc_now(),
                            'kind': kind, 'task_id': task_id, **details})


def _identity(root, state, config):
    return {'revision': state['revision'], 'state_hash': canonical_hash(state),
            'fingerprint': source_fingerprint(root, config, state),
            'tree_digest': code_snapshot(root, config)['tree_digest'],
            'full_run': state['full_run']}


def start(root, plan, trust=None):
    root = Path(root).resolve()
    config = load_config(root)  # NOT_READY and kit are not execution modes.
    validate_schema(root, 'autopilot-plan', plan)
    # Freeze the project default at creation; never reinterpret old checkpoints.
    plan = {**plan, 'time_budget_mode': plan.get('time_budget_mode', time_mode(config['iteration_limits']))}
    identifiers = [item['task_id'] for item in plan['tasks']]
    if len(set(identifiers)) != len(identifiers):
        raise PipelineError('Duplicate queued task')
    graph = {item['task_id']: item['depends_on'] for item in plan['tasks']}
    visited = set()
    def visit(name, stack):
        if name in stack:
            raise PipelineError('Dependency cycle')
        if name not in graph:
            raise PipelineError('Dependency outside authorized queue')
        if name in visited:
            return
        for dependency in graph[name]:
            visit(dependency, stack | {name})
        visited.add(name)
    for name in identifiers:
        visit(name, set())
    from .scopes import enabled, task_scope
    if enabled(config):
        for name in identifiers:
            scope = task_scope(root, config, read_state(root, name))
            if scope['level'] == 'phase' and not set(scope['members']) <= set(graph[name]):
                raise PipelineError('Queued phases require explicit dependencies on every member task')
    with lock(root, 'autopilot'):
        require_settled_checkout(root)
        from .implementation_groups import validate_groups
        validate_groups(root, config, plan, starting=True)
        if safe_path(root, QUEUE).exists():
            previous = _load(root)
            if previous['lease'] or _completion_result(root, previous, trust)['status'] != 'COMPLETE':
                raise PipelineError('Queue already exists; resume it with loop next (a spent budget continues as its '
                                    'auto_renew says); never reset history')
            history = safe_path(root, f"Docs/Work/AUTOPILOT-{previous['queue_id']}.json")
            if history.exists():
                raise PipelineError('Queue history already exists; refusing overwrite')
            atomic_json(history, previous)
        items = [{'task_id': name, 'revision': read_state(root, name)['revision'],
                  'cursor': 'IMPLEMENT', 'waiting': None, 'advisory': None} for name in identifiers]
        queue = {'schema_version': '1.0', 'queue_id': uuid.uuid4().hex, 'plan': plan,
                 'started_utc': utc_now(), 'steps': 0, 'lease': None, 'items': items, 'events': [], **new_accounting()}
        _event(queue, 'START', reason=plan['objective'], task_order=identifiers,
               dependencies=graph, authority='user-scoped work, not human approval')
        _save(root, queue)
    return _write_marker(root, {'status': 'STARTED', 'queue_id': queue['queue_id'], 'checkpoint': QUEUE,
                                'resume': True, 'instruction': 'Call loop next. Do not end the turn here.'}, queue)


def status(root):
    root = Path(root).resolve()
    queue = _load(root)
    limit = _queue_limit(queue)
    paused = LIMIT_REASONS[limit] if limit else None
    try:
        config = load_config(root)
    except PipelineError:
        config = None
    return {'status': 'BUSY' if queue['lease'] else ('PAUSED_LIMIT' if paused else 'IDLE'), 'queue_id': queue['queue_id'],
            'paused_reason': paused,
            # Read-only: says how a spent budget continues; loop next performs a progress grant.
            'auto_renew': _queue_auto(config, queue, limit) if limit else None,
            'warnings': _time_warnings(root, queue),
            'steps': queue['steps'], 'lease': queue['lease'], 'events': queue['events'],
            'budget': {key: queue.get(key) for key in ('budget_version', 'active_seconds', 'renewals')},
            'tasks': [{**item, 'task_status': read_state(root, item['task_id'])['status'],
                       'iteration': read_state(root, item['task_id'])['iteration']}
                      for item in queue['items']]}


LIMIT_REASONS = {'legacy': 'legacy queue accounting requires loop renew --queue migration',
                 'steps': 'queue step limit reached; use loop renew --queue --extra-attempts',
                 'time': 'queue active-time limit reached; use loop renew --queue --extra-minutes'}
AUTO_PROGRESS = 'Automatic: verified progress since the last grant'
DIAGNOSE = ('A budget stop is not a question for the user. Write your own root-cause hypothesis from the repair '
            'log first, then ask the pipeline-diagnostician agent for an independent one. If the two disagree, '
            'run one rebuttal round and then one experiment that tells them apart. Fix the cause and rerun the '
            'failing check. Save the agreed diagnosis as a decision JSON with evidence and consulted, run the '
            'auto_renew command, then call loop next. Ask the user only when auto_renew is not allowed or the '
            'cause is outside the project; approvals, protected changes and releases stay with the user.')


def _queue_out(queue):
    """Which queue budgets are spent: (steps, time). Legacy accounting is reported separately."""
    minutes, steps = additions(Path('.'), queue)
    plan = queue['plan']
    return (queue['steps'] >= plan.get('max_steps', 100) + steps,
            time_mode(plan) == 'enforce' and queue['active_seconds'] >= (plan.get('elapsed_minutes', 120) + minutes) * 60)


def _queue_limit(queue):
    if queue.get('budget_version') != 1:
        return 'legacy'
    steps, time = _queue_out(queue)
    return 'steps' if steps else ('time' if time else None)


def _limited(queue):
    limit = _queue_limit(queue)
    return LIMIT_REASONS[limit] if limit else None


def _minutes(value):
    return min(max(1, math.ceil(value)), 1440)


def _progress(event, done_only=False):
    """Verified forward movement: a finished task, a passing run or a recorded agent result."""
    if event['kind'] == 'EXECUTED' and event.get('action') == 'DONE':
        return True
    if done_only:
        return False
    if event['kind'] == 'EXECUTED':
        return (event.get('outcome') or {}).get('status') == 'PASS'
    return event['kind'] == 'DECISION' and event.get('outcome') in {'prepared', 'implemented', 'reviewed'}


def _queue_progress(queue, limit):
    """Progress since the last grant of this budget; only a finished task renews steps."""
    field = 'extra_attempts' if limit == 'steps' else 'extra_minutes'
    cutoff = max((e['sequence'] for e in queue['events']
                  if e['kind'] == 'RENEW' and e['task_id'] is None and e.get('grant', {}).get(field, 0) > 0), default=0)
    return next((e for e in reversed(queue['events'])
                 if e['sequence'] > cutoff and _progress(e, done_only=limit == 'steps')), None)


def _task_progress(queue, iteration, task_id):
    """Progress of one task since its last time grant."""
    stamps = [parse_time(r['at']) for r in iteration.get('renewals', []) if r['extra_minutes'] > 0]
    cutoff = max(stamps, default=None)
    return next((e for e in reversed(queue['events']) if e['task_id'] == task_id and _progress(e)
                 and (cutoff is None or parse_time(e['at']) > cutoff)), None)


def _progress_record(root, minutes, attempts, event):
    record = grant(root, AUTO_PROGRESS, minutes, attempts)
    record.update(mode='progress', progress={'event': event['sequence'], 'kind': event['kind'],
                                             'action': event.get('action')})
    validate_schema(root, 'renewal', record)
    return record


def _queue_amounts(queue, steps_out, time_out):
    plan = queue['plan']
    return (_minutes(plan.get('elapsed_minutes', 120)) if time_out else 0,
            min(plan.get('max_steps', 100), 1000) if steps_out else 0)


def _append_queue_grant(root, queue, record):
    record['usage_before'] = {key: queue.get(key) for key in ('steps', 'active_seconds')}
    queue['renewals'].append(record)
    _event(queue, 'RENEW', reason=record['reason'], grant=record)
    _save(root, queue)
    return record


def _queue_progress_grant(root, config, queue, limit):
    """Renew one spent queue budget by itself when work moved forward since its last grant."""
    if limit == 'legacy' or config is None or autonomy(config)[0] != 'autonomous':
        return None
    event = _queue_progress(queue, limit)
    if event is None:
        return None
    minutes, attempts = _queue_amounts(queue, limit == 'steps', limit == 'time')
    return _append_queue_grant(root, queue, _progress_record(root, minutes, attempts, event))


def _queue_diagnosed(queue):
    """Diagnosed queue grants since the last user renewal or finished task."""
    count = 0
    for event in queue['events']:
        if event['kind'] == 'EXECUTED' and event.get('action') == 'DONE':
            count = 0
        elif event['kind'] == 'RENEW' and event['task_id'] is None:
            mode = event.get('grant', {}).get('mode')
            count = count + 1 if mode == 'diagnosed' else (count if mode else 0)
    return count


def _queue_auto(config, queue, limit):
    """How a paused queue continues; read-only."""
    if config is None:
        return {'allowed': False, 'mode': 'user', 'why': 'configuration is unavailable', 'command': None}
    mode, cap = autonomy(config)
    if mode != 'autonomous':
        return {'allowed': False, 'mode': 'user', 'command': None,
                'why': "autonomy.renewals is 'user'; only a user renewal continues the queue"}
    if limit == 'legacy':
        return {'allowed': False, 'mode': 'user', 'command': None,
                'why': 'legacy queue accounting needs a user renewal to migrate it'}
    if _queue_progress(queue, limit):
        return {'allowed': True, 'mode': 'progress', 'command': 'loop next',
                'why': 'verified progress since the last grant; loop next renews the budget by itself'}
    count = _queue_diagnosed(queue)
    return {'allowed': count < cap, 'mode': 'diagnosed',
            'command': 'loop renew --queue --auto --decision <diagnosis.json>',
            'why': ('no verified progress since the last grant; diagnose why no task finished' if count < cap else
                    f'{count} automatic queue grants since the last user renewal reached the cap')}


def _queue_instruction(auto):
    if auto['allowed'] and auto['mode'] == 'progress':
        return 'Call loop next; it renews the spent budget from verified progress.'
    if auto['allowed']:
        return ('The queue budget ran out with no verified progress since its last grant. ' + DIAGNOSE)
    return 'Report the queue limit and its why to the user; only a user renewal continues it.'


def _wait_instruction(waits):
    stops = [w['auto_renew'] for w in waits if 'auto_renew' in w]
    if any(auto['allowed'] for auto in stops):
        return ('A task reached a budget stop. ' + DIAGNOSE + ' A task whose options are exhausted waits while the '
                'other tasks continue; report the remaining stops together once.')
    if stops:
        return 'Report each budget stop with its why to the user; only a user renewal continues those tasks.'
    return None


def _failure_key(iteration):
    return 'last_failure' if 'last_failure' in iteration else 'last_failure_fingerprint'


def _task_needs(config, iteration):
    """What a task has spent: (reached failure stops, failed attempts out, time out)."""
    limits = config['iteration_limits']
    _, attempts = additions(Path('.'), iteration)
    return (reached_stops(config, iteration),
            iteration['failed_attempts'] >= limits.get('total_attempts', 5) + attempts,
            time_mode(limits) == 'enforce' and task_remaining(config, iteration) <= 0)


def _task_blocker(config, state):
    """Why the loop may not renew this task by itself at all; None when it may."""
    if autonomy(config)[0] != 'autonomous':
        return "autonomy.renewals is 'user'; only a user renewal with a reason continues this task"
    if state['status'] == 'DONE':
        return 'DONE work needs no new execution budget; revise authorized scope first'
    iteration = state['iteration']
    if iteration.get('budget_version') != 1:
        return 'Legacy task accounting needs a user renewal to migrate it'
    if iteration.get('pending_run'):
        return 'An interrupted verification reservation needs process inspection and a user renewal'
    return None


def _diagnosed_blocker(config, iteration):
    """The bounds on diagnosed releases: a limit per failure, and a cap between user renewals."""
    seen = {}
    count = 0
    for record in iteration['renewals']:
        if not record.get('mode'):
            seen, count = {}, 0
        elif record['mode'] == 'diagnosed':
            count += 1
            if 'same_failure' in (record.get('stops') or {}) and record.get('fingerprint'):
                seen[record['fingerprint']] = seen.get(record['fingerprint'], 0) + 1
    fingerprint = iteration.get(_failure_key(iteration))
    allowed = same_failure_releases(config)
    if 'same_failure' in reached_stops(config, iteration) and fingerprint and seen.get(fingerprint, 0) >= allowed:
        return (f'This same failure was already released {seen[fingerprint]} time(s) after a diagnosis; the fixes '
                'did not hold. Report the diagnoses to the user')
    cap = autonomy(config)[1]
    if count >= cap:
        return f'{count} automatic releases since the last user renewal reached the cap; report to the user'
    return None


def _stop_help(root, config, queue, wait):
    """A budget stop names its continuation and the failing run, so the agent diagnoses before asking."""
    if not wait['reason'].startswith(STOP_PREFIXES):
        return wait
    state = read_state(root, wait['task_id'])
    blocker = _task_blocker(config, state) or _diagnosed_blocker(config, state['iteration'])
    user = autonomy(config)[0] != 'autonomous'
    return {**wait, 'repair': _repair_context(root, config, queue, wait['task_id']),
            'auto_renew': {'allowed': blocker is None, 'mode': 'user' if user else 'diagnosed',
                           'why': blocker or 'a diagnosed root cause may release this stop',
                           'command': None if user else
                           f"loop renew --task {wait['task_id']} --auto --decision <diagnosis.json>"}}


def _diagnosis(root, config, decision_path, task_ids):
    """An independent root-cause diagnosis, bound to a recorded run of the stopped work."""
    if not decision_path:
        raise PipelineError('A reached stop needs an independent diagnosis; pass --decision <diagnosis.json>')
    path = safe_path(root, decision_path, True)
    try:
        decision = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as exc:
        raise PipelineError(f'Diagnosis is not readable JSON: {exc}') from exc
    if not isinstance(decision, dict):
        raise PipelineError('Diagnosis must be a decision object')
    validate_decision(root, decision)
    evidence, consulted = decision.get('evidence'), decision.get('consulted')
    if (not isinstance(evidence, list) or not evidence or not isinstance(consulted, str) or not consulted.strip()
            or any(not isinstance(entry, str) or not entry.strip() for entry in evidence)):
        raise PipelineError('A diagnosis names its run evidence and the independent diagnostician it consulted')
    reports = [p for p in config['project']['report_root'].replace('\\', '/').split('/') if p not in ('', '.')]
    bound = False
    for entry in evidence:
        safe_path(root, entry, True)
        parts = [p for p in entry.replace('\\', '/').split('/') if p not in ('', '.')]
        if parts[:len(reports)] != reports or len(parts) < len(reports) + 2:
            continue
        summary = safe_path(root, '/'.join([*reports, parts[len(reports)], 'summary.json']))
        try:
            recorded = json.loads(summary.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            continue
        bound = bound or (isinstance(recorded, dict) and recorded.get('task_id') in task_ids)
    if not bound:
        raise PipelineError('Diagnosis evidence must include a file from a recorded run of this work, '
                            'such as its summary.json')
    return {'path': path.relative_to(root).as_posix(), 'sha256': hash_file(path)}, decision['choice'].strip()


def _auto_task_grant(root, config, queue, state, decision_path):
    """The loop's own task renewal: time after verified progress, anything else after a diagnosis."""
    blocker = _task_blocker(config, state)
    if blocker:
        raise PipelineError(blocker)
    iteration = state['iteration']
    stops, attempts_out, time_out = _task_needs(config, iteration)
    if not (stops or attempts_out or time_out):
        raise PipelineError('Nothing to renew: the task reached no budget stop')
    limits = config['iteration_limits']
    minutes = _minutes(limits.get('elapsed_minutes', 120)) if time_out else 0
    if not stops and not attempts_out:
        event = _task_progress(queue, iteration, state['task_id']) if queue else None
        if event:
            return _progress_record(root, minutes, 0, event)
    if not decision_path:
        raise PipelineError('A reached stop needs an independent diagnosis; pass --decision <diagnosis.json>')
    blocker = _diagnosed_blocker(config, iteration)
    if blocker:
        raise PipelineError(blocker)
    reference, choice = _diagnosis(root, config, decision_path, {state['task_id']})
    record = grant(root, 'Automatic after diagnosis: ' + choice, minutes,
                   min(limits.get('total_attempts', 5), 1000) if attempts_out else 0, stops or None)
    record.update(mode='diagnosed', decision=reference, stops=stops,
                  fingerprint=iteration.get(_failure_key(iteration)))
    validate_schema(root, 'renewal', record)
    return record


def _auto_queue_grant(root, config, queue, decision_path):
    limit = _queue_limit(queue)
    if limit == 'legacy':
        raise PipelineError('Legacy queue accounting needs a user renewal to migrate it')
    if limit is None:
        raise PipelineError('Nothing to renew: the queue reached no budget limit')
    record = _queue_progress_grant(root, config, queue, limit)
    if record:
        return record
    if not decision_path:
        raise PipelineError('No verified progress since the last grant; pass --decision <diagnosis.json>')
    count = _queue_diagnosed(queue)
    if count >= autonomy(config)[1]:
        raise PipelineError(f'{count} automatic queue grants since the last user renewal reached the cap; '
                            'report to the user')
    reference, choice = _diagnosis(root, config, decision_path, {item['task_id'] for item in queue['items']})
    minutes, attempts = _queue_amounts(queue, *_queue_out(queue))
    record = grant(root, 'Automatic after diagnosis: ' + choice, minutes, attempts)
    record.update(mode='diagnosed', decision=reference)
    validate_schema(root, 'renewal', record)
    return _append_queue_grant(root, queue, record)


def _renew_task_time(root, config, queue, name, state):
    """Enforce task limits; spent time renews by itself when the task moved forward since its last grant."""
    try:
        _enforce_iteration_limits(config, state)
        return state
    except BudgetLimit as exc:
        if not str(exc).startswith('iteration active-time limit') or _task_blocker(config, state):
            raise
        event = _task_progress(queue, state['iteration'], name)
        if event is None:
            raise
        with lock(root, f'task-{name}'):
            state = read_state(root, name)
            if task_remaining(config, state['iteration']) > 0:
                record = None
            else:
                record = _progress_record(root, _minutes(config['iteration_limits'].get('elapsed_minutes', 120)), 0, event)
                record['usage_before'] = {key: state['iteration'].get(key) for key in
                                          ('attempts', 'failed_attempts', 'active_seconds')}
                state['iteration']['renewals'].append(record)
                state['updated_utc'] = utc_now()
                write_state(root, state)
        if record:
            _event(queue, 'RENEW', name, reason=record['reason'], grant=record)
            _save(root, queue)
        _enforce_iteration_limits(config, state)
        return state


def _time_warnings(root, queue):
    warnings = time_warnings(queue['plan'], queue, 'Queue')
    # Diagnostics must not hide an existing lease during readiness repairs, even
    # while the configuration is structurally invalid. Execution still uses
    # normal project validation before each action.
    try:
        limits = load_config(root, kit=True)['iteration_limits']
        for item in queue['items']:
            state = read_state(root, item['task_id'])
            warnings.extend(time_warnings(limits, state['iteration'], f"Task {item['task_id']}"))
    except (PipelineError, ValueError, OSError, KeyError) as exc:
        warnings.append(f'Task time warnings unavailable: {exc}')
    return warnings


def _claim(root, queue, item, state, config, worker, action, agent, reason, alternatives):
    queue['steps'] += 1
    lease = {'token': uuid.uuid4().hex, 'worker': worker, 'task_id': state['task_id'],
             'action': action, 'agent': agent, 'identity': _identity(root, state, config), 'started_utc': utc_now(),
             # An unfinished agent action is offered again only to the session that received it.
             'session': os.environ.get('CLAUDE_CODE_SESSION_ID') or None}
    queue['lease'] = lease
    item['owner'] = None
    _event(queue, 'SELECT', state['task_id'], action=action, reason=reason,
           alternatives=alternatives, identity=lease['identity'], token=lease['token'])
    _save(root, queue)  # checkpoint BEFORE any machine or agent side effect
    return lease


def _close_lease(queue):
    lease = queue['lease']
    if queue.get('budget_version') == 1:
        duration = seconds_between(lease['started_utc'], utc_now())
        queue['active_seconds'] += duration
        _event(queue, 'LEASE_END', lease['task_id'], token=lease['token'], active_seconds=duration)
    queue['lease'] = None


def _repair_context(root, config, queue, task_id):
    """What REPAIR answers: the failed run's checks, or the review that asked for changes."""
    for event in reversed(queue['events']):
        if event['task_id'] != task_id:
            continue
        if event['kind'] == 'DECISION' and event.get('action') == 'REVIEW' and event.get('outcome') == 'changes_required':
            return {'review': {'outcome': event['outcome'], 'decision': event['decision']}}
        run = (event.get('outcome') or {}) if event['kind'] == 'EXECUTED' else {}
        if run.get('run_id'):
            if run.get('status') == 'PASS':
                return None
            cause = {'run_id': run['run_id'], 'status': run.get('status'), 'checks': []}
            try:
                summary = json.loads(safe_path(root, f"{config['project']['report_root']}/{run['run_id']}/summary.json",
                                               True).read_text(encoding='utf-8-sig'))
            except (PipelineError, OSError, ValueError) as exc:
                return {**cause, 'error': f'run summary unreadable: {exc}'}
            cause.update(profile=summary.get('profile'), checks=[
                {key: check.get(key) for key in ('id', 'status', 'reason', 'exit_code', 'log')}
                for check in summary.get('checks', []) if check.get('status') not in {'PASS', 'NOT_APPLICABLE'}])
            return cause
    return None


def _done_valid(root, task_id, trust):
    return (read_state(root, task_id)['status'] == 'DONE'
            and policy_check(root, task_id=task_id, trust_path=trust)['status'] == 'PASS')


def _completion_result(root, queue, trust):
    """One completion contract for both next and checkpoint replacement."""
    waits = []
    for item in queue['items']:
        name = item['task_id']
        state = read_state(root, name)
        if state['revision'] != item['revision'] or state['status'] != 'DONE':
            waits.append({'task_id': name, 'reason': 'Queued revision requires current DONE evidence and approvals'})
            continue
        checked = policy_check(root, task_id=name, trust_path=trust)
        if checked['status'] != 'PASS':
            waits.append({'task_id': name, 'reason': '; '.join(checked['errors'])})
    if waits:
        return {'status': 'WAITING', 'tasks': waits}
    scope = queue['plan'].get('completion_gate', 'queue')
    gate = (policy_check(root, trust_path=trust, gate='merge') if scope == 'merge' else
            {'status': 'NOT_APPLICABLE', 'reason': 'Queue completion does not request merge readiness'})
    if scope == 'merge' and gate['status'] != 'PASS':
        return {'status': 'WAITING', 'completion_gate': scope, 'merge_gate': gate,
                'reason': 'Required merge readiness failed; resolve the reported blockers before starting another queue'}
    return {'status': 'COMPLETE', 'completion_gate': scope, 'merge_gate': gate}


def _commit_point(root, queue):
    """DONE work not yet offered for a commit, while no other queued task has touched the tree.

    The tree is shared, so a commit is clean only when every unfinished task has
    not begun implementing. Committing changes no evidence: base_ref is a pinned
    commit and the tree digest covers file contents, not history.
    """
    offered = {(name, event['revisions'][name]) for event in queue['events']
               if event['kind'] == 'COMMIT_POINT' for name in event['tasks']}
    done = []
    for item in queue['items']:
        name = item['task_id']
        state = read_state(root, name)
        if state['status'] == 'DONE':
            if (name, state['revision']) not in offered:
                done.append(state)
            continue
        touched = any(event['task_id'] == name and event['kind'] in {'DECISION', 'RECOVER'}
                      and event.get('action') in {'IMPLEMENT', 'REPAIR'} for event in queue['events'])
        if touched or item['cursor'] != 'IMPLEMENT' or state['status'] not in {'DRAFT', 'READY', 'IN_PROGRESS'}:
            return None
    if not done:
        return None
    return {'tasks': [state['task_id'] for state in done],
            'revisions': {state['task_id']: state['revision'] for state in done},
            'message': '\n'.join(f"{state['task_id']}: {state['title']}" for state in done),
            'instruction': ('Only DONE work from this queue is in the working tree. Do not stop to ask about it. '
                            'If a standing instruction or the project CLAUDE.md asks for a commit per task, check git '
                            'status, commit it now with this message, then continue. Otherwise do not commit; list this '
                            'message in the final report. A commit changes no task evidence.')}


def _dependency_valid(root, config, queue, task_id, trust, for_task=None):
    if _done_valid(root, task_id, trust):
        return True
    from .scopes import enabled, historical_completion, task_scope
    if not enabled(config):
        return False
    for item in queue['items']:
        phase = read_state(root, item['task_id'])
        scope = task_scope(root, config, phase)
        if (phase['status'] == 'DONE' or phase['revision'] != item['revision']
                or scope['level'] != 'phase' or task_id not in scope['members']):
            continue
        declared = next(entry['depends_on'] for entry in queue['plan']['tasks'] if entry['task_id'] == phase['task_id'])
        if not set(scope['members']) <= set(declared):
            continue
        if for_task and for_task not in [phase['task_id'], *scope['members']]:
            continue
        try:
            historical_completion(root, config, read_state(root, task_id), trust)
            return True  # scheduling only; completion still needs the current Phase
        except (PipelineError, OSError, ValueError, KeyError):
            return False
    return False


REISSUE = ('This action is still yours from before the interruption. Inspect the working tree, finish the scoped '
           'action, record a decision, run loop complete with this token, then loop next. If complete refuses '
           'because the state moved, run loop recover with this token and what you inspected, then loop next. '
           'Do not end the turn here.')
AGENT_FIX = 'Read the error, find and fix its cause in the project, then run loop next. Do not end the turn here.'
AGENT_FIRST = ('Work the waits owned by the agent first: follow the instruction of each, then run loop next. Waits '
               'owned by the user or a dependency stay for the final report. Do not end the turn here.')
HANDOFF = ('Nothing is left for the agent. Report every handoff entry to the user in one message, then end the '
           'turn; loop next continues after their answers.')


def _settle_task(root, name):
    """Settle an interrupted verification reservation under the task lock; None when none is pending."""
    config = load_config(root)
    with lock(root, f'task-{name}'):
        state = read_state(root, name)
        settlement = settle_interrupted(root, config, state)
        if settlement:
            state['updated_utc'] = utc_now()
            write_state(root, state)
    return settlement


def _hand_over(queue, name, action, what):
    """At the stall bound an agent-owned problem becomes the user's; True when it did."""
    stalls = _stalls(queue, name)
    if stalls < STALL_LIMIT:
        return False
    item = next(i for i in queue['items'] if i['task_id'] == name)
    item['waiting'] = f'{what} {stalls} times without progress; report to the user'
    item['owner'] = 'user'
    _event(queue, 'WAIT', name, action=action, reason=item['waiting'], owner='user')
    return True


def _resume_lease(root, queue):
    """An unfinished lease met by loop next: offer it again, settle it, or say who holds it.

    Returns the result to answer with, or None when the lease was settled and the loop goes on.
    """
    lease = queue['lease']
    name, token = lease['task_id'], lease['token']
    session = os.environ.get('CLAUDE_CODE_SESSION_ID') or None
    if lease['agent']:
        if session and lease.get('session') == session:
            return {'status': 'ACTION_REQUIRED', **lease, 'checkpoint': QUEUE, 'resumed': True, 'resume': True,
                    'instruction': REISSUE}
        return {'status': 'BUSY', 'token': token, 'task_id': name, 'action': lease['action'], 'resume': False,
                'reason': 'An agent action from another or an ended session is unfinished',
                'instruction': (f'Check that no other session is still working on {name}. Then run loop recover '
                                f'--token {token} --reason "<what you inspected>" and loop next; the action is '
                                'offered again.')}
    # advance holds the autopilot lock for a whole machine action, so this lease outlived its process.
    try:
        settlement = _settle_task(root, name)
    except PipelineError as exc:
        held = 'holds lock' in str(exc)
        return {'status': 'BUSY', 'token': token, 'task_id': name, 'action': lease['action'], 'resume': False,
                'reason': str(exc), 'instruction': (
                    f'Another process still holds {name}. Check running processes; when it has ended, run loop next.'
                    if held else 'The interrupted run cannot be settled by itself; report this reason to the user.')}
    _event(queue, 'RECOVER', name, token=token, action=lease['action'], auto=True, settlement=settlement,
           reason='Machine action was interrupted; settled and offered again')
    _close_lease(queue)
    _hand_over(queue, name, lease['action'], 'Machine action was interrupted')
    _save(root, queue)
    return None


def _approval_check(root, config, state, trust, phase):
    """Raise ApprovalRequired before a claim, so a missing human approval spends no step and caches nothing."""
    validate_approvals(root, config, state, _roles(config, state, 'design'), 'design', trust)
    if phase == 'review' and not (ordinary_work(config, state) and state['risk_tier'] != 'T0'):
        # Ordinary work carries the local review recorded at loop complete; the DONE transition checks it.
        validate_approvals(root, config, state, _roles(config, state, 'review'), 'review', trust,
                           code_snapshot(root, config), state['full_run'])


def _wait_result(root, config, queue, waits):
    shown = []
    for wait in waits:
        wait = _stop_help(root, config, queue, wait)
        auto = wait.get('auto_renew')
        if auto is not None:
            wait['owner'] = 'agent' if auto['allowed'] else 'user'
            wait['instruction'] = (f"Diagnose the failing run in repair, fix its cause, then run {auto['command']} "
                                   'and loop next.' if auto['allowed'] and auto['command'] else
                                   _user_help(wait['task_id']))
        elif wait.get('owner') is None:
            wait['owner'], wait['instruction'] = 'user', _user_help(wait['task_id'])
        shown.append(wait)
    resume = any(wait['owner'] == 'agent' for wait in shown)
    result = {'status': 'PAUSED_LIMIT' if all(w['budget_limit'] for w in shown) else 'WAITING', 'tasks': shown,
              'resume': resume}
    if not resume:
        result['handoff'] = [{'task_id': w['task_id'], 'reason': w['reason'], 'instruction': w['instruction']}
                             for w in shown]
    result['instruction'] = ' '.join(filter(None, [_wait_instruction(shown), AGENT_FIRST if resume else HANDOFF]))
    return result


def _final(result):
    """The end of a loop: COMPLETE, or every task DONE with something left that a person must settle."""
    if result['status'] == 'COMPLETE':
        return {**result, 'resume': False}
    handoff = [{'task_id': w['task_id'], 'reason': w['reason'],
                'instruction': 'Report this to the user; the task needs current DONE evidence and approvals.'}
               for w in result.get('tasks', [])]
    if result.get('merge_gate'):
        handoff.append({'task_id': None, 'reason': result['reason'],
                        'instruction': 'Report the merge readiness blockers to the user.'})
    return {**result, 'resume': False, 'handoff': handoff, 'instruction': HANDOFF}


def advance(root, worker='claude', trust=None):
    root = Path(root).resolve()
    if not worker.strip():
        raise PipelineError('Worker identity is required')
    with lock(root, 'autopilot'):
        queue = _load(root)
        try:
            safe_path(root, STOP_FILE).unlink(missing_ok=True)  # any loop next ends a pause
        except OSError:
            pass

        def respond(result):
            if 'resume' not in result:
                result = {**result, 'resume': result['status'] == 'ACTION_REQUIRED'}
            point = (None if result['status'] == 'BUSY' or result.get('scope') == 'workspace' or result.get('resumed')
                     else _commit_point(root, queue))
            if point:
                _event(queue, 'COMMIT_POINT', None, tasks=point['tasks'], revisions=point['revisions'])
                _save(root, queue)
                result = {**result, 'commit_point': point}
            return _write_marker(root, {**result, 'warnings': _time_warnings(root, queue)}, queue)
        if queue['lease']:
            answer = _resume_lease(root, queue)
            if answer:
                return respond(answer)
        approval_waits = {}
        while True:
            try:
                require_settled_checkout(root)
            except PipelineError as exc:
                _event(queue, 'WAITING', scope='workspace', reason=str(exc))
                _save(root, queue)
                return respond({'status': 'WAITING', 'scope': 'workspace', 'reason': str(exc), 'owner': 'agent',
                                'resume': True, 'instruction': (
                                    'A Git operation is unfinished. Finish it when it is work of this loop, '
                                    'otherwise report it to the user; then run loop next.')})
            if all(read_state(root, i['task_id'])['status'] == 'DONE' for i in queue['items']):
                result = _completion_result(root, queue, trust)
                if result['status'] != 'COMPLETE':
                    _event(queue, 'WAITING', result=result)
                    _save(root, queue)
                return respond(_final(result))
            config = load_config(root)
            limit = _queue_limit(queue)
            if limit:
                # Verified progress renews the spent budget; each grant moves its cutoff, so this ends.
                if _queue_progress_grant(root, config, queue, limit):
                    continue
                auto = _queue_auto(config, queue, limit)
                return respond({'status': 'PAUSED_LIMIT', 'reason': LIMIT_REASONS[limit], 'steps': queue['steps'],
                                'auto_renew': auto, 'resume': bool(auto['allowed']),
                                'instruction': _queue_instruction(auto)})
            from .implementation_groups import waits as implementation_waits
            group_waits = implementation_waits(root, config, queue, trust)
            waits = []
            progress = False
            for item in queue['items']:
                name = item['task_id']
                state = read_state(root, name)
                dependencies = next(t['depends_on'] for t in queue['plan']['tasks'] if t['task_id'] == name)
                try:
                    if name in approval_waits:
                        raise approval_waits[name]
                    if state['revision'] != item['revision']:
                        raise _Wait('Revision differs from authorized queue; scope must be reconciled explicitly',
                                    'user', f"Report the revised scope of {name} to the user. After their decision "
                                    f"run loop reconcile --task {name} --reason '<their words>' and loop next.")
                    if state['status'] == 'DONE':
                        if not _dependency_valid(root, config, queue, name, trust):
                            raise _Wait('DONE evidence/approval is no longer current; explicit task revision is '
                                        'required', 'user', f'Report to the user that {name} lost its current DONE '
                                        'evidence or approval. It continues after revise and loop reconcile.')
                        continue
                    if name in group_waits:
                        raise _Wait(group_waits[name], 'dependency',
                                    'Continues by itself once its implementation group allows it.')
                    unmet = [dep for dep in dependencies if not _dependency_valid(root, config, queue, dep, trust, name)]
                    if unmet:
                        raise _Wait('Waiting for dependencies: ' + ', '.join(unmet), 'dependency',
                                    'Continues by itself once its dependencies are DONE.')
                    if item['waiting']:
                        if item['waiting'].startswith(STOP_PREFIXES):
                            raise _Wait(item['waiting'], None, None)  # a budget stop names its owner in _stop_help
                        owner = item.get('owner') or 'agent'
                        raise _Wait(item['waiting'], owner, _user_help(name) if owner == 'user' else _agent_help(name))
                    if state['status'] == 'BLOCKED':
                        raise _Wait('Task is BLOCKED; resolve it through the normal engine gates', 'user',
                                    f'Report the blocker of {name} to the user. It continues after it is unblocked '
                                    'through the engine gates, then loop next.')
                    if state['iteration'].get('pending_run'):
                        # A verification reservation outlived its run with no lease left; settle it like one.
                        try:
                            settlement = _settle_task(root, name)
                        except PipelineError as exc:
                            if 'holds lock' in str(exc):
                                raise _Wait(f'Another process holds {name}: {exc}', 'agent',
                                            'Wait for that process to end, then run loop next.') from exc
                            raise _Wait(str(exc), 'user', 'The interrupted run cannot be settled by itself; '
                                        'report this reason to the user.') from exc
                        _event(queue, 'SETTLE', name, settlement=settlement)
                        _save(root, queue)
                        state = read_state(root, name)
                    action, agent = None, False
                    if state['status'] == 'DRAFT':
                        state = _renew_task_time(root, config, queue, name, state)
                        if not state['fingerprint']:
                            action, agent = 'PLAN', True
                        elif not state['baseline_run']:
                            action = 'Baseline'
                        else:
                            _approval_check(root, config, state, trust, 'design')
                            action = 'READY'
                    elif state['status'] == 'READY':
                        _approval_check(root, config, state, trust, 'design')
                        action = 'IN_PROGRESS'
                    elif state['status'] in {'IN_PROGRESS', 'VERIFYING'}:
                        _approval_check(root, config, state, trust, 'design')
                        checked = policy_check(root, task_id=name, trust_path=trust)
                        if checked['status'] != 'PASS':
                            raise PipelineError('; '.join(checked['errors']))
                        state = _renew_task_time(root, config, queue, name, state)
                        if item['cursor'] in {'IMPLEMENT', 'REPAIR'}:
                            action, agent = item['cursor'], True
                        elif item['cursor'] == 'FAST':
                            action = 'Fast'
                        elif state['status'] == 'IN_PROGRESS':
                            action = 'VERIFYING'
                        else:
                            from .scopes import completion_profile
                            action = completion_profile(root, config, state)
                    elif state['status'] == 'REVIEW':
                        # Never turn stale source/evidence into a successful review.
                        summary = validate_completion(root, config, state, state['full_run'], trust_path=trust)
                        digest = hash_file(safe_path(root, f"{config['project']['report_root']}/{state['full_run']}/summary.json", True))
                        if item['advisory'] != digest:
                            action, agent = 'REVIEW', True
                        else:
                            _approval_check(root, config, state, trust, 'review')
                            action = 'DONE'
                    if not action:
                        raise PipelineError('No valid next action')
                    if agent and action in {'IMPLEMENT', 'REPAIR'}:
                        from .implementation_groups import validate_action
                        validate_action(root, config, queue, name, trust)
                    alternatives = [f"{w['task_id']}: {w['reason']}" for w in waits]
                    alternatives += [other['task_id'] + ': later in authorized order' for other in queue['items'][queue['items'].index(item)+1:]]
                    lease = _claim(root, queue, item, state, config, worker, action, agent,
                                   'First dependency-ready task in authorized order; next action derived from STATE and evidence', alternatives)
                    if agent:
                        required = {'status': 'ACTION_REQUIRED', **lease, 'checkpoint': QUEUE, 'resume': True,
                                    'instruction': 'Perform the scoped action, record a decision, complete this token, then call loop next again. Do not end the turn here.'}
                        cause = _repair_context(root, config, queue, name) if action == 'REPAIR' else None
                        if cause:
                            required['repair'] = cause
                        return respond(required)
                    try:
                        if action in {'Baseline', 'Fast', 'Task', 'Phase', 'Full'}:
                            summary = run_profile(root, name, action, trust_path=trust)
                            if action == 'Baseline' and not read_state(root, name)['baseline_run']:
                                item['waiting'] = 'Baseline did not establish valid pre-change evidence'
                            elif action in {'Fast', 'Task', 'Phase', 'Full'}:
                                if summary['status'] != 'PASS':
                                    item['cursor'] = 'REPAIR'
                                elif action == 'Fast':
                                    item['cursor'] = 'FULL'
                                else:
                                    transition(root, name, 'REVIEW', trust_path=trust)
                                    item['advisory'] = None
                            outcome = {'run_id': summary['run_id'], 'status': summary['status']}
                        else:
                            transition(root, name, action, trust_path=trust)
                            outcome = {'transition': action}
                        _event(queue, 'EXECUTED', name, action=action, outcome=outcome,
                               identity=_identity(root, read_state(root, name), config))
                    except BudgetLimit as exc:
                        # Budget exhaustion is recomputed after renew, not cached as a wait to retry.
                        item['waiting'] = None
                        _event(queue, 'WAIT', name, action=action, reason=str(exc))
                    except ApprovalRequired as exc:
                        # A person must act. Caching it would demand a retry after they did, so it is recomputed.
                        approval_waits[name] = _Wait('Human approval required: ' + str(exc), 'user', APPROVAL_HELP)
                        _event(queue, 'WAIT', name, action=action, reason=str(approval_waits[name]), owner='user')
                    except PipelineError as exc:
                        if str(exc).startswith(STOP_PREFIXES):
                            # The runner raises the same-failure and external-retry stops as plain errors.
                            # They are budget stops: cached for renew, owned through _stop_help, never a stall.
                            item['waiting'], item['owner'] = str(exc), None
                            _event(queue, 'WAIT', name, action=action, reason=str(exc))
                        else:
                            # The agent can usually fix a machine failure; the third one in a row goes to the user.
                            stalls = _stalls(queue, name) + 1
                            owner = 'user' if stalls >= STALL_LIMIT else 'agent'
                            item['waiting'] = str(exc) if owner == 'agent' else (
                                f'{exc}; it repeated {stalls} times without progress, report to the user')
                            item['owner'] = owner
                            _event(queue, 'WAIT', name, action=action, reason=str(exc), owner=owner)
                    _close_lease(queue)
                    _save(root, queue)
                    progress = True
                    break
                except PipelineError as exc:
                    reason = str(exc)
                    if isinstance(exc, _Wait):
                        owner, instruction = exc.owner, exc.instruction
                    elif isinstance(exc, ApprovalRequired):
                        owner, instruction = 'user', APPROVAL_HELP
                        reason = 'Human approval required: ' + reason
                    elif isinstance(exc, BudgetLimit):
                        owner, instruction = None, None
                    else:
                        owner, instruction = 'agent', AGENT_FIX
                    waits.append({'task_id': name, 'reason': reason, 'budget_limit': isinstance(exc, BudgetLimit),
                                  'owner': owner, 'instruction': instruction})
            if progress:
                continue
            if waits:
                _event(queue, 'WAITING', reasons=waits)
                _save(root, queue)
                return respond(_wait_result(root, config, queue, waits))
            return respond(_final(_completion_result(root, queue, trust)))


def complete(root, token, outcome, decision, trust=None):
    root = Path(root).resolve()
    validate_decision(root, decision)
    with lock(root, 'autopilot'):
        queue = _load(root)
        lease = queue['lease']
        if not lease or lease['token'] != token or not lease['agent']:
            raise PipelineError('Stale, duplicate or non-agent action token')
        if outcome != 'blocked':
            require_settled_checkout(root)
        config = load_config(root)
        name = lease['task_id']
        state = read_state(root, name)
        item = next(i for i in queue['items'] if i['task_id'] == name)
        if state['revision'] != item['revision']:
            raise PipelineError('Task revision changed during action; recover explicitly')
        action = lease['action']
        if action != 'PLAN' and canonical_hash(state) != lease['identity']['state_hash']:
            raise PipelineError('Task state changed during action; recover explicitly')
        if action != 'PLAN' and source_fingerprint(root, config, state) != lease['identity']['fingerprint']:
            raise PipelineError('Task scope changed during action; recover explicitly')
        allowed = {'PLAN': {'prepared', 'blocked'}, 'IMPLEMENT': {'implemented', 'blocked'},
                   'REPAIR': {'implemented', 'blocked'}, 'REVIEW': {'reviewed', 'changes_required', 'blocked'}}
        if outcome not in allowed[action]:
            raise PipelineError('Outcome is not valid for this action')
        if outcome == 'blocked':
            item['waiting'], item['owner'] = decision['rationale'], 'user'
        elif action == 'PLAN':
            if state['status'] != 'DRAFT' or not state['fingerprint'] or state['fingerprint'] != source_fingerprint(root, config, state):
                raise PipelineError('PLAN completion requires an actually prepared DRAFT')
        elif action == 'REVIEW':
            if code_snapshot(root, config)['tree_digest'] != lease['identity']['tree_digest']:
                raise PipelineError('Review changed source; do not approve unverified changes')
            validate_completion(root, config, state, state['full_run'], trust_path=trust)
            if outcome == 'changes_required':
                transition(root, name, 'IN_PROGRESS', trust_path=trust)
                item['cursor'], item['advisory'] = 'REPAIR', None
            else:
                if ordinary_work(config, state) and state['risk_tier'] != 'T0':
                    record_review(root, name, decision)
                item['advisory'] = hash_file(safe_path(root, f"{config['project']['report_root']}/{state['full_run']}/summary.json", True))
        else:
            item['cursor'] = 'FAST'
        _event(queue, 'DECISION', name, action=action, outcome=outcome, decision=decision,
               before=lease['identity'], after=_identity(root, read_state(root, name), config),
               authority='agent advisory only; no human approval')
        _close_lease(queue)
        _save(root, queue)
        return _write_marker(root, {'status': 'CONTINUE', 'resume': True, 'instruction': (
            'Call loop next; this acknowledgement is not task completion. Do not end the turn here.')}, queue)


def recover(root, token, reason):
    """Release an inspected interrupted action. Its run is settled and loop next offers the action again."""
    if not reason.strip():
        raise PipelineError('Recovery requires inspection notes')
    root = Path(root).resolve()
    with lock(root, 'autopilot'):
        queue = _load(root)
        lease = queue['lease']
        if not lease or lease['token'] != token:
            raise PipelineError('Recovery token does not match unfinished action')
        name = lease['task_id']
        settlement = _settle_task(root, name)
        _event(queue, 'RECOVER', name, token=token, action=lease['action'], reason=reason, settlement=settlement)
        item = next(i for i in queue['items'] if i['task_id'] == name)
        item['waiting'], item['owner'] = None, None
        _close_lease(queue)
        handed = _hand_over(queue, name, lease['action'], 'Action was interrupted')
        _save(root, queue)
    return _write_marker(root, {'status': 'RECOVERED', 'budgets_reset': False, 'settlement': settlement,
                                'resume': not handed, 'instruction': (
                                    'Call loop next; the action is offered again. Do not end the turn here.'
                                    if not handed else 'Call loop next; it reports what to hand to the user.')},
                         queue)


def retry(root, task_id, reason):
    if not reason.strip():
        raise PipelineError('Retry requires evidence of the changed external condition')
    root = Path(root).resolve()
    with lock(root, 'autopilot'):
        queue = _load(root)
        if queue['lease']:
            raise PipelineError('Unfinished action must be completed or recovered first')
        item = next((i for i in queue['items'] if i['task_id'] == task_id), None)
        if item is None:
            raise PipelineError('Task is outside queue')
        if item.get('owner') == 'user' or _stalls(queue, task_id) >= STALL_LIMIT:
            raise PipelineError(f"{task_id} is waiting on the user; report to the user. After their answer run "
                                f"loop renew --task {task_id} --reason '<their words>'")
        item['waiting'], item['owner'] = None, None
        _event(queue, 'RETRY', task_id, reason=reason)
        _save(root, queue)
    return _write_marker(root, {'status': 'CONTINUE', 'budgets_reset': False, 'resume': True,
                                'instruction': 'Call loop next. Do not end the turn here.'}, queue)


def reconcile(root, task_id, reason):
    """Explicitly accept an authorized revised task in the existing queue."""
    if not reason.strip():
        raise PipelineError('Scope reconciliation needs the user-authorized change rationale')
    root = Path(root).resolve()
    with lock(root, 'autopilot'):
        queue = _load(root)
        if queue['lease']:
            raise PipelineError('Recover/complete the unfinished action before reconciling scope')
        item = next((i for i in queue['items'] if i['task_id'] == task_id), None)
        if item is None:
            raise PipelineError('Task is outside queue')
        state = read_state(root, task_id)
        if state['status'] != 'DRAFT' or state['revision'] <= item['revision']:
            raise PipelineError('Reconcile requires a new DRAFT revision created with revise')
        _event(queue, 'RECONCILE', task_id, reason=reason, previous_revision=item['revision'], revision=state['revision'])
        item.update(revision=state['revision'], cursor='IMPLEMENT', waiting=None, advisory=None, owner=None)
        _save(root, queue)
    return _write_marker(root, {'status': 'CONTINUE', 'budgets_reset': False, 'resume': True,
                                'instruction': 'Call loop next. Do not end the turn here.'}, queue)


def renew(root, *, task_id=None, queue_target=False, reason=None, extra_minutes=0, extra_attempts=0,
          auto=False, decision_path=None):
    """Add a bounded grant or release a failure stop the task reached.

    A user renewal carries the user's reason and amounts. An automatic renewal (auto)
    derives its amounts: from verified progress, or from an independent root-cause
    diagnosis bound to a recorded run. Neither is an approval, a scope change or a
    reset of usage; a failure count below its stop is kept.
    """
    root = Path(root).resolve()
    if bool(task_id) == bool(queue_target):
        raise PipelineError('Select exactly one renewal target: --queue or --task')
    if auto and (extra_minutes or extra_attempts):
        raise PipelineError('An automatic renewal derives its own amounts; omit --extra-minutes and --extra-attempts')
    if decision_path and not auto:
        raise PipelineError('--decision belongs to an automatic renewal; add --auto')
    if not auto and not (reason or '').strip():
        raise PipelineError('A user renewal needs the reason the user gave')
    config = load_config(root)
    if auto and autonomy(config)[0] != 'autonomous':
        raise PipelineError("autonomy.renewals is 'user'; only a user renewal with a reason continues")
    with lock(root, 'autopilot'):
        queue = _load(root) if safe_path(root, QUEUE).exists() else None
        if queue and queue['lease']:
            raise PipelineError('Complete or recover the unfinished lease before renew; inspect running processes')
        if queue_target:
            if queue is None:
                raise PipelineError('No queue exists to renew')
            if auto:
                record = _auto_queue_grant(root, config, queue, decision_path)
            else:
                record = grant(root, reason, extra_minutes, extra_attempts)
                record['usage_before'] = {key: queue.get(key) for key in ('steps', 'active_seconds')}
                record['migration'] = migrate_queue(queue)
                queue['renewals'].append(record)
                _event(queue, 'RENEW', reason=reason, grant=record)
                _save(root, queue)
            return _write_marker(root, {'status': 'RENEWED', 'target': 'queue', 'grant': record,
                                        'active_seconds': queue['active_seconds'], 'steps': queue['steps'],
                                        'remaining_limit': _limited(queue), 'budgets_reset': False, 'resume': True,
                                        'instruction': 'Call loop next. Do not end the turn here.'}, queue)
        with lock(root, f'task-{task_id}'):
            state = read_state(root, task_id)
            if auto:
                record = _auto_task_grant(root, config, queue, state, decision_path)
                released = record.get('released') or {}
            else:
                if state['status'] == 'DONE':
                    raise PipelineError('DONE work needs no new execution budget; revise authorized scope first')
                released = reached_stops(config, state['iteration'])
                item = next((i for i in queue['items'] if i['task_id'] == task_id), None) if queue else None
                stalls = _stalls(queue, task_id) if item else 0
                if item and (item.get('owner') == 'user' or stalls >= STALL_LIMIT):
                    # The user answered a question or looked at repeated stalls; record what they released.
                    if stalls:
                        released = {**released, 'stalls': stalls}
                    elif not (item['waiting'] or '').startswith(STOP_PREFIXES):
                        released = {**released, 'user_wait': 1}
                record = grant(root, reason, extra_minutes, extra_attempts, released)
            record['usage_before'] = {key: state['iteration'].get(key) for key in
                                      ('attempts', 'failed_attempts', 'active_seconds')}
            if not auto:
                record['migration'] = migrate_task(root, config, state)
                additions(root, state['iteration'])
                record['settlement'] = settle_interrupted(root, config, state)
            release_stops(state['iteration'], released)
            state['iteration']['renewals'].append(record)
            state['updated_utc'] = utc_now()
            write_state(root, state)
        if queue:
            # Audit the task grant in the queue history; a cached budget stop is cleared, any other wait kept.
            _event(queue, 'RENEW', task_id, reason=record['reason'], grant=record)
            for item in queue['items']:
                if item['task_id'] != task_id:
                    continue
                if (item['waiting'] or '').startswith(STOP_PREFIXES) or (not auto and item.get('owner') == 'user'):
                    item['waiting'], item['owner'] = None, None
            _save(root, queue)
        try:
            _enforce_iteration_limits(config, state)
            remaining_limit = None
        except PipelineError as exc:
            remaining_limit = str(exc)
        return _write_marker(root, {'status': 'RENEWED', 'target': task_id, 'grant': record,
                                    'iteration': state['iteration'], 'budgets_reset': False,
                                    'remaining_limit': remaining_limit, 'resume': True,
                                    'instruction': ('Resume with loop next; the fix must make the failing check pass. '
                                                    'Renew grants no approval and releases only a failure stop the '
                                                    'task reached or a wait the user answered. Do not end the turn '
                                                    'here.')}, queue)


def stop(root, reason):
    """Pause the automatic resume at the user's request. Queue and tasks are untouched; loop next resumes."""
    if not (reason or '').strip():
        raise PipelineError('loop stop needs the words the user used to ask for the pause')
    root = Path(root).resolve()
    safe_path(root, '.pipeline-locks').mkdir(exist_ok=True)
    atomic_json(safe_path(root, STOP_FILE), {'reason': reason, 'at': utc_now()})
    from . import worktrack
    worktrack.pause(root)  # a pause also covers a single task or a lean feature this session owes
    return _write_marker(root, {'status': 'STOPPED', 'resume': False, 'reason': reason,
                                'instruction': f'Paused by the user: {reason}. loop next resumes.'})
