"""Persisted publication time for the external gateway contract.

The stamp changes only when the published contract changes: tool descriptions,
input and output schemas, provider selection, and runtime rules. It is not
queried_at, and it does not move for an ordinary call or a business-data change.
"""
import hashlib
import json
import os
from pathlib import Path
import tempfile
from datetime import datetime

from .contracts import CHINA, parse_time
from .gateway_contracts import selection_for
from .registered_contracts import (
    SELECTION_MEANING, full_contract_rules, provider_selection_snapshot, published_runtime_rules,
)


class ContractPublicationError(ValueError):
    """The saved publication record cannot be read. This is not 'unchanged'."""


def publication_path():
    state = Path(os.getenv('DATA_GATEWAY_STATE_DIR', 'runtime/gateway'))
    return Path(os.getenv('DATA_GATEWAY_CONTRACT_PUBLICATION_PATH', str(state / 'contract-publication.json')))


def _input_schema(tool):
    if hasattr(tool, 'inputSchema'):
        return tool.inputSchema
    return getattr(tool, 'parameters', None)


def _output_schema(tool):
    if hasattr(tool, 'outputSchema'):
        return tool.outputSchema
    return getattr(tool, 'output_schema', None)


def _data_tool_selection(runtime, name):
    tool = runtime.tools.get(name)
    if tool is None:
        return selection_for(name)
    provider_id = (tool.provider_metadata or {}).get('provider_id')
    return selection_for(name, provider_id=provider_id, declared=getattr(tool, 'selection', None) or None)


def contract_snapshot(runtime, platform_tools, instructions):
    """External contract only. Data-source listings and live availability stay out."""
    from .controlled_read import binding_contract
    tools = []
    for name in sorted(runtime.published):
        tool = runtime.tools[name]
        tools.append({
            'name': name,
            'description': tool.definition.description,
            'input_schema': tool.definition.input_schema,
            'output_schema': tool.definition.output_schema,
            'selection': _data_tool_selection(runtime, name),
            'contract': tool.contract or {},
            'operation': getattr(tool, 'operation', None) or {},
            **binding_contract(tool),
        })
    for tool in sorted(platform_tools, key=lambda item: item.name):
        tools.append({
            'name': tool.name,
            'description': tool.description,
            'input_schema': _input_schema(tool),
            'output_schema': _output_schema(tool),
            'selection': selection_for(tool.name, is_gateway=True),
            'contract': {},
            'operation': {},
        })
    return {
        'instructions': instructions or '',
        'runtime_rules': published_runtime_rules(),
        'contract_rules': full_contract_rules(),
        'selection_meaning': SELECTION_MEANING,
        'providers': provider_selection_snapshot(runtime),
        'schemas': runtime.schemas,
        'concepts': runtime.concepts,
        'tools': tools,
    }


def contract_fingerprint(runtime, platform_tools, instructions):
    payload = contract_snapshot(runtime, platform_tools, instructions)
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def _reject_symlink(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ContractPublicationError('契约发布时间必须是普通文件')


def _parse_record(path):
    _reject_symlink(path)
    if not path.exists():
        return None
    try:
        record = json.loads(path.read_text(encoding='utf-8'))
        stamp = record['contract_updated_at']
        fingerprint = record['fingerprint']
        if not isinstance(fingerprint, str) or not fingerprint:
            raise ValueError('fingerprint')
        parse_time(stamp)
    except ContractPublicationError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, KeyError, TypeError):
        return None
    return record


def read_contract_updated_at():
    """Return the stamp saved at publication. Never writes and never invents one."""
    path = publication_path()
    _reject_symlink(path)
    if not path.exists():
        raise ContractPublicationError('没有已保存的契约发布时间')
    record = _parse_record(path)
    if record is None:
        raise ContractPublicationError('已保存的契约发布时间无法读取')
    return record['contract_updated_at']


def _write_record(path, record):
    _reject_symlink(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.contract-publication-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(record, stream, ensure_ascii=False, sort_keys=True)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        Path(temporary).unlink(missing_ok=True)
        raise


def publish_contract(runtime, platform_tools, instructions):
    """Keep the saved stamp when the external contract is unchanged."""
    path = publication_path()
    fingerprint = contract_fingerprint(runtime, platform_tools, instructions)
    existing = _parse_record(path)
    admission = getattr(runtime, 'read_admission', {})
    if existing is not None and existing['fingerprint'] == fingerprint:
        stamp = existing['contract_updated_at']
        if existing.get('read_admission', {}) == admission:
            return stamp
    else:
        stamp = datetime.now(CHINA).isoformat(timespec='microseconds')
    record = {'fingerprint': fingerprint, 'contract_updated_at': stamp}
    if admission:
        record['read_admission'] = admission
    _write_record(path, record)
    return stamp
