"""MCP access headers kept in the instance state directory.

Contracts store only a variable name. The header value is written here when an
operator pastes an access token into the workbench.
"""
import json
import os
import re
from pathlib import Path

from .atomic_files import atomic_write_json, file_lock


FORBIDDEN_ENV_PREFIXES = (
    'DATA_GATEWAY_', 'GRID_AGENT_', 'DEEPSEEK_', 'OPENAI_', 'ANTHROPIC_',
    'AWS_', 'AZURE_', 'GCP_', 'GOOGLE_', 'PYTHON', 'LD_', 'DYLD_',
    'SSH_', 'KUBE', 'DOCKER_',
)
FORBIDDEN_ENV_NAMES = frozenset({
    'PATH', 'HOME', 'USER', 'LOGNAME', 'SHELL', 'PWD', 'TMPDIR',
    'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY',
})


def validate_credential_variable(variable):
    """Ensure credential references cannot read protected host or control-plane env vars."""
    if not isinstance(variable, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,127}', variable):
        raise ValueError('credential name is invalid')
    upper = variable.upper()
    if upper in FORBIDDEN_ENV_NAMES or upper.startswith(FORBIDDEN_ENV_PREFIXES):
        raise ValueError('Credential variable references a protected host environment variable')
    return variable


def _path():
    return Path(os.getenv('DATA_GATEWAY_STATE_DIR', 'runtime')) / 'connection-secrets.json'


def lookup(variable):
    if not isinstance(variable, str) or not variable:
        return None
    validate_credential_variable(variable)
    # These two names are used by the shipped table-provider and HTTP examples.
    from_environment = variable.startswith('MCP_AUTH_') or variable in {'TABLE_MCP_AUTH', 'API_EXAMPLE_AUTH'}
    configured = os.environ.get(variable) if from_environment else None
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
    validate_credential_variable(variable)
    if not isinstance(value, str) or not value or any(character in value for character in '\r\n\x00'):
        raise ValueError('credential value is invalid')
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(path.with_suffix('.lock')):
        current = {}
        if path.is_file():
            try:
                loaded = json.loads(path.read_text())
                if isinstance(loaded, dict):
                    current = {key: item for key, item in loaded.items() if isinstance(key, str) and isinstance(item, str)}
            except (OSError, ValueError):
                current = {}
        current[variable] = value
        atomic_write_json(path, current, mode=0o600)
