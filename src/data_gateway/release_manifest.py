"""Deterministic release inputs; instance secrets and mutable state are excluded."""
import hashlib
import json
from pathlib import Path

COMPONENTS = ('src', 'providers', 'scripts', 'config', 'engines')
ROOT_FILES = ('pyproject.toml', 'uv.lock', 'README.md')
IGNORED = {'.venv', '__pycache__'}


def inventory(root):
    root = Path(root)
    files = {}
    components = {}
    for name in COMPONENTS:
        digest = hashlib.sha256()
        for path in sorted((root / name).rglob('*')):
            relative = path.relative_to(root)
            if not path.is_file() or any(part in IGNORED for part in relative.parts) or path.suffix == '.pyc':
                continue
            key = relative.as_posix()
            value = hashlib.sha256(path.read_bytes()).hexdigest()
            files[key] = value
            digest.update(key.encode() + b'\0' + value.encode() + b'\n')
        components[name] = digest.hexdigest()
    for name in ROOT_FILES:
        files[name] = hashlib.sha256((root / name).read_bytes()).hexdigest()
    return {'manifest_version': 1, 'component_sha256': components, 'files_sha256': files}


def verify_release(root):
    root = Path(root)
    expected = json.loads((root / 'release.json').read_text())
    actual = inventory(root)
    if any(expected.get(key) != value for key, value in actual.items()):
        raise ValueError('Release manifest does not match packaged inputs')
    return {'status': 'passed', 'files': len(actual['files_sha256'])}


def record_acceptance(root, report):
    """Bind an installed-package check to the exact prepared release inputs."""
    root = Path(root)
    verify_release(root)
    if report.get('status') != 'passed' or any(report.get(key, {}).get('status') != 'passed' for key in ('runtime', 'resources')):
        raise ValueError('Installed acceptance did not pass')
    folder = root / 'acceptance'
    folder.mkdir(exist_ok=True)
    evidence = folder / 'installed-check.json'
    evidence.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    manifest_path = root / 'release.json'
    manifest = json.loads(manifest_path.read_text())
    manifest['acceptance'] = {
        'path': 'acceptance/installed-check.json',
        'sha256': hashlib.sha256(evidence.read_bytes()).hexdigest(),
        'inputs_sha256': hashlib.sha256(json.dumps(inventory(root), sort_keys=True).encode()).hexdigest(),
        'scope': 'offline_installed_package',
    }
    manifest['rollback'] = {
        'mechanism': 'instance_config.reload',
        'previous_release_field': 'current.json:previous_release_path',
        'configuration_backup_field': 'current.json:config_backup',
        'preserve': ['instance-id.json', 'management-token', 'connection-secrets.json',
                     'connection.json', 'providers/grid-default/active-binding.json'],
        'automatic_data_migration': False,
    }
    temporary = manifest_path.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
    temporary.replace(manifest_path)
    return manifest['acceptance']


def verify_acceptance(root):
    root = Path(root)
    verify_release(root)
    manifest = json.loads((root / 'release.json').read_text())
    acceptance = manifest.get('acceptance', {})
    if acceptance.get('path') != 'acceptance/installed-check.json':
        raise ValueError('Release acceptance evidence is missing or invalid')
    evidence = root / acceptance['path']
    if not evidence.is_file() or hashlib.sha256(evidence.read_bytes()).hexdigest() != acceptance.get('sha256'):
        raise ValueError('Release acceptance evidence checksum differs')
    digest = hashlib.sha256(json.dumps(inventory(root), sort_keys=True).encode()).hexdigest()
    if digest != acceptance.get('inputs_sha256'):
        raise ValueError('Release acceptance evidence belongs to different inputs')
    return {'status': 'passed', 'scope': acceptance['scope']}


def verify_build(root, files):
    """Run on the build host only. Return the precise checked input set for staging."""
    import os
    import subprocess
    import sys

    def snapshot(paths):
        return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in paths}

    def verification_inputs():
        # A running build must not silently mix revisions of the checks or
        # their fixtures. Build-only inputs stay outside the runtime package.
        for name in ("Makefile", "pytest.ini", "pyproject.toml"):
            if (root / name).is_file():
                yield root / name
        for folder in ("tools/gateway_verification", "tests"):
            for path in (root / folder).rglob("*"):
                if path.is_file() and path.suffix in {".lean", ".tla", ".cfg", ".py"}:
                    yield path

    before = snapshot(files())
    gate = snapshot(verification_inputs())
    # A parent process may itself be running make in preview or ignore-error mode.
    env = {k: v for k, v in os.environ.items()
           if k not in {"MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEOVERRIDES", "MAKEFILES",
                        "PYTHONOPTIMIZE", "PYTEST_ADDOPTS"}}
    subprocess.run(["make", "--no-print-directory", "check-gateway-release"], cwd=root,
                   check=True, stdout=sys.stderr, env=env)
    if not before or snapshot(files()) != before or snapshot(verification_inputs()) != gate:
        raise ValueError("Release inputs changed while running gateway verification")
    return before


def integration_code(root):
    """Only program inputs. Instance paths are rewritten separately by prepare()."""
    for name in ("src", "providers", "scripts", "engines"):
        for p in (root / name).rglob("*"):
            if (p.is_file() and p.suffix != ".pyc"
                    and not (set(p.relative_to(root).parts) & (IGNORED | {".cache"}))):
                yield p
    for name in ROOT_FILES:
        yield root / name


def require_checked_code(checked, staged, *, integration=False):
    files = staged["files_sha256"]
    if integration:
        files = {k: v for k, v in files.items() if not k.startswith("config/")}
    if not checked or files != checked:
        raise ValueError("Staged program differs from the verified source")
