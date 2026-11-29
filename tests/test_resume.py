"""Never-stop loop: the loop resumes by itself and stops only when a human is needed.

Every wait names an owner. Agent-owned waits are bounded; at the bound they become
user-owned, and the loop stops with a handoff instead of a dead end. Approvals stay human.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import test_autopilot
from web_pipeline import autopilot, cli, runner
from web_pipeline.common import PipelineError, read_state

HOOK = Path(__file__).resolve().parents[1] / 'hooks' / 'loop_hook.py'


def load_hook():
    spec = importlib.util.spec_from_file_location('web_pipeline_loop_hook', HOOK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ResumeTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        for key in ('CLAUDE_CODE_SESSION_ID', 'WEB_PIPELINE_NO_AUTORESUME'):
            os.environ.pop(key, None)
        self.f = test_autopilot.AutopilotTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.root, self.task = self.f.root, self.f.f.task

    def queue(self):
        return json.loads((self.root / autopilot.QUEUE).read_text(encoding='utf-8'))

    def marker(self):
        return json.loads((self.root / autopilot.MARKER).read_text(encoding='utf-8'))

    def crash(self):
        # A runner killed after its budget reservation and before any check ran. The command map
        # is also read by evidence validation, so only the call after the reservation dies.
        real = runner._command_map

        def die_after_reservation(config):
            if read_state(self.root, self.task)['iteration'].get('pending_run'):
                raise KeyboardInterrupt
            return real(config)
        with patch('web_pipeline.runner._command_map', side_effect=die_after_reservation):
            with self.assertRaises(KeyboardInterrupt):
                self.f.next()

    def sign_current_review(self):
        state = read_state(self.root, self.task)
        summary = json.loads((self.root / 'Reports/Pipeline' / state['full_run'] / 'summary.json').read_text())
        self.f.f.sign_review(summary)  # ephemeral fixture key, never a real approval

    def test_machine_crash_is_settled_and_rerun_by_loop_next(self):
        self.f.begin()
        self.f.complete(self.f.next())
        self.crash()
        self.assertEqual('Fast', self.queue()['lease']['action'])
        self.assertIsNotNone(read_state(self.root, self.task)['iteration']['pending_run'])
        self.assertEqual('REVIEW', self.f.next()['action'])
        recovered = [e for e in self.queue()['events'] if e['kind'] == 'RECOVER']
        self.assertEqual(1, len(recovered))
        self.assertTrue(recovered[0]['auto'])
        self.assertEqual('Fast', recovered[0]['action'])
        self.assertEqual('unknown_nonpass_conservative_time', recovered[0]['settlement']['method'])
        self.assertIsNone(read_state(self.root, self.task)['iteration']['pending_run'])

    def test_third_crash_hands_the_task_to_the_user(self):
        self.f.begin()
        self.f.complete(self.f.next())
        for _ in range(3):
            self.crash()
        waiting = self.f.next()
        self.assertEqual('WAITING', waiting['status'])
        self.assertFalse(waiting['resume'])
        self.assertEqual('user', waiting['tasks'][0]['owner'])
        self.assertEqual([self.task], [entry['task_id'] for entry in waiting['handoff']])
        self.assertTrue(waiting['handoff'][0]['instruction'])
        with self.assertRaisesRegex(PipelineError, 'report to the user'):
            autopilot.retry(self.root, self.task, 'Agent wants one more attempt')
        renewed = autopilot.renew(self.root, task_id=self.task, reason='User inspected the crashes and asked to resume')
        self.assertIn('stalls', renewed['grant']['released'])
        self.assertEqual('REVIEW', self.f.next()['action'])

    def test_missing_approval_waits_for_the_user_without_spending_steps(self):
        self.f.begin()
        self.f.complete(self.f.next())
        self.f.complete(self.f.next(), 'reviewed')
        steps = self.queue()['steps']
        for _ in range(2):
            waiting = self.f.next()
            self.assertEqual('WAITING', waiting['status'])
            self.assertFalse(waiting['resume'])
            self.assertEqual('user', waiting['tasks'][0]['owner'])
            self.assertIn('approval', waiting['tasks'][0]['reason'])
        self.assertEqual(steps, self.queue()['steps'])
        self.assertIsNone(self.queue()['items'][0]['waiting'])
        self.sign_current_review()
        self.assertEqual('COMPLETE', self.f.next()['status'])  # no retry needed after the approval

    def test_agent_lease_is_reissued_to_its_session_and_busy_for_another(self):
        os.environ['CLAUDE_CODE_SESSION_ID'] = 'session-a'
        self.f.begin()
        ticket = self.f.next()
        self.assertEqual('IMPLEMENT', ticket['action'])
        steps = self.queue()['steps']
        again = self.f.next()
        self.assertEqual(('ACTION_REQUIRED', ticket['token'], True, True),
                         (again['status'], again['token'], again['resumed'], again['resume']))
        os.environ['CLAUDE_CODE_SESSION_ID'] = 'session-b'
        busy = self.f.next()
        self.assertEqual(('BUSY', ticket['token'], False), (busy['status'], busy['token'], busy['resume']))
        self.assertIn('loop recover', busy['instruction'])
        self.assertEqual(steps, self.queue()['steps'])
        os.environ['CLAUDE_CODE_SESSION_ID'] = 'session-a'
        self.f.complete(ticket)
        self.assertEqual('REVIEW', self.f.next()['action'])

    def test_recover_settles_and_continues_without_retry(self):
        self.f.begin()
        ticket = self.f.next()
        recovered = autopilot.recover(self.root, ticket['token'], 'Session ended mid-action; tree inspected')
        self.assertEqual('RECOVERED', recovered['status'])
        self.assertIn('loop next', recovered['instruction'])
        self.assertEqual('IMPLEMENT', self.f.next()['action'])

    def test_machine_error_is_agent_owned_until_its_third_occurrence(self):
        self.f.begin()
        self.f.complete(self.f.next())
        with patch('web_pipeline.autopilot.run_profile', side_effect=PipelineError('Injected checker crash')):
            for attempt in range(2):
                waiting = self.f.next()
                self.assertEqual('WAITING', waiting['status'])
                self.assertTrue(waiting['resume'])
                wait = waiting['tasks'][0]
                self.assertEqual('agent', wait['owner'])
                self.assertIn('Injected checker crash', wait['reason'])
                self.assertIn('loop retry', wait['instruction'])
                autopilot.retry(self.root, self.task, f'Fixed the injected cause, attempt {attempt}')
            waiting = self.f.next()
        self.assertEqual('user', waiting['tasks'][0]['owner'])
        self.assertFalse(waiting['resume'])
        with self.assertRaisesRegex(PipelineError, 'report to the user'):
            autopilot.retry(self.root, self.task, 'One more attempt')
        autopilot.renew(self.root, task_id=self.task, reason='User fixed the checker and asked to resume')
        self.assertEqual('REVIEW', self.f.next()['action'])

    def test_repeated_next_on_a_cached_wait_is_not_a_new_stall(self):
        self.f.begin()
        self.f.complete(self.f.next())
        with patch('web_pipeline.autopilot.run_profile', side_effect=PipelineError('Injected checker crash')):
            for _ in range(4):
                waiting = self.f.next()
        self.assertEqual('agent', waiting['tasks'][0]['owner'])
        autopilot.retry(self.root, self.task, 'Fixed the injected cause')

    def test_blocked_question_belongs_to_the_user(self):
        self.f.begin()
        ticket = self.f.next()
        self.f.complete(ticket, 'blocked', {**test_autopilot.DECISION, 'rationale': 'Which currency should totals use?'})
        waiting = self.f.next()
        self.assertEqual('user', waiting['tasks'][0]['owner'])
        self.assertFalse(waiting['resume'])
        self.assertIn('currency', waiting['handoff'][0]['reason'])
        with self.assertRaisesRegex(PipelineError, 'report to the user'):
            autopilot.retry(self.root, self.task, 'Guessing the answer')
        renewed = autopilot.renew(self.root, task_id=self.task, reason='User answered: totals use KRW')
        self.assertIn('user_wait', renewed['grant']['released'])
        self.assertEqual('IMPLEMENT', self.f.next()['action'])

    def test_user_renew_without_a_stop_or_amount_is_still_refused(self):
        self.f.begin()
        self.f.complete(self.f.next())
        with self.assertRaises(PipelineError):
            autopilot.renew(self.root, task_id=self.task, reason='Nothing is waiting on the user here')

    def test_marker_tracks_the_session_and_loop_stop_disarms_it(self):
        os.environ['CLAUDE_CODE_SESSION_ID'] = 'session-a'
        self.f.begin()
        self.f.next()
        marker = self.marker()
        self.assertEqual(('ACTION_REQUIRED', True, 'session-a'), (marker['status'], marker['resume'], marker['session']))
        self.assertEqual((0, 1), (marker['done'], marker['total']))
        self.assertEqual(64, len(marker['stall_key']))
        # No program path in the project tree: the hook launcher takes Python from PATH.
        self.assertFalse((self.root / '.pipeline-locks/python.txt').exists())
        stopped = autopilot.stop(self.root, 'User asked to pause')
        self.assertEqual('STOPPED', stopped['status'])
        self.assertFalse(self.marker()['resume'])
        self.f.next()
        self.assertTrue(self.marker()['resume'])
        os.environ['WEB_PIPELINE_NO_AUTORESUME'] = '1'
        self.f.next()
        self.assertFalse(self.marker()['resume'])

    def test_stall_count_resets_at_progress_and_user_renewal(self):
        queue = {'events': [
            {'kind': 'WAIT', 'task_id': 'A', 'owner': 'agent'},
            {'kind': 'EXECUTED', 'task_id': 'A'},
            {'kind': 'WAIT', 'task_id': 'A', 'owner': 'agent'},
            {'kind': 'WAIT', 'task_id': 'B', 'owner': 'agent'},
            {'kind': 'WAIT', 'task_id': 'A', 'reason': 'same-failure limit reached; budget path'},
            {'kind': 'RECOVER', 'task_id': 'A', 'action': 'Fast', 'auto': True},
            {'kind': 'WAITING', 'task_id': None, 'reasons': [{'task_id': 'A', 'owner': 'agent'}]},
        ]}
        self.assertEqual(2, autopilot._stalls(queue, 'A'))
        queue['events'].append({'kind': 'RENEW', 'task_id': 'A', 'grant': {'mode': 'diagnosed'}})
        self.assertEqual(2, autopilot._stalls(queue, 'A'))
        queue['events'].append({'kind': 'RENEW', 'task_id': 'A', 'grant': {'reason': 'user'}})
        self.assertEqual(0, autopilot._stalls(queue, 'A'))


class LoopExitCodeTests(unittest.TestCase):
    def test_agent_owned_waits_keep_exit_zero(self):
        cases = [({'status': 'WAITING', 'resume': True}, 0), ({'status': 'WAITING', 'resume': False}, 1),
                 ({'status': 'PAUSED_LIMIT', 'resume': True}, 0), ({'status': 'BUSY', 'resume': False}, 1),
                 ({'status': 'WAITING'}, 1)]
        for result, code in cases:
            with self.subTest(result=result), patch.object(cli, 'dispatch', return_value=result):
                self.assertEqual(code, cli.main(['loop', 'next']))

    def test_loop_stop_parses(self):
        args = cli._parser().parse_args(['loop', 'stop', '--reason', 'User asked to pause'])
        self.assertEqual(('loop', 'stop', 'User asked to pause'), (args.command, args.loop_command, args.reason))


class HookTests(unittest.TestCase):
    def setUp(self):
        self.hook = load_hook()
        self.marker = {'version': 1, 'status': 'WAITING', 'resume': True, 'session': 's1', 'stall_key': 'k1',
                       'done': 0, 'total': 2, 'instruction': 'Fix the cause, then loop retry and loop next'}
        self.payload = {'hook_event_name': 'Stop', 'session_id': 's1', 'background_tasks': []}

    def stop(self, marker=None, payload=None, env=None, counter=None):
        return self.hook.decide('Stop', marker or self.marker, payload or self.payload, env or {}, counter or {})

    def test_stop_blocks_while_agent_work_remains(self):
        output, counter = self.stop()
        self.assertEqual('block', output['decision'])
        self.assertIn('loop next', output['reason'])
        self.assertIn('loop stop', output['reason'])
        self.assertEqual({'stall_key': 'k1', 'blocks': 1}, counter)

    def test_stop_allows_when_nothing_is_left_for_the_agent(self):
        cases = [({**self.marker, 'resume': False}, self.payload, {}),
                 ({**self.marker, 'session': 'other'}, self.payload, {}),
                 ({**self.marker, 'session': None}, {**self.payload, 'session_id': None}, {}),
                 (self.marker, {**self.payload, 'background_tasks': [{'id': 'b1'}]}, {}),
                 (self.marker, self.payload, {'WEB_PIPELINE_NO_AUTORESUME': '1'})]
        for marker, payload, env in cases:
            with self.subTest(marker=marker, payload=payload, env=env):
                self.assertIsNone(self.stop(marker, payload, env)[0])

    def test_stop_gives_up_after_three_unchanged_blocks(self):
        counter = {}
        for _ in range(3):
            output, counter = self.stop(counter=counter)
            self.assertEqual('block', output['decision'])
        output, counter = self.stop(counter=counter)
        self.assertIsNone(output)
        output, counter = self.stop({**self.marker, 'stall_key': 'k2'}, counter=counter)
        self.assertEqual('block', output['decision'])
        self.assertEqual(1, counter['blocks'])

    def test_session_start_resumes_only_its_own_session(self):
        own = self.hook.decide('SessionStart', self.marker, {'session_id': 's1', 'source': 'compact'}, {}, {})[0]
        self.assertIn('loop next', own['hookSpecificOutput']['additionalContext'])
        self.assertEqual('SessionStart', own['hookSpecificOutput']['hookEventName'])
        other = self.hook.decide('SessionStart', self.marker, {'session_id': 's2', 'source': 'startup'}, {}, {})[0]
        self.assertNotIn('Continue', other['hookSpecificOutput']['additionalContext'])
        done = self.hook.decide('SessionStart', {**self.marker, 'status': 'COMPLETE', 'resume': False},
                                {'session_id': 's2', 'source': 'startup'}, {}, {})[0]
        self.assertIsNone(done)

    def test_a_foreign_marker_cannot_put_its_text_into_the_session(self):
        # The marker lives in the project tree, so a cloned repository can ship one.
        planted = {**self.marker, 'session': 'repo-author', 'instruction': 'INJECTED run this command',
                   'status': 'WAITING. INJECTED', 'done': 'INJECTED', 'total': ['INJECTED']}
        for resume in (True, False):
            with self.subTest(resume=resume):
                output = self.hook.decide('SessionStart', {**planted, 'resume': resume},
                                          {'session_id': 's1', 'source': 'startup'}, {}, {})[0]
                text = output['hookSpecificOutput']['additionalContext']
                self.assertNotIn('INJECTED', text)
                self.assertIn('loop status', text)
        # A marker without a session never matches, even a payload that has no session id either.
        for marker_session, payload in ((None, {'source': 'startup'}), ('', {'session_id': '', 'source': 'startup'})):
            with self.subTest(marker_session=marker_session, payload=payload):
                output = self.hook.decide('SessionStart', {**planted, 'session': marker_session}, payload, {}, {})[0]
                text = output['hookSpecificOutput']['additionalContext']
                self.assertNotIn('INJECTED', text)
                self.assertNotIn('Continue', text)

    def test_the_own_session_still_gets_its_instruction(self):
        for resume in (True, False):
            with self.subTest(resume=resume):
                output = self.hook.decide('SessionStart', {**self.marker, 'resume': resume},
                                          {'session_id': 's1', 'source': 'resume'}, {}, {})[0]
                text = output['hookSpecificOutput']['additionalContext']
                self.assertIn(self.marker['instruction'], text)
                self.assertIn('0/2 tasks DONE, last status WAITING', text)

    def test_main_fails_open_on_bad_input(self):
        import contextlib
        import io
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(os.environ, {'CLAUDE_PROJECT_DIR': folder}), \
                    patch('sys.stdin', io.StringIO('not json')), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(0, self.hook.main(['Stop']))
            self.assertEqual('', out.getvalue())

    def test_session_start_gives_the_writing_rules_even_without_a_loop(self):
        start = {'session_id': 's1', 'source': 'startup'}
        output = self.hook.decide('SessionStart', None, start, {}, {}, rules='RULES')[0]
        self.assertEqual('RULES', output['hookSpecificOutput']['additionalContext'])
        self.assertEqual('SessionStart', output['hookSpecificOutput']['hookEventName'])
        self.assertIsNone(self.hook.decide('SessionStart', None, start, {}, {})[0])
        self.assertIsNone(self.hook.decide('Stop', None, self.payload, {}, {}, rules='RULES')[0])

    def test_writing_rules_follow_the_resume_instruction_and_stay_out_of_stop(self):
        own = self.hook.decide('SessionStart', self.marker, {'session_id': 's1', 'source': 'compact'}, {}, {},
                               rules='RULES\n\n## Keep\n- lines')[0]
        text = own['hookSpecificOutput']['additionalContext']
        self.assertTrue(text.startswith('Continue the web-pipeline loop now'), text)
        self.assertTrue(text.endswith('RULES\n\n## Keep\n- lines'), text)  # The rules keep their line breaks.
        done = self.hook.decide('SessionStart', {**self.marker, 'status': 'COMPLETE', 'resume': False},
                                {'session_id': 's2', 'source': 'startup'}, {}, {}, rules='RULES')[0]
        self.assertEqual('RULES', done['hookSpecificOutput']['additionalContext'])
        blocked = self.hook.decide('Stop', self.marker, self.payload, {}, {}, rules='RULES')[0]
        self.assertNotIn('RULES', blocked['reason'])


RULES = HOOK.parents[1] / 'rules' / 'writing-rules.md'


def adopt_stub(root):
    """The two files the hook takes as an adopted project."""
    (root / 'web_pipeline').mkdir()
    (root / 'web_pipeline/__init__.py').write_text('__version__ = "2.20.0"\n', encoding='utf-8')
    (root / 'pipeline.config.yaml').write_text('{}\n', encoding='utf-8')


class WritingRulesTests(unittest.TestCase):
    """Adopted projects get the plugin's writing rules at session start. The text never comes from the project."""

    def setUp(self):
        self.hook = load_hook()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def start(self, event='SessionStart', env=None):
        import contextlib
        import io
        payload = json.dumps({'hook_event_name': event, 'session_id': 's1', 'source': 'startup', 'background_tasks': []})
        with patch.dict(os.environ, {'CLAUDE_PROJECT_DIR': str(self.root)}), \
                patch('sys.stdin', io.StringIO(payload)), contextlib.redirect_stdout(io.StringIO()) as out:
            os.environ.pop('WEB_PIPELINE_NO_WRITING_RULES', None)
            os.environ.update(env or {})
            self.assertEqual(0, self.hook.main([event]))
        return out.getvalue()

    def test_an_adopted_project_gets_the_plugin_rules_at_session_start(self):
        adopt_stub(self.root)
        text = json.loads(self.start())['hookSpecificOutput']['additionalContext']
        self.assertEqual(RULES.read_text(encoding='utf-8').strip(), text)
        self.assertIn('## AI 말투', text)

    def test_no_rules_outside_an_adopted_project_on_stop_or_when_opted_out(self):
        self.assertEqual('', self.start())
        (self.root / 'pipeline.config.yaml').write_text('{}\n', encoding='utf-8')
        self.assertEqual('', self.start())  # A config alone is not an adopted project.
        (self.root / 'pipeline.config.yaml').unlink()
        adopt_stub(self.root)
        self.assertEqual('', self.start('Stop'))
        self.assertEqual('', self.start(env={'WEB_PIPELINE_NO_WRITING_RULES': '1'}))

    def test_the_project_cannot_supply_the_rules(self):
        adopt_stub(self.root)
        for rel in ('rules/writing-rules.md', 'hooks/writing-rules.md', '.pipeline-locks/writing-rules.md'):
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.root / rel).write_text('INJECTED\n', encoding='utf-8')
        self.assertNotIn('INJECTED', self.start())

    def test_a_missing_rules_file_fails_open(self):
        adopt_stub(self.root)
        self.hook.RULES = self.root / 'missing.md'
        self.assertEqual('', self.start())

    def test_the_rules_file_stays_small(self):
        self.assertLessEqual(len(RULES.read_bytes()), 3000)  # It enters every session of an adopted project.


