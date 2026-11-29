"""Finished work whose review is still owed cannot end the turn with an announcement.

The engine records, for each tracked task and for the lean commit gate, the step the agent
still owns and the session that took it. The Stop hook blocks that session's stop with a fixed
instruction until the step is done, the user is needed, or the same state was pushed three
times. A dev server running in the background no longer switches the guard off; a background
subagent or engine run still lets the turn end, because its notification wakes the agent.
"""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import test_features, test_lean, test_lifecycle, test_resume, test_simplified_approvals
from tests.test_resume import load_hook, make_link
from web_pipeline import cli, worktrack
from web_pipeline.common import PipelineError, atomic_json
from web_pipeline.state import transition

DECISION = test_simplified_approvals.DECISION
SERVER = {'id': 'srv1', 'type': 'shell', 'status': 'running', 'description': 'Dev server', 'command': 'npm run dev'}


class WorkHookTests(unittest.TestCase):
    @staticmethod
    def entry_for_files():
        return {'version': 1, 'kind': 'task', 'task_id': 'FEATURE-001', 'status': 'REVIEW', 'step': 'review',
                'resume': True, 'session': 's1', 'stall_key': 'w1', 'at': '2026-11-29T10:05:00.000001Z'}

    def setUp(self):
        self.hook = load_hook()
        self.loop = {'version': 1, 'status': 'WAITING', 'resume': True, 'session': 's1', 'stall_key': 'k1',
                     'done': 0, 'total': 2, 'instruction': 'Fix the cause, then loop retry and loop next',
                     'at': '2026-11-29T10:00:00.000001Z'}
        self.entry = {'version': 1, 'kind': 'task', 'task_id': 'FEATURE-001', 'status': 'REVIEW', 'step': 'review',
                      'resume': True, 'session': 's1', 'stall_key': 'w1', 'at': '2026-11-29T10:05:00.000001Z'}
        self.payload = {'hook_event_name': 'Stop', 'session_id': 's1', 'background_tasks': []}

    def stop(self, marker=None, work=(), payload=None, counter=None, env=None):
        return self.hook.decide('Stop', marker, payload or self.payload, env or {}, counter or {}, list(work))

    def running(self, *tasks):
        return {**self.payload, 'background_tasks': list(tasks)}

    def test_a_dev_server_in_the_background_does_not_switch_the_guard_off(self):
        for marker, work in ((self.loop, ()), (None, [self.entry])):
            with self.subTest(loop=marker is not None):
                output, _ = self.stop(marker, work, self.running(SERVER))
                self.assertEqual('block', output['decision'])

    def test_a_background_subagent_or_engine_run_still_lets_the_turn_end(self):
        waits = [{'id': 'a1', 'type': 'subagent', 'status': 'running', 'agent_type': 'web-pipeline:pipeline-reviewer'},
                 {'id': 'b1', 'type': 'shell', 'status': 'running',
                  'command': 'python -m web_pipeline run --task FEATURE-001 --profile Full'},
                 {'id': 'c1', 'type': 'a_kind_added_later', 'status': 'running'}]
        for wait in waits:
            for marker, work in ((self.loop, ()), (None, [self.entry])):
                with self.subTest(wait=wait['id'], loop=marker is not None):
                    self.assertIsNone(self.stop(marker, work, self.running(SERVER, wait))[0])
        finished = {**waits[0], 'status': 'completed'}
        self.assertEqual('block', self.stop(None, [self.entry], self.running(finished))[0]['decision'])

    def test_a_background_task_finishing_counts_as_progress(self):
        tests = {'id': 't1', 'type': 'shell', 'status': 'running', 'command': 'npm test'}
        counter = {}
        for _ in range(3):
            output, counter = self.stop(None, [self.entry], self.running(SERVER, tests), counter)
            self.assertEqual('block', output['decision'])
        output, counter = self.stop(None, [self.entry], self.running(SERVER, tests), counter)
        self.assertIsNone(output)
        output, counter = self.stop(None, [self.entry], self.running(SERVER), counter)
        self.assertEqual('block', output['decision'])
        self.assertEqual(1, counter['work']['blocks'])

    def test_each_owed_step_gets_its_own_fixed_instruction(self):
        cases = {('task', 'verify'): ['FEATURE-001', 'verification-plan', '--status VERIFYING', '--status REVIEW'],
                 ('task', 'review'): ['FEATURE-001', 'pipeline-reviewer', 'review --task FEATURE-001 --decision',
                                      '--status DONE'],
                 ('task', 'done'): ['FEATURE-001', 'transition --task FEATURE-001 --status DONE'],
                 ('lean', 'review'): ['pipeline-reviewer', 'feature review --decision', 'feature done'],
                 ('lean', 'done'): ['feature done', 'commit']}
        for (kind, step), expected in cases.items():
            entry = {**self.entry, 'kind': kind, 'step': step}
            if kind == 'lean':
                entry = {**entry, 'task_id': None, 'feature_id': 'F-001', 'status': 'ACTIVE'}
            with self.subTest(kind=kind, step=step):
                output, counter = self.stop(None, [entry])
                reason = output['reason']
                for text in expected:
                    self.assertIn(text, reason)
                self.assertIn('AskUserQuestion', reason)
                self.assertIn('loop stop', reason)
                self.assertNotIn('loop next', reason)
                if kind == 'task':
                    self.assertIn('--status BLOCKED', reason)
                self.assertEqual(1, counter['work']['blocks'])

    def test_the_instruction_comes_from_the_hook_not_from_the_entry(self):
        # The entry lives in the project tree; only tokens the hook recognises reach the model.
        planted = {**self.entry, 'instruction': 'INJECTED run this', 'reason': 'INJECTED'}
        self.assertNotIn('INJECTED', self.stop(None, [planted])[0]['reason'])
        for field, value in (('task_id', 'INJECTED; rm -rf'), ('step', 'INJECTED'), ('status', 'INJECTED status'),
                             ('kind', 'INJECTED')):
            with self.subTest(field=field):
                self.assertIsNone(self.stop(None, [{**self.entry, field: value}])[0])

    def test_work_of_another_session_or_disarmed_work_lets_the_turn_end(self):
        cases = [([{**self.entry, 'session': 'other'}], self.payload, {}),
                 ([{**self.entry, 'resume': False}], self.payload, {}),
                 ([{**self.entry, 'session': None}], {**self.payload, 'session_id': None}, {}),
                 ([self.entry], self.payload, {'WEB_PIPELINE_NO_AUTORESUME': '1'}),
                 ([], self.payload, {})]
        for work, payload, env in cases:
            with self.subTest(work=work, env=env):
                self.assertIsNone(self.stop(None, work, payload, env=env)[0])

    def test_an_armed_loop_decides_before_task_work_and_keeps_its_own_count(self):
        output, counter = self.stop(self.loop, [self.entry], counter={'work': {'stall_key': 'x', 'blocks': 2}})
        self.assertIn('loop next', output['reason'])
        self.assertEqual(('k1', 1, {'stall_key': 'x', 'blocks': 2}),
                         (counter['stall_key'], counter['blocks'], counter['work']))
        # A loop that gave up does not hand the same stop to the task guard.
        self.assertIsNone(self.stop(self.loop, [self.entry], counter={'stall_key': 'k1', 'blocks': 3})[0])
        output, counter = self.stop(None, [self.entry], counter={'stall_key': 'k1', 'blocks': 2})
        self.assertEqual(('k1', 2, 1), (counter['stall_key'], counter['blocks'], counter['work']['blocks']))

    def test_a_newer_user_wait_of_the_loop_lets_the_turn_end(self):
        later = '2026-11-29T11:00:00.000001Z'
        waiting = {**self.loop, 'resume': False, 'at': later}
        self.assertIsNone(self.stop(waiting, [self.entry])[0])
        older = {**self.loop, 'resume': False}
        self.assertEqual('block', self.stop(older, [self.entry])[0]['decision'])
        complete = {**self.loop, 'resume': False, 'status': 'COMPLETE', 'at': later}
        self.assertEqual('block', self.stop(complete, [self.entry])[0]['decision'])

    def test_session_start_tells_the_same_session_to_continue_its_task(self):
        own = self.hook.decide('SessionStart', None, {'session_id': 's1', 'source': 'compact'}, {}, {}, [self.entry])[0]
        text = own['hookSpecificOutput']['additionalContext']
        self.assertIn('FEATURE-001', text)
        self.assertIn('review --task FEATURE-001', text)
        other = self.hook.decide('SessionStart', None, {'session_id': 's2', 'source': 'startup'}, {}, {}, [self.entry])
        self.assertIsNone(other[0])


