"""Editable provisional model-selection policy; no hidden electrical equivalencing."""
import hashlib
import json
import math
from pathlib import Path


def load_rules(path):
    rules = json.loads(Path(path).read_text())
    if not isinstance(rules.get('version'), str) or not rules['version']:
        raise ValueError('Selection rules require a version')
    if rules.get('status') != 'provisional' or rules.get('default_format') != 'pandapower':
        raise ValueError('Unsupported selection rule contract')
    for profile in rules['profiles'].values():
        threshold = profile['min_ac_kv']
        if type(threshold) not in (int, float) or not math.isfinite(threshold) or threshold < 0:
            raise ValueError('Voltage thresholds must be finite and nonnegative')
    for value in rules['ac_voltage_codes'].values():
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError('Voltage dictionary values must be finite and nonnegative')
    if rules.get('dispatch_selection_enabled') or rules.get('feature_bit_selection_enabled'):
        raise ValueError('Dispatch and feature-bit adapters are not yet verified')
    if rules.get('unselected_action') != 'defer_not_delete' or rules.get('unknown_action') != 'review':
        raise ValueError('Unsupported missing-data policy')
    return rules


def evaluate(rules, profile, object_type, attributes, *, confirmed_boundary=False, confirmed_dependency=False):
    if profile not in rules['profiles']:
        raise ValueError('Unknown model profile')
    if type(confirmed_boundary) is not bool or type(confirmed_dependency) is not bool:
        raise ValueError('Relationship evidence flags must be booleans')
    digest = hashlib.sha256(json.dumps(rules, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    binding = rules['bindings'].get(object_type)
    response = {'rule_version': rules['version'], 'rule_sha256': digest, 'profile': profile,
                'decision': 'review', 'reasons': [], 'gaps': [], 'provisional': True,
                'model_complete': False, 'source_scope_verified_by_this_rule': False}
    if binding is None:
        response['gaps'].append('object_type_rule_not_implemented')
        return response
    code = attributes.get(binding['voltage_field'])
    kv = rules['ac_voltage_codes'].get(str(code)) if code is not None else None
    response.update(source_voltage_code=code, ac_kv=kv, min_ac_kv=rules['profiles'][profile]['min_ac_kv'])
    if kv is None:
        response['gaps'].append('voltage_unverified')
    if confirmed_boundary and rules['retain_confirmed_boundary']:
        response['reasons'].append('confirmed_boundary_connection')
    if confirmed_dependency and rules['retain_confirmed_dependency']:
        response['reasons'].append('confirmed_connection_dependency')
    if kv is not None and kv >= response['min_ac_kv']:
        response['reasons'].append('provisional_ac_voltage_threshold')
    if response['reasons']:
        response['decision'] = 'include_candidate'
    elif kv is not None:
        response['decision'] = 'defer'
        response['reasons'].append('below_base_threshold_requires_dependency_review')
    return response
