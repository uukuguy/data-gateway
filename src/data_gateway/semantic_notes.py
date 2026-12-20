"""Compact provenance.semantic_notes builder (<= 2 KB) for progressive instance knowledge."""
from __future__ import annotations

import json
from typing import Any

MAX_SEMANTIC_NOTES_BYTES = 2048


def _utf8_bytes(value: Any) -> int:
    return len(
        json.dumps(
            value,
            sort_keys=True,
            ensure_ascii=False,
            separators=(',', ':'),
            allow_nan=False,
        ).encode('utf-8')
    )


def _clean_str(value: Any, limit: int = 240) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text[:limit] if text else None


def build_semantic_notes(
    *,
    sample_seconds: int | None = None,
    timezone: str | None = 'Asia/Shanghai',
    window_semantics: str | None = 'left_closed_right_open',
    unit_convention: dict[str, Any] | None = None,
    binding_notes: list[dict[str, Any]] | None = None,
    max_bytes: int = MAX_SEMANTIC_NOTES_BYTES,
) -> dict[str, Any] | None:
    """Build a bounded provenance.semantic_notes dict strictly within max_bytes."""
    notes: dict[str, Any] = {}
    if isinstance(sample_seconds, int) and not isinstance(sample_seconds, bool) and sample_seconds > 0:
        notes['sample_seconds'] = sample_seconds
    tz = _clean_str(timezone, 64)
    if tz:
        notes['timezone'] = tz
    ws = _clean_str(window_semantics, 64)
    if ws:
        notes['window_semantics'] = ws
    if isinstance(unit_convention, dict) and unit_convention.get('domain_default'):
        conv = {
            'declared': unit_convention.get('declared'),
            'domain_default': _clean_str(str(unit_convention.get('domain_default')), 32),
            'basis': _clean_str(str(unit_convention.get('basis') or 'grid_industry_default'), 48),
        }
        if conv['domain_default']:
            notes['unit_convention'] = conv
    if isinstance(binding_notes, list) and binding_notes:
        cleaned: list[dict[str, Any]] = []
        for item in binding_notes[:12]:
            if not isinstance(item, dict):
                continue
            entry = {
                'measurement_id': _clean_str(str(item.get('measurement_id') or ''), 64),
                'kind': _clean_str(str(item.get('kind') or 'binding_resolution'), 48),
                'defined_table': _clean_str(str(item.get('defined_table') or ''), 128),
                'resolved_via': _clean_str(str(item.get('resolved_via') or 'object_type_match'), 64),
                'note': _clean_str(str(item.get('note') or ''), 200),
            }
            entry = {k: v for k, v in entry.items() if v is not None}
            if entry.get('note'):
                cleaned.append(entry)
        if cleaned:
            notes['binding_notes'] = cleaned

    if not notes:
        return None

    while _utf8_bytes(notes) > max_bytes:
        if 'binding_notes' in notes and len(notes['binding_notes']) > 1:
            notes['binding_notes'].pop()
        elif 'binding_notes' in notes:
            notes.pop('binding_notes')
        elif 'unit_convention' in notes and len(notes) > 1:
            notes.pop('unit_convention')
        else:
            break
    if _utf8_bytes(notes) > max_bytes:
        return None
    return notes
