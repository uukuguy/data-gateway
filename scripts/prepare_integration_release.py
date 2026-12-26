#!/usr/bin/env python3
"""Freeze a local application integration release, without touching running services."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def prepare(target, *, offline_only=False):
    target = Path(target).resolve()
    target.mkdir(parents=True, exist_ok=False)
    for name in ('src', 'providers', 'scripts', 'config', 'engines'):
        shutil.copytree(ROOT / name, target / name,
                        ignore=shutil.ignore_patterns('.venv', '.cache', '__pycache__', '*.pyc'))
    for name in ('pyproject.toml', 'uv.lock', 'README.md'):
        shutil.copy2(ROOT / name, target / name)
    # Credentials are instance-local; snapshots are immutable, read-only input files.
    if not offline_only:
        private = target / 'runtime/dameng'
        private.mkdir(parents=True, mode=0o700)
        shutil.copyfile(ROOT / 'runtime/dameng/connection.json', private / 'connection.json')
        (private / 'connection.json').chmod(0o600)
    config = target / 'config/gateway.database.sqlite.json'
    value = json.loads(config.read_text())
    for key in ('data_path', 'metadata_path'):
        value['database'][key] = str((ROOT / 'config' / value['database'][key]).resolve())
    config.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    digest = hashlib.sha256()
    for package_root in ('src', 'providers'):
        for path in sorted((target / package_root).rglob('*')):
            if path.is_file():
                digest.update(str(path.relative_to(target)).encode() + b'\0' + path.read_bytes())
    from data_gateway.release_manifest import inventory
    manifest = {**inventory(target), 'source_sha256': digest.hexdigest(), 'backends': ['sqlite'] if offline_only else ['dameng', 'sqlite'],
                'sqlite_snapshot': value['database']['snapshot_id'],
                'dependency_lock_sha256': hashlib.sha256((target / 'uv.lock').read_bytes()).hexdigest()}
    (target / 'release.json').write_text(json.dumps(manifest, indent=2) + '\n')
    from data_gateway.debug_source import build_source_bundle
    build_source_bundle(target, manifest)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', type=Path)
    parser.add_argument('--offline-only', action='store_true', help='Do not stage Dameng credentials or drivers')
    args = parser.parse_args()
    from data_gateway.release_manifest import integration_code, require_checked_code, verify_build
    checked_inputs = verify_build(ROOT, lambda: integration_code(ROOT))
    manifest = prepare(args.target, offline_only=args.offline_only)
    require_checked_code(checked_inputs, manifest, integration=True)
    extras = [] if args.offline_only else ['--extra', 'dameng']
    subprocess.run(['uv', 'sync', '--python', sys.executable, '--locked', '--extra', 'models', *extras, '--no-editable'], cwd=args.target, check=True)
    subprocess.run(['uv', 'sync', '--python', sys.executable, '--locked', '--project', 'engines/pypsa'], cwd=args.target, check=True)
    from data_gateway.release_manifest import verify_release
    verify_release(args.target)
    checked = subprocess.run([str(args.target.resolve() / '.venv/bin/python'), '-I', '-m', 'data_gateway.release_check'], cwd=args.target, check=True, capture_output=True, text=True)
    from data_gateway.release_manifest import record_acceptance, verify_acceptance
    record_acceptance(args.target, json.loads(checked.stdout))
    verify_acceptance(args.target)
    manifest = json.loads((args.target / 'release.json').read_text())
    print(json.dumps({'release': str(args.target.resolve()), **manifest}))


if __name__ == '__main__':
    main()
