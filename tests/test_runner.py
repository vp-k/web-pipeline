import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from web_pipeline.common import PipelineError
from web_pipeline.evidence import (collect_artifacts, required_checks,
                                   validate_artifact_hashes, validate_screenshots)
from web_pipeline.runner import _enforce_iteration_limits, _execute, _validate_argv


class RunnerSafetyTests(unittest.TestCase):
    def test_timestamp_pyc_collision_cannot_hide_changed_source(self):
        import py_compile
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            module = root / 'app.py'
            module.write_text('value = 4\n', encoding='utf-8')
            os.utime(module, (1700000000, 1700000000))
            py_compile.compile(str(module), doraise=True)
            module.write_text('value = 8\n', encoding='utf-8')
            os.utime(module, (1700000000, 1700000000))
            run = root / 'run'
            run.mkdir()
            result = _execute({'id': 'unit', 'argv': [sys.executable, '-c',
                'from app import value; assert value == 4, value'], 'cwd': '.',
                'timeout_seconds': 10, 'environment': 'test'}, root, run)
            self.assertEqual('FAIL', result['status'], result)
            self.assertIn('AssertionError: 8', (run / result['log']).read_text())

    def test_rejects_compound_shells_and_production(self):
        for argv in (["sh", "-c", "echo unsafe"], ["cmd.exe", "/c", "echo unsafe"],
                     ["pwsh", "-Command", "Write-Host unsafe"],
                     ["pwsh", "-co", "Write-Host unsafe"],
                     ["powershell", "-ec", "AAAA"],
                     ["pwsh", "Write-Host unsafe"]):
            with self.subTest(argv=argv), self.assertRaises(PipelineError):
                _validate_argv({"id": "x", "argv": argv, "environment": "test"})
        with self.assertRaises(PipelineError):
            _validate_argv({"id": "x", "argv": [sys.executable, "x.py"], "environment": "production"})

    def test_executes_argv_without_shell_and_records_log(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            run = root / "run"
            run.mkdir()
            result = _execute({"id": "unit", "argv": [sys.executable, "-c", "print('ok')"],
                               "cwd": ".", "timeout_seconds": 5, "environment": "test"}, root, run)
            self.assertEqual("PASS", result["status"])
            self.assertEqual("ok\n", (run / result["log"]).read_text())

    def test_spawn_failure_is_durable(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            run = root / "run"
            run.mkdir()
            result = _execute({"id": "unit", "argv": [str(root / "absent")], "cwd": ".",
                               "timeout_seconds": 1, "environment": "test"}, root, run)
            self.assertEqual("BLOCKED", result["status"])
            self.assertIn("runner error", (run / result["log"]).read_text())

    def test_timeout_is_finite(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            run = root / "run"
            run.mkdir()
            result = _execute({"id": "unit", "argv": [sys.executable, "-c", "import time; time.sleep(30)"],
                               "cwd": ".", "timeout_seconds": .05, "environment": "test"}, root, run)
            self.assertEqual("FAIL", result["status"])
            self.assertEqual("timeout", result["reason"])
            self.assertLess(result["duration_ms"], 5000)

    def test_log_cleanup_failure_cannot_report_success(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch('web_pipeline.process_tree.wait_log_release',
                       side_effect=RuntimeError('log handle cleanup deadline')):
                result = _execute({'id': 'unit', 'argv': [sys.executable, '-c', 'pass'],
                                   'timeout_seconds': 5}, root, root / 'run')
            self.assertEqual('BLOCKED', result['status'])
            self.assertIsNone(result['exit_code'])
            self.assertIn('cleanup deadline', result['reason'])
            self.assertIn('runner error', (root / 'run' / result['log']).read_text())

    def test_release_inherits_full_requirements(self):
        config = {"verification": {"requirements": {"backend": {
            "Full": ["unit", "integration"], "Release": ["audit"]}}}, "risk": {"protected_rules": {}}}
        state = {"change_domains": ["backend"], "protected_changes": []}
        self.assertEqual(["audit", "integration", "unit"], required_checks(config, state, "Release"))

    def test_iteration_limits_are_hard_stops(self):
        config = {"iteration_limits": {"total_attempts": 2, "same_failure": 3,
                                       "external_retries": 2, "elapsed_minutes": 120}}
        with self.assertRaisesRegex(PipelineError, "total attempt"):
            _enforce_iteration_limits(config, {"iteration": {"attempts": 2}})

    def test_missing_required_check_is_not_pass(self):
        config = {"verification": {"requirements": {"backend": {"Full": ["unit"]}}},
                  "risk": {"protected_rules": {}}}
        self.assertEqual(["unit"], required_checks(config, {"change_domains": ["backend"],
                                                            "protected_changes": []}, "Full"))

    def test_artifact_hash_detects_tampering(self):
        with tempfile.TemporaryDirectory() as temp:
            run = Path(temp)
            artifact = run / "artifacts" / "result.txt"
            artifact.parent.mkdir()
            artifact.write_text("original")
            manifest = collect_artifacts(run, ["artifacts/*.txt"])
            artifact.write_text("tampered")
            with self.assertRaisesRegex(PipelineError, "integrity"):
                validate_artifact_hashes(run, manifest)

    def test_screenshot_manifest_checks_decoded_dimensions(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as temp:
            run = Path(temp) / "run"
            screenshots = run / "screenshots"
            screenshots.mkdir(parents=True)
            entries = []
            for kind, size in (("desktop", (20, 10)), ("mobile", (8, 16))):
                rel = f"screenshots/{kind}.png"
                Image.new("RGB", size).save(run / rel)
                entries.append({"path": rel, "kind": kind, "url": "http://test.invalid/",
                                "width": size[0], "height": size[1]})
            (screenshots / "manifest.json").write_text(json.dumps(entries))
            config = {"evidence": {"desktop": {"width": 20, "height": 10},
                                   "mobile": {"width": 8, "height": 16}}}
            self.assertEqual(2, len(validate_screenshots(Path(temp), config, run)))
            entries[0]["width"] = 21
            (screenshots / "manifest.json").write_text(json.dumps(entries))
            with self.assertRaisesRegex(PipelineError, "dimensions"):
                validate_screenshots(Path(temp), config, run)


class EngineVenvTests(unittest.TestCase):
    """An engine started by a venv's python path gives its checks that venv, as activation would.

    Agents call `.venv/bin/python -m web_pipeline` because each shell command starts a
    new shell. A check such as `python -m pytest` resolves through the check's PATH,
    which then does not contain the venv.
    """

    PROBE = ("import json, os, sys; print(json.dumps({'prefix': sys.prefix, "
             "'venv': os.environ.get('VIRTUAL_ENV'), 'path': os.environ.get('PATH', '')}))")

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.venv = Path(cls.temp.name) / 'venv'
        subprocess.run([sys.executable, '-m', 'venv', '--without-pip', str(cls.venv)],
                       check=True, timeout=180, capture_output=True)
        cls.python = cls.venv / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def run_check_from_venv(self, name, **changes):
        root = Path(self.temp.name) / name
        root.mkdir()
        # The engine runs in the venv's interpreter. The suite's sys.path supplies its dependencies.
        code = ("import json, sys; sys.path[:0] = json.loads(sys.argv[1]); from pathlib import Path; "
                "from web_pipeline.runner import _execute; root = Path(sys.argv[2]); run = root / 'run'; run.mkdir(); "
                "r = _execute({'id': 'unit', 'argv': ['python', '-c', sys.argv[3]], 'cwd': '.', "
                "'timeout_seconds': 60, 'environment': 'test'}, root, run); "
                "print(json.dumps({'result': r, 'log': (run / r['log']).read_text()}))")
        env = os.environ.copy()
        env.pop('VIRTUAL_ENV', None)
        env.update(changes)
        done = subprocess.run([str(self.python), '-c', code, json.dumps(sys.path), str(root), self.PROBE],
                              env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(0, done.returncode, done.stderr)
        outcome = json.loads(done.stdout)
        self.assertEqual('PASS', outcome['result']['status'], outcome)
        return env, json.loads(outcome['log'])

    def test_check_python_is_the_venv_the_engine_runs_from(self):
        _, seen = self.run_check_from_venv('by-path')
        first = seen['path'].split(os.pathsep)[0]
        shown = {'prefix': seen['prefix'], 'venv': seen['venv'], 'first_path': first}
        self.assertTrue(os.path.samefile(self.venv, seen['prefix']), shown)
        self.assertTrue(seen['venv'] and os.path.samefile(self.venv, seen['venv']), shown)
        self.assertTrue(os.path.samefile(self.python.parent, first), shown)

    def test_an_activated_venv_keeps_its_path(self):
        other = str(Path(self.temp.name) / 'activated')
        env, seen = self.run_check_from_venv('activated', VIRTUAL_ENV=other)
        self.assertEqual(other, seen['venv'])
        self.assertEqual(env.get('PATH', ''), seen['path'])


if __name__ == "__main__":
    unittest.main()
