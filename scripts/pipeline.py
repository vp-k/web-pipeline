"""Relocatable plugin bootstrap; adopted projects always execute their own engine.

    python "${CLAUDE_PLUGIN_ROOT}/scripts/pipeline.py" doctor
    python "${CLAUDE_PLUGIN_ROOT}/scripts/pipeline.py" adopt --target <project> --preview

Inside an adopted project use `python -m web_pipeline <command>` directly.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

PLUGIN = Path(__file__).resolve().parents[1]
BUNDLE = PLUGIN / 'kit'
MANIFEST = PLUGIN / 'kit-manifest.json'
# The Codex edition kept its own releases after this plugin split from it. Newer ones read the Codex
# session variables; every release seen (2.5 to 2.18) defaults the worker or implementer to 'codex'.
# This edition has neither: tests/test_distribution.py keeps the word out of kit/.
CODEX_ENGINE = re.compile(r"CODEX_(?:THREAD|SESSION)_ID"
                          r"|\b(?:default|worker|implementer)\s*(?::\s*str\s*)?=\s*['\"]codex['\"]")
EDITION_WARNING = ('The target runs the Codex edition of the engine. An upgrade replaces it with the Claude Code '
                   'edition, and behaviour only the Codex edition has goes away. Ask the user first; only with '
                   'their consent rerun with --apply --allow-edition-change.')


def text_digest(path: Path) -> str:
    """Matches the engine's receipts: a CRLF checkout of an LF text file is the same file."""
    data = path.read_bytes()
    return hashlib.sha256(data if b'\0' in data else data.replace(b'\r\n', b'\n')).hexdigest()


def inventory(folder: Path) -> dict[str, str]:
    result = {}
    for path in sorted(folder.rglob('*')):
        if path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction()):
            raise ValueError('Package assets must not contain links')
        if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc':
            result[path.relative_to(folder).as_posix()] = text_digest(path)
    return result


def verify_bundle() -> dict:
    if BUNDLE.is_symlink() or (hasattr(BUNDLE, 'is_junction') and BUNDLE.is_junction()):
        raise ValueError('Bundled pipeline must not be a link')
    manifest = json.loads(MANIFEST.read_text(encoding='utf-8-sig'))
    if not BUNDLE.is_dir() or not manifest.get('files'):
        raise ValueError('Bundled pipeline is missing; reinstall the plugin')
    actual = inventory(BUNDLE)
    if actual != manifest['files']:
        changed = sorted(p for p in actual.keys() | manifest['files'].keys() if actual.get(p) != manifest['files'].get(p))
        raise ValueError('Bundled pipeline inventory/hash mismatch; reinstall the plugin: ' + ', '.join(changed[:10]))
    return manifest


def execute(engine: Path, arguments: list[str]) -> int:
    # cwd pins module resolution; do not import bundled modules into a project run.
    return subprocess.run([sys.executable, '-B', '-m', 'web_pipeline', *arguments], cwd=engine).returncode


def other_edition(target: Path) -> str | None:
    """'codex' when the target's engine is the Codex edition, else None. Reads only; links are skipped."""
    engine = target / 'web_pipeline'
    try:
        if engine.is_symlink() or not engine.is_dir():
            return None
        for path in sorted(engine.glob('*.py')):
            if path.is_symlink() or not path.is_file():
                continue
            if CODEX_ENGINE.search(path.read_text(encoding='utf-8', errors='replace')):
                return 'codex'
    except OSError:
        return None
    return None


