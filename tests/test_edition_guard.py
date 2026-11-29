"""The plugin bootstrap tells the Codex edition's engine apart before an upgrade replaces it.

The Codex edition kept its own releases after this plugin split from it. Its receipt is valid and its
version is older, so without this check an upgrade would swap its engine for this one without a word.
"""
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from tests.test_distribution import BOOTSTRAP, run
from web_pipeline import maintenance


def load_bootstrap():
    spec = importlib.util.spec_from_file_location('web_pipeline_bootstrap', BOOTSTRAP)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class EditionGuardTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix='edition-'))
        self.addCleanup(shutil.rmtree, self.work, True)
        self.target = self.work / 'site'
        self.target.mkdir()
        adopted = run(BOOTSTRAP, 'adopt', '--target', self.target)
        self.assertEqual(0, adopted.returncode, adopted.stdout + adopted.stderr)
        self.engine = self.target / 'web_pipeline/autopilot.py'

    def make_codex_edition(self):
        """Gives the project an engine file that reads the Codex session id, with a receipt that matches it."""
        text = self.engine.read_text(encoding='utf-8')
        self.engine.write_text(text + "\n\ndef _codex_session():\n    return os.environ.get('CODEX_THREAD_ID')\n",
                               encoding='utf-8')
        (self.target / maintenance.RECEIPT).write_text(json.dumps(maintenance.receipt(self.target)), encoding='utf-8')
        return self.engine.read_bytes()

    def test_preview_names_the_other_edition_and_writes_nothing(self):
        before = self.make_codex_edition()
        preview = run(BOOTSTRAP, 'upgrade', '--target', self.target)
        self.assertEqual(0, preview.returncode, preview.stdout + preview.stderr)
        report = json.loads(preview.stdout)
        self.assertEqual({'target': 'codex', 'plugin': 'claude-code'},
                         {key: report['edition'][key] for key in ('target', 'plugin')})
        self.assertIn('--allow-edition-change', report['edition']['warning'])
        self.assertIn('web_pipeline/autopilot.py', report['changed'])
        self.assertFalse(report['writes'])
        self.assertEqual(before, self.engine.read_bytes())

    def test_apply_needs_explicit_consent_to_replace_the_other_edition(self):
        before = self.make_codex_edition()
        refused = run(BOOTSTRAP, 'upgrade', '--target', self.target, '--apply')
        self.assertEqual(1, refused.returncode, refused.stdout + refused.stderr)
        self.assertIn('--allow-edition-change', json.loads(refused.stderr)['error'])
        self.assertEqual(before, self.engine.read_bytes())
        self.assertFalse((self.target / maintenance.HISTORY).exists())
        applied = run(BOOTSTRAP, 'upgrade', '--target', self.target, '--apply', '--allow-edition-change')
        self.assertEqual('APPLIED', json.loads(applied.stdout)['mode'], applied.stdout + applied.stderr)
        self.assertNotIn('CODEX_THREAD_ID', self.engine.read_text(encoding='utf-8'))

    def test_this_edition_upgrades_without_the_flag_or_a_warning(self):
        preview = run(BOOTSTRAP, 'upgrade', '--target', self.target)
        self.assertNotIn('edition', json.loads(preview.stdout), preview.stdout)
        applied = run(BOOTSTRAP, 'upgrade', '--target', self.target, '--apply')
        self.assertEqual(0, applied.returncode, applied.stdout + applied.stderr)
        self.assertEqual('UNCHANGED', json.loads(applied.stdout)['mode'])

    def test_the_bundled_engine_is_not_taken_for_the_other_edition(self):
        bootstrap = load_bootstrap()
        self.assertIsNone(bootstrap.other_edition(bootstrap.BUNDLE))
        self.assertIsNone(bootstrap.other_edition(self.target))
        self.make_codex_edition()
        self.assertEqual('codex', bootstrap.other_edition(self.target))

    def test_older_codex_engines_are_recognized_by_their_defaults(self):
        # Codex releases up to 2.15 read no session variable but default the worker to 'codex'.
        bootstrap = load_bootstrap()
        for line in ("def advance(root, worker='codex', trust=None):",
                     'prepare.add_argument("--implementer", default=\'codex\')',
                     "def prepare_task(root, task_id, implementer: str = 'codex'):"):
            with self.subTest(line=line):
                engine = self.work / 'engine' / 'web_pipeline'
                shutil.rmtree(engine.parent, ignore_errors=True)
                engine.mkdir(parents=True)
                (engine / 'cli.py').write_text(line + '\n', encoding='utf-8')
                self.assertEqual('codex', bootstrap.other_edition(engine.parent))
        (engine / 'cli.py').write_text("label = 'codex is mentioned in a comment only'\n", encoding='utf-8')
        self.assertIsNone(bootstrap.other_edition(engine.parent))


if __name__ == '__main__':
    unittest.main()
