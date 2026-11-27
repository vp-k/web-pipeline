"""Autonomous continuation: verified progress renews budgets, a reached stop needs a diagnosis.

Neither path is an approval. Approval gates, the cap on diagnosed releases and the
per-failure release limit keep a stuck loop from renewing itself forever.
"""
import json
import unittest
from unittest.mock import patch

from tests import test_autopilot
from web_pipeline import autopilot
from web_pipeline.budget import enforce_task, grant
from web_pipeline.cli import _parser, dispatch
from web_pipeline.common import (PipelineError, atomic_json, atomic_text, load_config, read_state,
                                 validate_schema, write_state)
from web_pipeline.runner import run_profile
from web_pipeline.state import prepare_task

DECISION = test_autopilot.DECISION
NEW_FIELDS = ('budget_version', 'failed_attempts', 'active_seconds', 'renewals', 'pending_run')


class AutonomyTests(unittest.TestCase):
    def setUp(self):
        self.f = test_autopilot.AutopilotTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.root, self.task = self.f.root, self.f.f.task

    def queue(self):
        return json.loads((self.root / autopilot.QUEUE).read_text(encoding='utf-8'))

    def inject(self, change):
        queue = self.queue()
        change(queue)
        atomic_json(self.root / autopilot.QUEUE, queue)  # isolated fault injection

    def configure(self, change):
        config = load_config(self.root)
        change(config)
        atomic_json(self.root / 'pipeline.config.yaml', config)
        self.f.f.git('add', '.')
        self.f.f.git('commit', '-qm', 'isolated autonomy configuration')
        prepare_task(self.root, self.task)

    def reach_same_failure(self, ticket=None):
        if ticket is None:
            self.f.begin()
            ticket = self.f.next()
        atomic_text(self.root / 'app.py', 'value = 100\n')
        for attempt in range(3):
            self.f.complete(ticket)
            result = self.f.next()
            if attempt < 2:
                self.assertEqual('REPAIR', result['action'])
                ticket = result
        return result

    def diagnosis(self, name='diagnosis-001.json', run=None, **change):
        state = read_state(self.root, self.task)
        run = run or state['iteration'].get('last_runs', {}).get('Fast', {}).get('run_id') or state['baseline_run']
        decision = {**DECISION, 'evidence': [f'Reports/Pipeline/{run}/summary.json'],
                    'consulted': 'pipeline-diagnostician: independent root-cause hypothesis', **change}
        path = f'Docs/Work/{self.task}/{name}'
        atomic_json(self.root / path, decision)
        return path

    def diagnosed_record(self, fingerprint):
        record = grant(self.root, 'Automatic after diagnosis: fixture history', 0, 0, {'same_failure': 3})
        record.update(mode='diagnosed', fingerprint=fingerprint, stops={'same_failure': 3},
                      decision={'path': f'Docs/Work/{self.task}/old.json', 'sha256': '0' * 64})
        return record

    def sign_current_review(self):
        state = read_state(self.root, self.task)
        summary = json.loads((self.root / 'Reports/Pipeline' / state['full_run'] / 'summary.json').read_text())
        self.f.f.sign_review(summary)  # ephemeral fixture key, never a real approval

    def test_queue_step_limit_extends_after_done_and_pauses_without_one(self):
        second = self.f.second_task()
        self.f.begin()
        self.f.complete(self.f.next())
        self.f.complete(self.f.next(), 'reviewed')
        self.sign_current_review()
        implement = self.f.next()
        self.assertEqual((second, 'IMPLEMENT'), (implement['task_id'], implement['action']))
        self.assertEqual('DONE', read_state(self.root, self.task)['status'])
        self.f.complete(implement)
        self.inject(lambda q: q.update(steps=q['plan'].get('max_steps', 100)))
        review = self.f.next()
        self.assertEqual('REVIEW', review['action'])
        record = self.queue()['renewals'][-1]
        self.assertEqual(('progress', 100, 0), (record['mode'], record['extra_attempts'], record['extra_minutes']))
        renew_events = [e for e in self.queue()['events'] if e['kind'] == 'RENEW']
        self.assertEqual([None], [e['task_id'] for e in renew_events])
        # No DONE since that grant: the queue stays paused and says how to continue.
        self.f.complete(review, 'reviewed')
        self.inject(lambda q: q.update(steps=q['plan'].get('max_steps', 100) + 100))
        paused = self.f.next()
        self.assertEqual('PAUSED_LIMIT', paused['status'])
        self.assertEqual('diagnosed', paused['auto_renew']['mode'])
        self.assertIn('--auto', paused['auto_renew']['command'])
        self.assertTrue(paused['instruction'])

    def test_stalled_queue_stays_paused_and_status_is_read_only(self):
        self.f.begin(max_steps=1)
        paused = self.f.next()
        self.assertEqual('PAUSED_LIMIT', paused['status'])  # a Baseline pass is not a finished task
        self.assertIn('auto_renew', paused)
        path = self.root / autopilot.QUEUE
        before = path.read_bytes()
        status = autopilot.status(self.root)
        self.assertEqual('PAUSED_LIMIT', status['status'])
        self.assertIn('auto_renew', status)
        self.assertEqual(before, path.read_bytes())
        self.assertEqual('PAUSED_LIMIT', self.f.next()['status'])
        self.assertEqual([], [e for e in self.queue()['events'] if e['kind'] == 'RENEW'])

    def test_queue_time_extends_after_verified_progress_only(self):
        self.f.begin()
        self.f.complete(self.f.next())
        self.inject(lambda q: q.update(active_seconds=7200))
        path = self.root / autopilot.QUEUE
        before = path.read_bytes()
        status = autopilot.status(self.root)
        self.assertEqual(('progress', 'loop next'), (status['auto_renew']['mode'], status['auto_renew']['command']))
        self.assertEqual(before, path.read_bytes())
        review = self.f.next()
        self.assertEqual('REVIEW', review['action'])
        record = self.queue()['renewals'][-1]
        self.assertEqual(('progress', 120, 0), (record['mode'], record['extra_minutes'], record['extra_attempts']))
        self.assertTrue(record['progress'])
        # A grant moves the cutoff: with nothing verified after it, time does not renew again.
        self.f.complete(review, 'reviewed')
        autopilot.renew(self.root, queue_target=True, reason='User added one bounded interval', extra_minutes=1)
        self.inject(lambda q: q.update(active_seconds=(120 + 120 + 1) * 60))
        self.assertEqual('PAUSED_LIMIT', self.f.next()['status'])

    def test_task_time_extends_after_progress_and_audits_in_queue(self):
        self.f.begin()
        self.f.complete(self.f.next())
        state = read_state(self.root, self.task)
        state['iteration']['active_seconds'] = 7200
        write_state(self.root, state)
        self.assertEqual('REVIEW', self.f.next()['action'])
        record = read_state(self.root, self.task)['iteration']['renewals'][-1]
        self.assertEqual(('progress', 120, 0), (record['mode'], record['extra_minutes'], record['extra_attempts']))
        audits = [e for e in self.queue()['events'] if e['kind'] == 'RENEW']
        self.assertEqual([self.task], [e['task_id'] for e in audits])
        self.assertEqual(record['id'], audits[0]['grant']['id'])

    def test_task_time_without_progress_waits_for_a_diagnosis(self):
        self.f.begin()
        state = read_state(self.root, self.task)
        state['iteration']['active_seconds'] = 7200
        write_state(self.root, state)
        paused = self.f.next()
        self.assertEqual('PAUSED_LIMIT', paused['status'])
        self.assertEqual('diagnosed', paused['tasks'][0]['auto_renew']['mode'])
        self.assertEqual([], read_state(self.root, self.task)['iteration']['renewals'])

    def test_diagnosed_release_happens_once_per_failure_fingerprint(self):
        self.configure(lambda c: (c['iteration_limits'].update(total_attempts=10),
                                  c.update(autonomy={'same_failure_releases': 1})))
        result = self.reach_same_failure()
        self.assertEqual('WAITING', result['status'])
        wait = result['tasks'][0]
        self.assertIn('same-failure limit', wait['reason'])
        self.assertIn('root cause', wait['reason'])
        self.assertNotIn('Only a user-requested', wait['reason'])
        self.assertTrue(wait['auto_renew']['allowed'])
        self.assertIn(f'--task {self.task} --auto --decision', wait['auto_renew']['command'])
        self.assertTrue(wait['repair']['run_id'])
        self.assertTrue(result['instruction'])
        with self.assertRaises(PipelineError):
            autopilot.renew(self.root, task_id=self.task, auto=True)  # progress never releases a stop
        renewed = autopilot.renew(self.root, task_id=self.task, auto=True, decision_path=self.diagnosis())
        record = renewed['grant']
        self.assertEqual(('diagnosed', {'same_failure': 3}), (record['mode'], record['released']))
        self.assertEqual(64, len(record['fingerprint']))
        self.assertEqual(64, len(record['decision']['sha256']))
        self.assertTrue(record['reason'].strip())
        repair = self.f.next()
        self.assertEqual('REPAIR', repair['action'])
        again = self.reach_same_failure(repair)
        self.assertEqual('WAITING', again['status'])
        self.assertFalse(again['tasks'][0]['auto_renew']['allowed'])
        with self.assertRaisesRegex(PipelineError, 'same failure'):
            autopilot.renew(self.root, task_id=self.task, auto=True, decision_path=self.diagnosis('diagnosis-002.json'))
        autopilot.renew(self.root, task_id=self.task, reason='User found the cause and asked to resume')
        self.assertEqual('REPAIR', self.f.next()['action'])

    def test_diagnosed_cap_resets_after_a_user_renewal(self):
        self.f.f.baseline_and_start()
        path = self.diagnosis()
        state = read_state(self.root, self.task)
        state['iteration']['renewals'] += [self.diagnosed_record(c * 64) for c in 'abde']  # the default cap is 4
        state['iteration'].update(same_failure=3, same_failure_profile='Fast', last_failure='c' * 64)
        write_state(self.root, state)
        with self.assertRaisesRegex(PipelineError, 'automatic'):
            autopilot.renew(self.root, task_id=self.task, auto=True, decision_path=path)
        autopilot.renew(self.root, task_id=self.task, reason='User reviewed both diagnoses and asked to continue')
        state = read_state(self.root, self.task)
        state['iteration'].update(same_failure=3, same_failure_profile='Fast', last_failure='c' * 64)
        write_state(self.root, state)
        renewed = autopilot.renew(self.root, task_id=self.task, auto=True, decision_path=path)
        self.assertEqual('diagnosed', renewed['grant']['mode'])

    def test_same_failure_is_released_twice_by_default(self):
        self.f.f.baseline_and_start()
        state = read_state(self.root, self.task)
        state['iteration']['renewals'].append(self.diagnosed_record('c' * 64))
        state['iteration'].update(same_failure=3, same_failure_profile='Fast', last_failure='c' * 64)
        write_state(self.root, state)
        renewed = autopilot.renew(self.root, task_id=self.task, auto=True, decision_path=self.diagnosis())
        self.assertEqual('c' * 64, renewed['grant']['fingerprint'])
        state = read_state(self.root, self.task)
        state['iteration'].update(same_failure=3, same_failure_profile='Fast', last_failure='c' * 64)
        write_state(self.root, state)
        with self.assertRaisesRegex(PipelineError, 'same failure'):
            autopilot.renew(self.root, task_id=self.task, auto=True,
                            decision_path=self.diagnosis('diagnosis-002.json'))

    def test_a_budget_stop_met_by_a_machine_action_is_not_a_stall(self):
        # loop next checks the task stops before it claims an action. A manual run in another shell can
        # still reach one in between, and run_profile then raises it as a plain PipelineError.
        self.f.begin()
        self.f.complete(self.f.next())

        def concurrent_stop(*args, **kwargs):
            state = read_state(self.root, self.task)
            state['iteration'].update(same_failure=3, same_failure_profile='Fast', last_failure='c' * 64)
            write_state(self.root, state)
            raise PipelineError('same-failure limit reached; reached by a concurrent run')

        with patch('web_pipeline.autopilot.run_profile', side_effect=concurrent_stop):
            result = self.f.next()
        self.assertEqual('WAITING', result['status'])
        self.assertTrue(result['resume'])
        self.assertEqual('agent', result['tasks'][0]['owner'])
        queue = self.queue()
        stops = [e for e in queue['events'] if e['kind'] == 'WAIT' and e['reason'].startswith('same-failure')]
        self.assertTrue(stops)
        self.assertIsNone(stops[-1].get('owner'))
        self.assertEqual(0, autopilot._stalls(queue, self.task))
        item = next(i for i in queue['items'] if i['task_id'] == self.task)
        self.assertTrue(item['waiting'].startswith('same-failure'))
        self.assertIsNone(item.get('owner'))
        # Asking again reads the cached stop; it neither counts nor hands the task to the user.
        for _ in range(3):
            again = self.f.next()
            self.assertEqual('agent', again['tasks'][0]['owner'])
        self.assertEqual(0, autopilot._stalls(self.queue(), self.task))

    def test_pending_reservation_and_legacy_accounting_are_never_auto_renewed(self):
        self.f.f.baseline_and_start()
        path = self.diagnosis()
        with patch('web_pipeline.runner.atomic_json', side_effect=RuntimeError('crash before summary commit')):
            with self.assertRaises(RuntimeError):
                run_profile(self.root, self.task, 'Full', run_id='interrupted-full')
        self.assertIsNotNone(read_state(self.root, self.task)['iteration']['pending_run'])
        with self.assertRaisesRegex(PipelineError, 'reservation'):
            autopilot.renew(self.root, task_id=self.task, auto=True, decision_path=path)
        self.assertEqual([], read_state(self.root, self.task)['iteration']['renewals'])
        state = read_state(self.root, self.task)
        for key in NEW_FIELDS:
            state['iteration'].pop(key)
        write_state(self.root, state)
        with self.assertRaisesRegex(PipelineError, '[Ll]egacy'):
            autopilot.renew(self.root, task_id=self.task, auto=True, decision_path=path)

    def test_user_mode_restores_the_previous_behaviour(self):
        self.configure(lambda c: c.update(autonomy={'renewals': 'user'}))
        self.f.begin()
        self.f.complete(self.f.next())
        self.inject(lambda q: q.update(active_seconds=7200))
        paused = self.f.next()
        self.assertEqual('PAUSED_LIMIT', paused['status'])
        self.assertFalse(paused['auto_renew']['allowed'])
        self.assertEqual([], self.queue()['renewals'])
        with self.assertRaisesRegex(PipelineError, 'autonomy'):
            autopilot.renew(self.root, queue_target=True, auto=True)
        state = read_state(self.root, self.task)
        state['iteration'].update(same_failure=3, same_failure_profile='Fast', last_failure='c' * 64)
        write_state(self.root, state)
        with self.assertRaisesRegex(PipelineError, 'Only a user-requested'):
            enforce_task(load_config(self.root), state)

    def test_old_and_new_renewal_records_validate(self):
        validate_schema(self.root, 'renewal', grant(self.root, 'User extension', 1, 0))
        validate_schema(self.root, 'renewal', grant(self.root, 'User release', 0, 0, {'same_failure': 3}))
        validate_schema(self.root, 'renewal', self.diagnosed_record(None))
        progress = grant(self.root, 'Automatic: verified progress', 0, 100)
        progress.update(mode='progress', progress={'event': 7, 'kind': 'EXECUTED'})
        validate_schema(self.root, 'renewal', progress)
        with self.assertRaises(PipelineError):
            validate_schema(self.root, 'renewal', {**progress, 'mode': 'approved'})

    def test_diagnosis_evidence_must_come_from_this_tasks_runs(self):
        self.configure(lambda c: c['iteration_limits'].update(total_attempts=10))
        self.reach_same_failure()
        bad = [self.diagnosis('no-consult.json', consulted=' '),
               self.diagnosis('no-evidence.json', evidence=[]),
               self.diagnosis('missing.json', evidence=['Reports/Pipeline/none/summary.json']),
               self.diagnosis('not-a-run.json', evidence=['app.py']),
               self.diagnosis('no-rationale.json', rationale='  ')]
        for path in bad:
            with self.subTest(path=path), self.assertRaises(PipelineError):
                autopilot.renew(self.root, task_id=self.task, auto=True, decision_path=path)
        self.assertEqual([], read_state(self.root, self.task)['iteration']['renewals'])

    def test_renew_clears_only_a_cached_stop(self):
        self.configure(lambda c: c['iteration_limits'].update(total_attempts=10))
        self.reach_same_failure()
        stop = 'same-failure limit reached; cached by an earlier engine'
        self.inject(lambda q: q['items'][0].update(waiting=stop))
        autopilot.renew(self.root, task_id=self.task, auto=True, decision_path=self.diagnosis())
        self.assertIsNone(self.queue()['items'][0]['waiting'])
        repair = self.f.next()
        self.assertEqual('REPAIR', repair['action'])
        self.f.complete(repair)
        self.inject(lambda q: q['items'][0].update(waiting='Fixture approval is missing'))
        state = read_state(self.root, self.task)
        state['iteration'].update(external_retries=2)
        write_state(self.root, state)
        autopilot.renew(self.root, task_id=self.task, reason='User restored the external service')
        self.assertEqual('Fixture approval is missing', self.queue()['items'][0]['waiting'])

    def test_cli_auto_rejects_explicit_amounts_and_needs_reason_otherwise(self):
        self.configure(lambda c: c['iteration_limits'].update(total_attempts=10))
        self.reach_same_failure()
        path = self.diagnosis()
        for extra in (['--extra-minutes', '5'], ['--extra-attempts', '1']):
            with self.assertRaises((SystemExit, PipelineError)):
                dispatch(_parser().parse_args(['--root', str(self.root), 'loop', 'renew', '--task', self.task,
                                               '--auto', '--decision', path, *extra]))
        with self.assertRaises((SystemExit, PipelineError)):
            dispatch(_parser().parse_args(['--root', str(self.root), 'loop', 'renew', '--task', self.task,
                                           '--decision', path, '--reason', 'User asked']))
        with self.assertRaises((SystemExit, PipelineError)):
            dispatch(_parser().parse_args(['--root', str(self.root), 'loop', 'renew', '--task', self.task]))
        result = dispatch(_parser().parse_args(['--root', str(self.root), 'loop', 'renew', '--task', self.task,
                                                '--auto', '--decision', path]))
        self.assertEqual(('RENEWED', 'diagnosed'), (result['status'], result['grant']['mode']))


if __name__ == '__main__':
    unittest.main()