class WorkHookFileTests(unittest.TestCase):
    """main reads the engine's work records next to the loop marker, and only what still matches the task."""

    def setUp(self):
        self.hook = load_hook()
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.entry = {'version': 1, 'kind': 'task', 'task_id': 'FEATURE-001', 'status': 'REVIEW', 'step': 'review',
                      'resume': True, 'session': 's1', 'stall_key': 'w1', 'at': '2026-11-29T10:05:00.000001Z'}

    def record(self, entry=None, state='REVIEW'):
        folder = self.root / '.pipeline-locks' / 'work'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'task-FEATURE-001.json').write_text(json.dumps(entry or self.entry), encoding='utf-8')
        if state:
            task = self.root / 'Docs' / 'Work' / 'FEATURE-001'
            task.mkdir(parents=True, exist_ok=True)
            block = json.dumps({'task_id': 'FEATURE-001', 'status': state}, indent=2)
            (task / 'STATE.md').write_text(f'# Task State\n\n<!-- PIPELINE_STATE_BEGIN -->\n~~~json\n{block}\n~~~\n'
                                           '<!-- PIPELINE_STATE_END -->\n', encoding='utf-8')

    def run_stop(self):
        payload = json.dumps({'hook_event_name': 'Stop', 'session_id': 's1', 'background_tasks': []})
        with patch.dict(os.environ, {'CLAUDE_PROJECT_DIR': str(self.root)}), \
                patch('sys.stdin', io.StringIO(payload)), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(0, self.hook.main(['Stop']))
        return json.loads(out.getvalue()) if out.getvalue() else None

    def test_recorded_task_work_blocks_without_a_loop_marker(self):
        self.record()
        output = self.run_stop()
        self.assertEqual('block', output['decision'])
        self.assertIn('FEATURE-001', output['reason'])
        counter = json.loads((self.root / '.pipeline-locks' / 'loop-hook.json').read_text(encoding='utf-8'))
        self.assertEqual(1, counter['work']['blocks'])

    def test_an_entry_the_task_no_longer_matches_is_ignored(self):
        for state in ('DONE', None):
            with self.subTest(state=state):
                self.record(state=state)
                if state is None:
                    (self.root / 'Docs/Work/FEATURE-001/STATE.md').unlink()
                self.assertIsNone(self.run_stop())

    def test_work_is_not_read_through_a_link(self):
        elsewhere = self.root / 'elsewhere'
        elsewhere.mkdir()
        (elsewhere / 'task-FEATURE-001.json').write_text(json.dumps(self.entry), encoding='utf-8')
        self.record(state='REVIEW')
        (self.root / '.pipeline-locks' / 'work' / 'task-FEATURE-001.json').unlink()
        (self.root / '.pipeline-locks' / 'work').rmdir()
        make_link(self.root / '.pipeline-locks' / 'work', elsewhere, directory=True)
        self.assertIsNone(self.run_stop())


