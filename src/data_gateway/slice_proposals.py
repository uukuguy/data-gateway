"""Validation and controlled review storage for gateway-slice-view-proposal/1."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

from .atomic_files import atomic_write_json, file_lock

SCHEMA = 'gateway-slice-view-proposal/1'
MAX_PROPOSAL_BYTES = 32768
_FORBIDDEN_SECRET_KEYS = frozenset({'authorization', 'token', 'password', 'secret', 'api_key', 'access_token'})
_FORBIDDEN_PLAINTEXT_KEYS = frozenset({'values', 'points', 'samples', 'rows'})
_SAFE_ID_RE = re.compile(r'^[A-Za-z0-9_.:-]{1,128}$')


def _clean_str(value: Any, name: str, limit: int = 240) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{name} must be a non-empty string')
    text = value.strip()
    if len(text) > limit:
        raise ValueError(f'{name} exceeds {limit} characters')
    return text


def _scan_disallowed_content(obj: Any, path: str = '') -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if not isinstance(k, str):
                raise ValueError('Proposal object keys must be strings')
            low = k.casefold()
            if low in _FORBIDDEN_SECRET_KEYS:
                raise ValueError(f'Forbidden credential field in proposal: {path or k}')
            if low in _FORBIDDEN_PLAINTEXT_KEYS and isinstance(v, list):
                raise ValueError(f'Forbidden plaintext business series array in proposal: {path or k}')
            _scan_disallowed_content(v, f'{path}.{k}' if path else k)
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _scan_disallowed_content(item, f'{path}[{idx}]')


def validate_slice_view_proposal(
    document: Any,
    *,
    instance_id: str | None = None,
    catalog_revision: str | None = None,
    published_tools: set[str] | frozenset[str] | None = None,
) -> dict[str, Any]:
    """Validate a gateway-slice-view-proposal/1 document without auto-publishing."""
    if not isinstance(document, dict):
        raise ValueError('Proposal must be a JSON object')
    raw_bytes = json.dumps(document, ensure_ascii=False, allow_nan=False).encode('utf-8')
    if len(raw_bytes) > MAX_PROPOSAL_BYTES:
        raise ValueError(f'Proposal exceeds {MAX_PROPOSAL_BYTES} bytes')
    if document.get('schema') != SCHEMA:
        raise ValueError(f'Proposal schema must be {SCHEMA}')
    _scan_disallowed_content(document)

    exported_at = _clean_str(document.get('exported_at'), 'exported_at', 64)
    workspace = _clean_str(document.get('workspace'), 'workspace', 128)
    gateway_info = document.get('gateway')
    if not isinstance(gateway_info, dict):
        raise ValueError('gateway must be an object')
    prop_instance = _clean_str(gateway_info.get('instance_id'), 'gateway.instance_id', 128)
    prop_revision = _clean_str(gateway_info.get('catalog_revision'), 'gateway.catalog_revision', 128)
    conn_id = gateway_info.get('connection_id')
    if conn_id is not None:
        conn_id = _clean_str(conn_id, 'gateway.connection_id', 128)

    recipe = document.get('recipe')
    if not isinstance(recipe, dict):
        raise ValueError('recipe must be an object')
    recipe_id = _clean_str(recipe.get('recipe_id'), 'recipe.recipe_id', 128)
    if not _SAFE_ID_RE.fullmatch(recipe_id):
        raise ValueError('recipe.recipe_id contains unsupported characters')
    title = _clean_str(recipe.get('title'), 'recipe.title', 200)
    tool = _clean_str(recipe.get('tool'), 'recipe.tool', 128)

    anchors = recipe.get('entity_anchors')
    if not isinstance(anchors, list) or not anchors or len(anchors) > 32:
        raise ValueError('recipe.entity_anchors must contain 1–32 entries')
    for idx, anchor in enumerate(anchors):
        if not isinstance(anchor, dict):
            raise ValueError(f'recipe.entity_anchors[{idx}] must be an object')
        _clean_str(anchor.get('object_type'), f'entity_anchors[{idx}].object_type', 64)
        _clean_str(anchor.get('object_id'), f'entity_anchors[{idx}].object_id', 128)

    bindings = recipe.get('metric_bindings')
    if not isinstance(bindings, list) or not bindings or len(bindings) > 32:
        raise ValueError('recipe.metric_bindings must contain 1–32 entries')
    for idx, binding in enumerate(bindings):
        if not isinstance(binding, dict):
            raise ValueError(f'recipe.metric_bindings[{idx}] must be an object')
        _clean_str(binding.get('measurement_id'), f'metric_bindings[{idx}].measurement_id', 64)

    param_template = recipe.get('parameter_template')
    if not isinstance(param_template, dict):
        raise ValueError('recipe.parameter_template must be an object')

    hits = recipe.get('verified_hit_count')
    if type(hits) is not int or hits < 1:
        raise ValueError('recipe.verified_hit_count must be a positive integer')

    digests = recipe.get('source_receipt_digests')
    if not isinstance(digests, list) or not digests or len(digests) > 64:
        raise ValueError('recipe.source_receipt_digests must contain 1–64 entries')
    for idx, item in enumerate(digests):
        _clean_str(item, f'source_receipt_digests[{idx}]', 128)

    quirks = document.get('related_quirks', [])
    if not isinstance(quirks, list) or len(quirks) > 32:
        raise ValueError('related_quirks must be a list of up to 32 items')

    proposal_sha256 = hashlib.sha256(
        json.dumps(document, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    ).hexdigest()

    compatibility = {
        'instance_match': None if instance_id is None else (prop_instance == instance_id),
        'catalog_revision_match': None if catalog_revision is None else (prop_revision == catalog_revision),
        'tool_published': None if published_tools is None else (tool in published_tools),
    }

    return {
        'status': 'valid',
        'schema': SCHEMA,
        'proposal_id': recipe_id,
        'proposal_sha256': proposal_sha256,
        'exported_at': exported_at,
        'workspace': workspace,
        'gateway': {
            'connection_id': conn_id,
            'instance_id': prop_instance,
            'catalog_revision': prop_revision,
        },
        'title': title,
        'tool': tool,
        'compatibility': compatibility,
        'auto_published': False,
        'document': document,
    }


class SliceProposalStore:
    """Owner-only atomic JSON store for gateway-slice-view-proposal/1 submissions."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock_path = self.directory / '.proposals.lock'

    def _record_path(self, proposal_id: str) -> Path:
        if not _SAFE_ID_RE.fullmatch(proposal_id):
            raise ValueError('Invalid proposal_id')
        return self.directory / f'{proposal_id}.json'

    def submit(
        self,
        document: dict[str, Any],
        *,
        instance_id: str | None = None,
        catalog_revision: str | None = None,
        published_tools: set[str] | frozenset[str] | None = None,
    ) -> dict[str, Any]:
        validated = validate_slice_view_proposal(
            document,
            instance_id=instance_id,
            catalog_revision=catalog_revision,
            published_tools=published_tools,
        )
        now = datetime.now(timezone.utc).isoformat()
        record = {
            'proposal_id': validated['proposal_id'],
            'proposal_sha256': validated['proposal_sha256'],
            'review_status': 'pending_review',
            'submitted_at': now,
            'reviewed_at': None,
            'review_note': None,
            'compatibility': validated['compatibility'],
            'document': validated['document'],
        }
        target = self._record_path(validated['proposal_id'])
        with file_lock(self.lock_path):
            atomic_write_json(target, record, mode=0o600, indent=2, trailing_newline=True, sync_parent=True)
        return record

    def list(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        with file_lock(self.lock_path):
            for path in sorted(self.directory.glob('*.json')):
                if path.name.startswith('.'):
                    continue
                try:
                    data = json.loads(path.read_text(encoding='utf-8'))
                except (OSError, ValueError):
                    continue
                doc = data.get('document') or {}
                recipe = doc.get('recipe') or {}
                items.append({
                    'proposal_id': data.get('proposal_id'),
                    'proposal_sha256': data.get('proposal_sha256'),
                    'review_status': data.get('review_status'),
                    'submitted_at': data.get('submitted_at'),
                    'reviewed_at': data.get('reviewed_at'),
                    'review_note': data.get('review_note'),
                    'title': recipe.get('title'),
                    'tool': recipe.get('tool'),
                    'compatibility': data.get('compatibility'),
                })
        return items

    def get(self, proposal_id: str) -> dict[str, Any]:
        target = self._record_path(proposal_id)
        with file_lock(self.lock_path):
            if not target.is_file():
                raise ValueError(f'Unknown slice proposal: {proposal_id}')
            return json.loads(target.read_text(encoding='utf-8'))

    def review(self, proposal_id: str, decision: str, note: str | None = None) -> dict[str, Any]:
        if decision not in {'approved', 'rejected'}:
            raise ValueError('Review decision must be approved or rejected')
        target = self._record_path(proposal_id)
        with file_lock(self.lock_path):
            if not target.is_file():
                raise ValueError(f'Unknown slice proposal: {proposal_id}')
            record = json.loads(target.read_text(encoding='utf-8'))
            record['review_status'] = decision
            record['reviewed_at'] = datetime.now(timezone.utc).isoformat()
            record['review_note'] = note.strip()[:500] if isinstance(note, str) and note.strip() else None
            atomic_write_json(target, record, mode=0o600, indent=2, trailing_newline=True, sync_parent=True)
        return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Validate gateway-slice-view-proposal/1 JSON files.')
    sub = parser.add_subparsers(dest='command', required=True)
    val = sub.add_parser('validate', help='Validate a proposal JSON file')
    val.add_argument('path', type=Path)
    args = parser.parse_args(argv)
    if args.command == 'validate':
        doc = json.loads(args.path.read_text(encoding='utf-8'))
        res = validate_slice_view_proposal(doc)
        res.pop('document', None)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