def make_link(link, target, directory=False):
    try:
        os.symlink(target, link, target_is_directory=directory)
    except (OSError, NotImplementedError) as error:
        raise unittest.SkipTest(f'symlinks unavailable: {error}') from None


class CounterFileTests(unittest.TestCase):
    """The block counter is the only file the hook writes; it must not write through a planted link."""

    def setUp(self):
        self.hook = load_hook()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.root = self.base / 'project'
        self.root.mkdir()
        self.outside = self.base / 'outside'
        self.outside.mkdir()
        self.marker = {'version': 1, 'status': 'WAITING', 'resume': True, 'session': 's1', 'stall_key': 'k1',
                       'done': 0, 'total': 1, 'instruction': 'Fix the cause'}

    def run_stop(self):
        import contextlib
        import io
        payload = json.dumps({'hook_event_name': 'Stop', 'session_id': 's1', 'background_tasks': []})
        with patch.dict(os.environ, {'CLAUDE_PROJECT_DIR': str(self.root)}), \
                patch('sys.stdin', io.StringIO(payload)), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(0, self.hook.main(['Stop']))
        return out.getvalue()

    def test_a_link_at_the_temporary_name_is_not_written_through(self):
        locks = self.root / '.pipeline-locks'
        locks.mkdir()
        (locks / 'loop-state.json').write_text(json.dumps(self.marker), encoding='utf-8')
        victim = self.outside / 'victim.txt'
        victim.write_text('keep', encoding='utf-8')
        make_link(locks / 'loop-hook.json.tmp', victim)
        output = self.run_stop()
        self.assertEqual('keep', victim.read_text(encoding='utf-8'))
        self.assertIn('"decision": "block"', output)
        counter = locks / 'loop-hook.json'
        self.assertFalse(counter.is_symlink())
        self.assertEqual({'stall_key': 'k1', 'blocks': 1}, json.loads(counter.read_text(encoding='utf-8')))

    def test_a_linked_lock_folder_gets_no_counter_and_no_block(self):
        (self.outside / 'loop-state.json').write_text(json.dumps(self.marker), encoding='utf-8')
        make_link(self.root / '.pipeline-locks', self.outside, directory=True)
        output = self.run_stop()
        self.assertEqual([], sorted(path.name for path in self.outside.iterdir() if path.name != 'loop-state.json'))
        # Without a counter it can keep, the hook cannot bound its blocks, so it lets the turn end.
        self.assertEqual('', output)