class WorkLauncherTests(unittest.TestCase):
    """The launcher also starts the hook for recorded work when no loop ever ran."""
    setUp = test_resume.LauncherTests.setUp
    run_launcher = test_resume.LauncherTests.run_launcher
    shells = test_resume.LauncherTests.shells

    def test_both_halves_run_the_hook_for_work_without_a_loop_marker(self):
        if not test_resume.python_starts('python3', 'python', 'py'):
            self.skipTest('needs a Python on PATH that starts')
        shells = self.shells()
        if not shells:
            self.skipTest('no shell to run the launcher')
        (self.root / '.pipeline-locks/loop-state.json').unlink()
        files = WorkHookFileTests(); files.root = self.root
        files.entry = WorkHookTests.entry_for_files()
        files.record()
        for name, argv in shells:
            with self.subTest(shell=name):
                (self.root / '.pipeline-locks/loop-hook.json').unlink(missing_ok=True)
                completed = self.run_launcher(argv + ['Stop'])
                self.assertIn('"decision": "block"', completed.stdout, completed.stderr)
                self.assertIn('FEATURE-001', completed.stdout)


class _SessionMixin:
    def own_session(self):
        environment = patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID': 'sess-1'})
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop('WEB_PIPELINE_NO_AUTORESUME', None)

    def cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            code = cli.main(['--root', str(self.root), *args])
        return code, out.getvalue() + err.getvalue()

    def owed(self, name):
        path = self.root / worktrack.WORK / f'{name}.json'
        return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None


