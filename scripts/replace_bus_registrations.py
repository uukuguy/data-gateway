"""Prepare a replacement document offline; never write or publish active state."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

OLD = frozenset('default.epri_' + x for x in ('bound_catalog','bound_series','bound_snapshot','measurement','source_metadata','source_series'))
NEW = frozenset('default.epri_' + x for x in ('service_discovery','measurement_data','measurement_statistics','measurement_events','measurement_similarity','measurement_quality'))


def _hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _digest(doc):
    return hashlib.sha256(json.dumps(doc,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def _sources(sources):
    result={}
    for source in sources:
        if source.startswith('python:'):
            raise ValueError('explicit bundled paths required')
        p=Path(source)
        if p.parts[-5:-1] != ('data_gateway','assets','toolsets','defaults'):
            raise ValueError('only bundled default paths permitted')
        raw=p.read_bytes(); doc=json.loads(raw); identity=doc['registration_id']
        if identity in result: raise ValueError('duplicate source registration')
        result[identity]=(raw,doc)
    return result


def replace(active, old_settings_json, new_settings_json):
    """Return candidate active document; settings JSON must be model_dump_json output.

    Preserve policy exactly, including disabled bus provider. New defaults are
    loaded by runtime, so no new saved entries are inserted.
    """
    if active['base'] != _hash(old_settings_json): raise ValueError('old base mismatch')
    old=json.loads(old_settings_json); new=json.loads(new_settings_json)
    before=_sources(old.pop('toolset_sources')); after=_sources(new.pop('toolset_sources'))
    if old != new: raise ValueError('non-source settings changed')
    if not OLD <= before.keys() or not NEW <= after.keys(): raise ValueError('expected bus defaults missing')
    if (before.keys()-OLD) != (after.keys()-NEW): raise ValueError('non-bus defaults changed')
    for key in before.keys()-OLD:
        if before[key][1].get('metadata', {}).get('provider_id') == 'epri-service-bus': raise ValueError('unexpected old bus default')
        if before[key][0] != after[key][0]: raise ValueError('non-bus contract changed')
    for key in OLD:
        if before[key][1].get('metadata',{}).get('provider_id') != 'epri-service-bus': raise ValueError('old provider mismatch')
    for key in NEW:
        if after[key][1].get('metadata',{}).get('provider_id') != 'epri-service-bus': raise ValueError('new provider mismatch')
    tools = [tool.get('name') for key in NEW for tool in after[key][1].get('tools', [])]
    if len(tools) != 24 or None in tools or len(set(tools)) != 24: raise ValueError('new tool count mismatch')
    kept=[]; found=set()
    for entry in active['entries']:
        doc=json.loads(Path(entry['path']).read_text()); identity=doc['registration_id']
        if entry.get('registration_id') != identity or entry.get('revision') != _digest(doc): raise ValueError('invalid saved revision')
        if identity in found: raise ValueError('duplicate saved registration')
        found.add(identity)
        if doc.get('metadata',{}).get('provider_id') == 'epri-service-bus':
            if identity not in OLD: raise ValueError('unexpected bus registration')
        elif identity in OLD or identity in NEW: raise ValueError('registration provider mismatch')
        else: kept.append(deepcopy(entry))
    if not OLD <= found: raise ValueError('expected saved bus registrations missing')
    result=deepcopy(active); result['base']=_hash(new_settings_json); result['entries']=kept
    return result
