"""Point a temporary database gateway at the binding file startup will read."""
import json
import os
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch


def write_saved_binding(root, database):
    """Write config/gateway.database.<driver>.json for this temp repo. Paths are absolute."""
    if not isinstance(database, dict):
        return None
    root = Path(root)
    driver = database.get('driver')
    filename = 'gateway.database.dameng.json' if driver == 'dameng' else 'gateway.database.sqlite.json'
    payload = dict(database)
    keys = ('data_path', 'metadata_path') if driver == 'sqlite' else ('credentials_file', 'jdbc_jar')
    if driver == 'sqlite':
        data = payload.get('data_path') or payload.get('metadata_path')
        meta = payload.get('metadata_path') or data
        payload['data_path'] = data
        payload['metadata_path'] = meta
    for key in keys:
        value = payload.get(key)
        if not isinstance(value, str) or not value:
            continue
        path = Path(value)
        payload[key] = str(path if path.is_absolute() else (root / path).resolve())
    config_dir = root / 'config'
    config_dir.mkdir(exist_ok=True)
    path = config_dir / filename
    path.write_text(json.dumps({'database': payload}))
    return path


@contextmanager
def isolated_state(root, name='gateway-state'):
    """One state directory per gateway, not the shared runtime/ binding."""
    directory = Path(root) / name
    directory.mkdir(parents=True, exist_ok=True)
    with patch.dict(os.environ, {'DATA_GATEWAY_STATE_DIR': str(directory)}):
        yield directory