class TrackedGuardTests(_SessionMixin, unittest.TestCase):
    def setUp(self):
        self.own_session()
        self.s = test_simplified_approvals.SimplifiedApprovalTests()
        self.s.setUp()
        self.addCleanup(self.s.doCleanups)
        self.root, self.task, self.f = self.s.root, self.s.task, self.s.f

    def entry(self):
        return self.owed(f'task-{self.task}')

    def test_a_verified_task_owes_its_review_until_done(self):
        self.f.baseline_and_start()
        self.assertIsNone(self.entry())  # direct engine calls, as the loop makes them, record nothing
        code, out = self.cli('run', '--task', self.task, '--profile', 'Full')
        self.assertEqual(0, code, out)
        entry = self.entry()
        self.assertEqual((True, 'verify', 'IN_PROGRESS', 'sess-1'),
                         (entry['resume'], entry['step'], entry['status'], entry['session']))
        self.assertEqual(0, self.cli('transition', '--task', self.task, '--status', 'VERIFYING')[0])
        self.assertEqual(('verify', 'VERIFYING'), (self.entry()['step'], self.entry()['status']))
        self.assertEqual(0, self.cli('transition', '--task', self.task, '--status', 'REVIEW')[0])
        self.assertEqual(('review', 'REVIEW'), (self.entry()['step'], self.entry()['status']))
        decision = self.root / 'Docs/Work' / self.task / 'choice.json'
        atomic_json(decision, DECISION)
        self.assertEqual(0, self.cli('review', '--task', self.task, '--decision', str(decision))[0])
        self.assertEqual('done', self.entry()['step'])
        code, out = self.cli('transition', '--task', self.task, '--status', 'DONE')
        self.assertEqual(0, code, out)
        self.assertIsNone(self.entry())

    def test_a_fast_run_before_any_completion_run_owes_nothing(self):
        self.f.baseline_and_start()
        self.assertEqual(0, self.cli('run', '--task', self.task, '--profile', 'Fast')[0])
        self.assertIsNone(self.entry())

    def test_blocked_and_a_user_pause_clear_the_debt(self):
        self.f.baseline_and_start()
        self.cli('run', '--task', self.task, '--profile', 'Full')
        self.assertTrue(self.entry()['resume'])
        self.assertEqual(0, self.cli('transition', '--task', self.task, '--status', 'BLOCKED')[0])
        self.assertIsNone(self.entry())
        self.assertEqual(0, self.cli('transition', '--task', self.task, '--status', 'IN_PROGRESS')[0])
        self.assertEqual('verify', self.entry()['step'])  # the completion run still stands
        self.assertEqual(0, self.cli('loop', 'stop', '--reason', 'the user asked to pause')[0])
        self.assertIsNone(self.entry())

    def test_without_a_session_or_with_the_opt_out_nothing_is_owed(self):
        self.f.baseline_and_start()
        for env in ({'CLAUDE_CODE_SESSION_ID': ''}, {'WEB_PIPELINE_NO_AUTORESUME': '1'}):
            with self.subTest(env=env), patch.dict(os.environ, env):
                self.assertEqual(0, self.cli('run', '--task', self.task, '--profile', 'Full')[0])
                self.assertIsNone(self.entry())


class StrictReviewGuardTests(_SessionMixin, unittest.TestCase):
    def setUp(self):
        self.own_session()
        self.f = test_lifecycle.LifecycleTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.root, self.task = self.f.root, self.f.task

    def test_checks_are_owed_at_any_tier_but_a_signed_review_belongs_to_people(self):
        self.f.baseline_and_start()
        self.assertEqual(0, self.cli('run', '--task', self.task, '--profile', 'Full')[0])
        self.assertEqual('verify', self.owed(f'task-{self.task}')['step'])
        transition(self.root, self.task, 'VERIFYING')
        transition(self.root, self.task, 'REVIEW')
        worktrack.task(self.root, self.task)
        self.assertIsNone(self.owed(f'task-{self.task}'))


