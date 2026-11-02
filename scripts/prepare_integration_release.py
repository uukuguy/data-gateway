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


def prepare(target):
    target = Path(target).resolve()
    target.mkdir(parents=True, exist_ok=False)
    for name in ('src', 'scripts', 'config', 'engines'):
        shutil.copytree(ROOT / name, target / name,
                        ignore=shutil.ignore_patterns('.venv', '__pycache__', '*.pyc'))
    for name in ('pyproject.toml', 'uv.lock', 'README.md'):
        shutil.copy2(ROOT / name, target / name)
    # Credentials are instance-local; snapshots are immutable, read-only input files.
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
    for path in sorted((target / 'src').rglob('*')):
        if path.is_file():
            digest.update(str(path.relative_to(target)).encode() + b'\0' + path.read_bytes())
    manifest = {'source_sha256': digest.hexdigest(), 'backends': ['dameng', 'sqlite'],
                'sqlite_snapshot': value['database']['snapshot_id'],
                'dependency_lock_sha256': hashlib.sha256((target / 'uv.lock').read_bytes()).hexdigest()}
    (target / 'release.json').write_text(json.dumps(manifest, indent=2) + '\n')
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', type=Path)
    args = parser.parse_args()
    manifest = prepare(args.target)
    subprocess.run(['uv', 'sync', '--python', sys.executable, '--locked', '--extra', 'models', '--extra', 'dameng'], cwd=args.target, check=True)
    subprocess.run(['uv', 'sync', '--python', sys.executable, '--locked', '--project', 'engines/pypsa'], cwd=args.target, check=True)
    print(json.dumps({'release': str(args.target.resolve()), **manifest}))


if __name__ == '__main__':
    main()
