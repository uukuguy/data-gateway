"""MCP access headers kept in the instance state directory.

Contracts store only a variable name. The header value is written here when an
operator pastes an access token into the workbench.
"""
import json
import os
import re
from pathlib import Path


def _path():
    return Path(os.getenv('DATA_GATEWAY_STATE_DIR', 'runtime')) / 'connection-secrets.json'


def lookup(variable):
    if not isinstance(variable, str) or not variable:
        return None
    configured = os.environ.get(variable)
    if configured:
        return configured
    path = _path()
    if not path.is_file():
        return None
    try:
        saved = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    value = saved.get(variable) if isinstance(saved, dict) else None
    return value if isinstance(value, str) and value else None


def save(variable, value):
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', variable):
        raise ValueError('credential name is invalid')
    if not isinstance(value, str) or not value or any(character in value for character in '\r\n\x00'):
        raise ValueError('credential value is invalid')
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    current = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text())
            if isinstance(loaded, dict):
                current = {key: item for key, item in loaded.items() if isinstance(key, str) and isinstance(item, str)}
        except (OSError, ValueError):
            current = {}
    current[variable] = value
    temporary = path.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(current, ensure_ascii=False))
    os.chmod(temporary, 0o600)
    temporary.replace(path)
    os.chmod(path, 0o600)
