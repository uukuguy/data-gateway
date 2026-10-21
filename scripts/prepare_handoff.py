#!/usr/bin/env python3
"""Prepare a portable handoff; target-platform third-party wheels remain explicit."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'dist/handoff')
    args = parser.parse_args()
    output = args.output_dir.resolve()
    bundle = output / 'bundle'
    if bundle.exists():
        raise SystemExit('Choose a new output directory; existing bundles are not overwritten')
    bundle.mkdir(parents=True)
    for name in ('README.md', 'pyproject.toml', 'uv.lock'):
        shutil.copyfile(ROOT / name, bundle / name)
    ignore = shutil.ignore_patterns('__pycache__', '.cache', '*.pyc', '.DS_Store')
    for name in ('src', 'config', 'scripts', 'examples', 'docs'):
        shutil.copytree(ROOT / name, bundle / name, ignore=ignore)
    subprocess.run(['uv', 'build', '--offline', '--out-dir', str(bundle / 'wheels')], cwd=ROOT, check=True)
    subprocess.run(['uv', 'export', '--locked', '--offline', '--no-dev', '--no-emit-project', '--format', 'requirements.txt',
                    '--output-file', str(bundle / 'requirements.txt')], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
    hashes = {str(p.relative_to(bundle)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(bundle.rglob('*')) if p.is_file()}
    manifest = {'third_party_wheels_included': False, 'fully_offline_install_ready': False,
                'remaining': 'Collect dependencies matching target OS, CPU and Python using requirements.txt; see deployment runbook',
                'project_wheels': [str(p.relative_to(bundle)) for p in (bundle / 'wheels').glob('*.whl')], 'sha256': hashes}
    (bundle / 'MANIFEST.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    archive = output / 'data-gateway-handoff.tar.gz'
    with tarfile.open(archive, 'w:gz') as handle:
        handle.add(bundle, arcname='data-gateway')
    print(json.dumps({'archive': str(archive), 'files': len(hashes), 'fully_offline_install_ready': False}, ensure_ascii=False))


if __name__ == '__main__':
    main()
