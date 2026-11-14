"""Prepare saved registrations for an identical configuration in a new release.

Only byte-identical bundled contract paths may move. This function does not
write live state, publish tools, or relax the runtime configuration check.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path


def relocate(active, old_settings_json, new_settings_json):
    old_hash = hashlib.sha256(old_settings_json.encode()).hexdigest()
    if active['base'] != old_hash:
        raise ValueError('Saved registrations do not match the old configuration')
    old = json.loads(old_settings_json)
    new = json.loads(new_settings_json)
    before = old.pop('toolset_sources')
    after = new.pop('toolset_sources')
    if old != new:
        raise ValueError('Configuration changed beyond bundled contract paths')
    if len(before) != len(after):
        raise ValueError('Bundled contract count changed')
    for left, right in zip(before, after):
        if left == right:
            continue
        left, right = Path(left), Path(right)
        expected = ('data_gateway', 'assets', 'toolsets', 'defaults')
        if left.parts[-5:-1] != expected or right.parts[-5:-1] != expected or left.name != right.name:
            raise ValueError('Only bundled default contract relocation is allowed')
        if left.read_bytes() != right.read_bytes():
            raise ValueError('Bundled contract content changed')
    result = deepcopy(active)
    result['base'] = hashlib.sha256(new_settings_json.encode()).hexdigest()
    return result