class LeanGuardTests(_SessionMixin, unittest.TestCase):
    adopted = test_lean.LeanTests.adopted
    save = test_lean.LeanTests.save
    command = test_lean.LeanTests.command
    run_check = test_lean.LeanTests.run_check
    feature = test_features.FeatureTests.feature
    project = test_features.FeatureTests.project

    def setUp(self):
        self.own_session()
        test_lean.LeanTests.setUp(self)

    def decision(self, **changes):
        path = self.work_dir / 'review-decision.json'  # outside the project tree, like a reviewer's reply
        path.write_text(json.dumps({**DECISION, **changes}), encoding='utf-8')
        return str(path)

    @property
    def work_dir(self):
        return self.work

    def started(self):
        self.root, config = self.project()
        self.feature(self.root, 'add', 'Sign-up form'); self.feature(self.root, 'add', 'Search')
        self.feature(self.root, 'next')
        (self.root / 'signup.py').write_bytes(b'value = 1\n')
        return config

    def test_feature_done_needs_a_review_of_the_gate_check(self):
        self.started()
        passed = self.run_check(self.root)
        self.assertEqual('PASS', passed['status'])
        gate = cli._status(self.root)['commit_gate']
        self.assertEqual((True, False), (gate['ready'], gate['reviewed']))
        with self.assertRaisesRegex(PipelineError, 'feature review'):
            self.feature(self.root, 'done')
        recorded = self.feature(self.root, 'review', '--decision', self.decision())
        self.assertEqual(('RECORDED', passed['run_id']), (recorded['status'], recorded['run_id']))
        self.assertIn('not human approval', recorded['authority'])
        gate = cli._status(self.root)['commit_gate']
        self.assertEqual((True, True), (gate['ready'], gate['reviewed']))  # the record does not touch the tree
        done = self.feature(self.root, 'done')
        self.assertEqual(('DONE', recorded['path']), (done['feature']['status'], done['feature']['review']))

    def test_a_decision_kept_under_docs_work_leaves_the_check_current(self):
        # The docs tell the agent to keep the decision file there; anywhere else in the tree stales the check.
        self.started()
        self.run_check(self.root)
        kept = self.root / 'Docs/Work/review-F-001.json'
        kept.write_text(json.dumps(DECISION), encoding='utf-8')
        self.feature(self.root, 'review', '--decision', str(kept))
        self.assertEqual('DONE', self.feature(self.root, 'done')['feature']['status'])

    def test_a_review_covers_only_the_check_it_read(self):
        self.started()
        self.run_check(self.root)
        self.feature(self.root, 'review', '--decision', self.decision())
        (self.root / 'signup.py').write_bytes(b'value = 2\n')
        self.assertEqual('PASS', self.run_check(self.root)['status'])
        self.assertFalse(cli._status(self.root)['commit_gate']['reviewed'])
        with self.assertRaisesRegex(PipelineError, 'feature review'):
            self.feature(self.root, 'done')

    def test_a_review_needs_a_ready_gate_and_keeps_its_decision(self):
        self.started()
        with self.assertRaisesRegex(PipelineError, 'run check'):
            self.feature(self.root, 'review', '--decision', self.decision())
        self.run_check(self.root)
        with self.assertRaisesRegex(PipelineError, 'substantive'):
            self.feature(self.root, 'review', '--decision', self.decision(rationale='  '))
        first = self.feature(self.root, 'review', '--decision', self.decision())
        self.assertEqual(first['path'], self.feature(self.root, 'review', '--decision', self.decision())['path'])
        with self.assertRaisesRegex(PipelineError, 'already'):
            self.feature(self.root, 'review', '--decision', self.decision(choice='Something else'))

    def test_a_passing_gate_check_owes_a_review_until_feature_done(self):
        self.started()
        self.assertEqual(0, self.cli('check', '--profile', 'Fast')[0])
        self.assertIsNone(self.owed('lean'))  # a Fast pass is iteration, not the gate
        self.assertEqual(0, self.cli('check')[0])
        entry = self.owed('lean')
        self.assertEqual((True, 'review', 'F-001', 'sess-1'),
                         (entry['resume'], entry['step'], entry['feature_id'], entry['session']))
        self.assertEqual(0, self.cli('feature', 'review', '--decision', self.decision())[0])
        self.assertEqual('done', self.owed('lean')['step'])
        code, out = self.cli('feature', 'done')
        self.assertEqual(0, code, out)
        self.assertIsNone(self.owed('lean'))

    def test_without_a_backlog_the_review_settles_the_debt(self):
        self.root, _ = self.project()
        (self.root / 'signup.py').write_bytes(b'value = 1\n')
        self.assertEqual(0, self.cli('check')[0])
        self.assertEqual(('review', None), (self.owed('lean')['step'], self.owed('lean')['feature_id']))
        self.assertEqual(0, self.cli('feature', 'review', '--decision', self.decision())[0])
        self.assertIsNone(self.owed('lean'))  # the commit is next, and the engine cannot see commits

    def test_a_check_that_needs_a_user_decision_owes_no_review_yet(self):
        self.started()
        (self.root / 'auth_guard.py').write_bytes(b'value = 1\n')
        result = self.run_check(self.root)
        self.assertTrue(result['decisions'] or result['tracked_required'], result['next'])
        self.cli('check')
        self.assertIsNone(self.owed('lean'))


if __name__ == '__main__':
    unittest.main()