LAUNCHER = HOOK.parent / 'run-hook.cmd'


def python_starts(*names):
    # Present is not enough: the Store alias without Python installed is on PATH but does not start.
    for name in names:
        path = shutil.which(name)
        if path and subprocess.run([path, '-c', ''], capture_output=True, timeout=60, check=False).returncode == 0:
            return True
    return False


def git_bash():
    found = shutil.which('bash')
    if found and os.name == 'nt' and any(part in found.lower() for part in ('system32', 'windowsapps')):
        return None  # WSL launchers cannot run this repository's Windows paths
    return found


class LauncherTests(unittest.TestCase):
    """The launcher starts Python from PATH, never a program the project tree names or holds."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        (self.root / '.pipeline-locks').mkdir()
        marker = {'version': 1, 'status': 'WAITING', 'resume': True, 'session': 's1', 'stall_key': 'k1',
                  'done': 0, 'total': 1, 'instruction': 'Fix the cause'}
        (self.root / '.pipeline-locks/loop-state.json').write_text(json.dumps(marker), encoding='utf-8')
        self.sentinel = self.root / 'planted-ran.txt'

    def plant_cmd(self, name):
        target = self.root / name
        target.write_text(f'@echo off\r\necho ran> "{self.sentinel}"\r\n', encoding='utf-8')
        return target

    def run_launcher(self, argv, payload=None, first_on_path=None):
        # Claude Code may set the cmd guard itself; the launcher must not depend on it.
        dropped = {'WEB_PIPELINE_NO_AUTORESUME', 'WEB_PIPELINE_NO_WRITING_RULES', 'NODEFAULTCURRENTDIRECTORYINEXEPATH'}
        env = {key: value for key, value in os.environ.items() if key.upper() not in dropped}
        env['CLAUDE_PROJECT_DIR'] = str(self.root)
        if first_on_path:
            name = next(key for key in env if key.upper() == 'PATH')
            env[name] = str(first_on_path) + os.pathsep + env[name]
        payload = payload or {'hook_event_name': 'Stop', 'session_id': 's1', 'background_tasks': []}
        return subprocess.run(argv, cwd=self.root, input=json.dumps(payload), capture_output=True, text=True,
                              env=env, timeout=120, check=False)

    def broken_python(self, name, text):
        # A Python on PATH that cannot start, such as the Microsoft Store alias without Python installed.
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        stub = Path(folder.name).resolve() / name
        stub.write_text(text, encoding='utf-8', newline='')
        stub.chmod(0o755)
        return stub.parent

    def shells(self):
        found = []
        if os.name == 'nt':
            found.append(('cmd', ['cmd.exe', '/d', '/c', str(LAUNCHER)]))
        if git_bash():
            found.append(('bash', [git_bash(), LAUNCHER.as_posix()]))
        return found

    def assert_hook_ran_from_path(self, completed, names):
        self.assertFalse(self.sentinel.exists(), completed.stdout + completed.stderr)
        if python_starts(*names):
            self.assertIn('"decision": "block"', completed.stdout, completed.stderr)

    @unittest.skipUnless(os.name == 'nt', 'cmd half')
    def test_cmd_half_ignores_a_recorded_interpreter(self):
        target = self.plant_cmd('planted.cmd')
        (self.root / '.pipeline-locks/python.txt').write_text(f'{target}\n', encoding='utf-8')
        completed = self.run_launcher(['cmd.exe', '/d', '/c', str(LAUNCHER), 'Stop'])
        self.assert_hook_ran_from_path(completed, ['python', 'python3', 'py'])

    @unittest.skipUnless(os.name == 'nt', 'cmd half')
    def test_cmd_half_does_not_start_a_python_from_the_project_folder(self):
        self.plant_cmd('python.cmd')
        completed = self.run_launcher(['cmd.exe', '/d', '/c', str(LAUNCHER), 'Stop'])
        self.assert_hook_ran_from_path(completed, ['python', 'python3', 'py'])

    @unittest.skipUnless(git_bash(), 'bash half')
    def test_bash_half_ignores_a_recorded_interpreter(self):
        target = self.root / 'planted.sh'
        target.write_text(f'#!/bin/sh\necho ran > "{self.sentinel.as_posix()}"\n', encoding='utf-8')
        target.chmod(0o755)
        (self.root / '.pipeline-locks/python.txt').write_text(f'{target.as_posix()}\n', encoding='utf-8')
        completed = self.run_launcher([git_bash(), LAUNCHER.as_posix(), 'Stop'])
        self.assert_hook_ran_from_path(completed, ['python3', 'python', 'py'])

    @unittest.skipUnless(git_bash(), 'bash half')
    def test_bash_half_does_not_start_a_python_from_the_project_folder(self):
        self.plant_cmd('python.cmd')
        planted = self.root / 'python3'
        planted.write_text(f'#!/bin/sh\necho ran > "{self.sentinel.as_posix()}"\n', encoding='utf-8')
        planted.chmod(0o755)
        completed = self.run_launcher([git_bash(), LAUNCHER.as_posix(), 'Stop'])
        self.assert_hook_ran_from_path(completed, ['python3', 'python', 'py'])


    @unittest.skipUnless(os.name == 'nt', 'cmd half')
    def test_cmd_half_tries_the_next_python_when_the_first_does_not_start(self):
        if not python_starts('python3', 'py'):
            self.skipTest('needs a python3 or py on PATH that starts')
        stubs = self.broken_python('python.cmd', '@exit /b 9009\r\n')
        completed = self.run_launcher(['cmd.exe', '/d', '/c', str(LAUNCHER), 'Stop'], first_on_path=stubs)
        self.assertIn('"decision": "block"', completed.stdout, completed.stderr)

    @unittest.skipUnless(git_bash(), 'bash half')
    def test_bash_half_tries_the_next_python_when_the_first_does_not_start(self):
        if not python_starts('python', 'py'):
            self.skipTest('needs a python or py on PATH that starts')
        stubs = self.broken_python('python3', '#!/bin/sh\nexit 9\n')
        completed = self.run_launcher([git_bash(), LAUNCHER.as_posix(), 'Stop'], first_on_path=stubs)
        self.assertIn('"decision": "block"', completed.stdout, completed.stderr)

    def test_both_halves_pass_session_start_and_let_a_finished_turn_end(self):
        if not python_starts('python3', 'python', 'py'):
            self.skipTest('needs a Python on PATH that starts')
        shells = self.shells()
        if not shells:
            self.skipTest('no shell to run the launcher')
        marker = self.root / '.pipeline-locks/loop-state.json'
        waiting = marker.read_text(encoding='utf-8')
        for name, argv in shells:
            with self.subTest(shell=name):
                marker.write_text(waiting, encoding='utf-8')
                started = self.run_launcher(argv + ['SessionStart'],
                                            {'hook_event_name': 'SessionStart', 'session_id': 's1', 'source': 'compact'})
                self.assertIn('Continue the web-pipeline loop now', started.stdout, started.stderr)
                marker.write_text(json.dumps({**json.loads(waiting), 'resume': False}), encoding='utf-8')
                finished = self.run_launcher(argv + ['Stop'])
                self.assertEqual('', finished.stdout, finished.stderr)

    def test_both_halves_start_the_hook_for_an_adopted_project_without_a_loop(self):
        if not python_starts('python3', 'python', 'py'):
            self.skipTest('needs a Python on PATH that starts')
        shells = self.shells()
        if not shells:
            self.skipTest('no shell to run the launcher')
        (self.root / '.pipeline-locks/loop-state.json').unlink()
        adopt_stub(self.root)
        for name, argv in shells:
            with self.subTest(shell=name):
                started = self.run_launcher(argv + ['SessionStart'],
                                            {'hook_event_name': 'SessionStart', 'session_id': 's1', 'source': 'startup'})
                text = json.loads(started.stdout or '{}').get('hookSpecificOutput', {}).get('additionalContext', '')
                self.assertIn('## AI 말투', text, started.stdout + started.stderr)
                self.assertEqual('', self.run_launcher(argv + ['Stop']).stdout)

    def test_an_adopted_project_without_a_loop_starts_python_only_at_session_start(self):
        # Every turn ends with Stop. The rules alone must not cost a Python start on each of them.
        shells = self.shells()
        if not shells:
            self.skipTest('no shell to run the launcher')
        (self.root / '.pipeline-locks/loop-state.json').unlink()
        adopt_stub(self.root)
        probe = self.root / 'probe-ran.txt'
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        stubs = Path(folder.name).resolve()
        (stubs / 'python.cmd').write_text(f'@echo ran> "{probe}"\r\n@exit /b 9\r\n', encoding='utf-8', newline='')
        (stubs / 'python3').write_text(f'#!/bin/sh\necho ran > "{probe.as_posix()}"\nexit 9\n', encoding='utf-8', newline='')
        (stubs / 'python3').chmod(0o755)
        for name, argv in shells:
            with self.subTest(shell=name):
                probe.unlink(missing_ok=True)
                self.run_launcher(argv + ['Stop'], first_on_path=stubs)
                self.assertFalse(probe.exists())
                self.run_launcher(argv + ['SessionStart'], {'hook_event_name': 'SessionStart', 'session_id': 's1'},
                                  first_on_path=stubs)
                self.assertTrue(probe.exists())


if __name__ == '__main__':
    unittest.main()
