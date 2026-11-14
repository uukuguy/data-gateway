"""Preview and pin synthetic connection configuration without switching bindings."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import uuid

from .binding import BindingStore


def _replace(path, payload):
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('xb') as output:
            os.fchmod(output.fileno(), 0o600)
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def migrate(store, *, apply=False, expected_revision=None):
    """Pin the currently resolved synthetic source; never modify active generation.

    Preview is read-only. Applying requires its exact revision and saves the
    previous bindings document before one atomic replacement. Source database
    bytes are neither copied nor modified.
    """
    if not store._bindings_path.is_file() or not store._active_path.is_file():
        raise ValueError('Existing instance bindings and active identity are required')
    if apply:
        with (store._bindings_path.parent / 'migration.lock').open('a') as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            return _migrate(store, apply=True, expected_revision=expected_revision)
    return _migrate(store, apply=False, expected_revision=expected_revision)


def _migrate(store, *, apply, expected_revision):
    original = store._bindings_path.read_bytes()
    active = store._active_path.read_bytes()
    document = json.loads(original)
    records = document.get('bindings')
    if not isinstance(records, list):
        raise ValueError('Invalid bindings document')
    indices = [index for index, record in enumerate(records) if record.get('name') == 'synthetic']
    if len(indices) != 1:
        raise ValueError('Exactly one synthetic binding is required')
    effective = store._record('synthetic')
    if not effective or not effective.get('available'):
        raise ValueError('Synthetic configuration is unavailable; migration cannot infer paths')
    pinned = {**effective, 'binding_source': 'persisted_config'}
    revision = hashlib.sha256(original + b'\0' + active + b'\0' +
        json.dumps(pinned, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    already = records[indices[0]].get('binding_source') == 'persisted_config'
    result = {'status': 'already_pinned' if already else 'preview', 'revision': revision,
              'active': json.loads(active), 'synthetic': pinned,
              'changes_active_binding': False, 'changes_database_files': False}
    if not apply:
        return result
    if expected_revision != revision:
        raise ValueError('Binding configuration changed; preview again before applying')
    if already:
        return result
    # Guard publication inputs again immediately before the single-file commit.
    if store._bindings_path.read_bytes() != original or store._active_path.read_bytes() != active:
        raise ValueError('Binding configuration changed; preview again before applying')
    backup = store._bindings_path.with_name('bindings-before-' + revision + '.json')
    if backup.exists():
        if backup.read_bytes() != original:
            raise ValueError('Migration backup differs from preview')
    else:
        _replace(backup, original)
    records[indices[0]] = pinned
    _replace(store._bindings_path, (json.dumps(document, ensure_ascii=False, indent=2) + '\n').encode())
    return {**result, 'status': 'applied', 'backup': str(backup)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-dir', required=True)
    parser.add_argument('--repo-root', required=True)
    parser.add_argument('--apply', action='store_true', help='Apply a previously reviewed preview revision')
    parser.add_argument('--expected-revision')
    arguments = parser.parse_args()
    if arguments.apply and not arguments.expected_revision:
        parser.error('--apply requires --expected-revision from preview')
    result = migrate(BindingStore(Path(arguments.state_dir), Path(arguments.repo_root)),
                     apply=arguments.apply, expected_revision=arguments.expected_revision)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