def preview_other_edition(engine: Path, arguments: list[str], edition: str) -> int:
    """Runs the engine's upgrade preview and names the other edition in its report."""
    environment = {**os.environ, 'PYTHONIOENCODING': 'utf-8'}
    completed = subprocess.run([sys.executable, '-B', '-m', 'web_pipeline', *arguments], cwd=engine, env=environment,
                               capture_output=True, text=True, encoding='utf-8', errors='replace')
    notice = {'target': edition, 'plugin': 'claude-code', 'warning': EDITION_WARNING}
    try:
        report = json.loads(completed.stdout) if completed.returncode == 0 else None
    except ValueError:
        report = None
    sys.stderr.write(completed.stderr)
    if not isinstance(report, dict):
        sys.stdout.write(completed.stdout)
        print(json.dumps({'edition': notice}, ensure_ascii=False), file=sys.stderr)
        return completed.returncode
    report['edition'] = notice
    print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_subparsers(dest='mode', required=True)
    modes.add_parser('doctor', help='plugin prerequisites and bundle integrity; not project readiness')
    adopt = modes.add_parser('adopt', help='copy the engine into a project without overwriting anything')
    adopt.add_argument('--target', required=True)
    adopt.add_argument('--preview', action='store_true')
    adopt.add_argument('--domains', help='comma-separated project.supported_domains')
    adopt.add_argument('--ci', action='store_true', help='also copy the optional CI workflow')
    adopt.add_argument('--workflow', choices=['lean', 'tracked'], help='lean (default) or tracked')
    inspect = modes.add_parser('inspect', help='read-only diagnosis of a target')
    inspect.add_argument('--target', required=True)
    upgrade = modes.add_parser('upgrade', help='managed engine preview; --apply writes with backup')
    upgrade.add_argument('--target', required=True)
    upgrade.add_argument('--baseline')
    upgrade.add_argument('--apply', action='store_true')
    upgrade.add_argument('--allow-edition-change', action='store_true',
                         help='replace a Codex edition engine; only after the user agreed')
    restore = modes.add_parser('restore', help='restore an engine upgrade transaction')
    restore.add_argument('--target', required=True)
    restore.add_argument('--transaction', required=True)
    args = parser.parse_args(argv)
    try:
        if sys.version_info < (3, 11):
            raise ValueError('Python 3.11+ is required')
        if args.mode == 'doctor':
            manifest = verify_bundle()
            missing = [name for name in ('jsonschema', 'cryptography', 'PIL') if importlib.util.find_spec(name) is None]
            if shutil.which('git') is None:
                missing.append('git')
            print(json.dumps({'status': 'BLOCKED' if missing else 'PASS', 'missing': missing,
                              'engine_version': manifest['engine_version'], 'bundle_files': len(manifest['files']),
                              'python': '.'.join(map(str, sys.version_info[:3])),
                              'scope': 'plugin prerequisites and integrity, not project readiness'}))
            return 1 if missing else 0
        verify_bundle()
        target = Path(args.target).absolute()
        for parent in [target, *target.parents]:
            if parent.is_symlink() or (hasattr(parent, 'is_junction') and parent.is_junction()):
                raise ValueError('Target must not traverse a link')
        resolved = target.resolve()
        if resolved == PLUGIN or PLUGIN in resolved.parents:
            raise ValueError('Target must be outside the installed plugin')
        forwarded = ['init' if args.mode == 'adopt' else args.mode, '--target', str(target)]
        if args.mode == 'adopt':
            if args.preview: forwarded.append('--preview')
            if args.domains: forwarded += ['--domains', args.domains]
            if args.ci: forwarded.append('--ci')
            if args.workflow: forwarded += ['--workflow', args.workflow]
        if args.mode == 'upgrade':
            if args.baseline: forwarded += ['--baseline', str(Path(args.baseline).absolute())]
            if args.apply: forwarded.append('--apply')
            edition = other_edition(target)
            if edition and args.apply and not args.allow_edition_change:
                raise ValueError('Not applied: ' + EDITION_WARNING)
            if edition and not args.apply:
                return preview_other_edition(BUNDLE, forwarded, edition)
        if args.mode == 'restore': forwarded += ['--transaction', args.transaction]
        return execute(BUNDLE, forwarded)
    except (OSError, ValueError, KeyError) as exc:
        print(json.dumps({'status': 'BLOCKED', 'error': str(exc)}), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
