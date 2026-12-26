"""Bind the serialized engine's actual element keys to source and scenario identities."""
from collections import defaultdict
import json
import math
from numbers import Integral
from pathlib import Path

from .electrical_structure import STREAMS, canonical, digest, object_ref
from .model_source_tables import EQUIPMENT

VERSION = 'gateway-element-map/1'


def native_key(value):
    return int(value) if isinstance(value, Integral) else str(value)


def element_map(model, net, engine, engine_version):
    baseline = model.get('baseline', {})
    artifact = model.get('artifact_ref')
    source = model.get('source_instance', 'unregistered')
    source_model = model.get('source_model', model)
    raw = source_model.get('source_records', {})
    table_specs = ([('bus', 'bus', ()), ('line', 'line', ('from_bus', 'to_bus')),
                    ('trafo', 'transformer', ('hv_bus', 'lv_bus')), ('trafo3w', 'transformer', ('hv_bus', 'mv_bus', 'lv_bus')),
                    ('load', 'load', ('bus',)), ('sgen', 'generator', ('bus',)), ('gen', 'generator', ('bus',)),
                    ('ext_grid', 'external_grid', ('bus',)), ('switch', 'switch', ('bus', 'element'))]
                   if engine == 'pandapower' else
                   [('buses', 'bus', ()), ('lines', 'line', ('bus0', 'bus1')), ('transformers', 'transformer', ('bus0', 'bus1')),
                    ('loads', 'load', ('bus',)), ('generators', 'generator', ('bus',)), ('links', 'switch', ('bus0', 'bus1'))])
    bus_table = 'bus' if engine == 'pandapower' else 'buses'
    prepared_ids = {str(r['id']) for r in model['buses']}
    source_by_kind = defaultdict(lambda: defaultdict(list))
    for kind, records in raw.get('equipment', {}).items():
        for row in records:
            source_by_kind[kind][str(row['ID'])].append(object_ref(source, EQUIPMENT[kind], row['ID']))
    node_members = defaultdict(list)
    if 'station_buses' in model:
        for key, station in model['station_buses'].items():
            node_members[key].append(object_ref(source, station['station_table'], station['station_id']))
    elif 'node_map' in model:
        for original, computed in model['node_map'].items():
            node_members[str(computed)].append(object_ref(source, 'SG_CON_PWRGRID_P_NODE', original))
    else:
        for bus in model['buses']:
            node_members[str(bus['id'])].append(object_ref(source, 'SG_CON_PWRGRID_P_NODE', bus['id']))
    transform_sources = {str(r['id']): str(r.get('source_id', r['id'])) for r in model.get('transformers', [])}
    lines = {str(r['id']): r for r in model['lines']}
    scenario_ids = {str(r['id']) for values in model.get('scenario', {}).values() if isinstance(values, list)
                    for r in values if isinstance(r, dict) and 'id' in r}
    original_lines = {str(r['id']): r for r in source_model.get('lines', [])}
    topology = defaultdict(list)
    for link in raw.get('topology', []):
        topology[str(link['ID'])].append(link)
    elements = []
    bus_refs = {}
    bus_names = {}

    def ref(table, key):
        return 'element:' + digest([artifact, baseline.get('model_revision'), engine, table, native_key(key)])

    for table, kind, endpoint_columns in table_specs:
        frame = getattr(net, table)
        if not frame.index.is_unique:
            raise ValueError('Native model has duplicate element keys: ' + table)
        for key, row in frame.iterrows():
            key = native_key(key)
            native_id = str(row.get('name')) if engine == 'pandapower' else str(key)
            source_id = row.get('source_id')
            if source_id is not None and not (isinstance(source_id, float) and math.isnan(source_id)):
                native_id = str(source_id)
            item = {'element_ref': ref(table, key), 'element_table': table, 'element_key': key,
                    'kind': kind, 'label': str(row.get('name', key)), 'source_refs': [],
                    'origin': 'source', 'endpoints': [], 'scenario_object_id': None}
            if kind == 'bus':
                if native_id not in prepared_ids:
                    raise ValueError('Serialized bus identity is not in prepared model: ' + native_id)
                item['source_refs'] = sorted(node_members[native_id])
                item['origin'] = 'source_equivalence' if len(item['source_refs']) > 1 else 'source' if item['source_refs'] else 'transformation_internal'
                if native_id in model.get('station_buses', {}):
                    item['origin'] = 'assumed_station_voltage_bus'
                bus_refs[key] = item['element_ref']
                bus_names[key] = native_id
            elif kind == 'line':
                if native_id not in lines:
                    raise ValueError('Serialized line identity is not in prepared model: ' + native_id)
                item['source_refs'] = [object_ref(source, 'SG_DEV_ACLINE_B', native_id)]
            elif kind == 'transformer':
                original = transform_sources.get(native_id, native_id)
                item['source_refs'] = source_by_kind['transformers'].get(original, [])
                item['origin'] = 'source_transformation' if original != native_id else 'source'
            elif 'scenario' in model:
                if native_id not in scenario_ids:
                    raise ValueError('Serialized injection identity is not in scenario: ' + native_id)
                item['origin'] = 'scenario_created'
                item['scenario_object_id'] = native_id
            elif kind in {'generator', 'load'}:
                item['source_refs'] = source_by_kind['generators' if kind == 'generator' else 'loads'].get(native_id, [])
            elif kind == 'switch':
                switch_id = native_id.removeprefix('switch:')
                item['source_refs'] = source_by_kind['breakers'].get(switch_id, []) + source_by_kind['disconnectors'].get(switch_id, [])
            for column in endpoint_columns:
                if table == 'switch' and column == 'element' and row.get('et') != 'b':
                    raise ValueError('Only exported bus-bus switch mappings are supported')
                bus_key = native_key(row[column])
                if bus_key not in bus_refs:
                    raise ValueError('Native endpoint refers to an unmapped bus')
                role = {'from_bus': 'from', 'to_bus': 'to', 'hv_bus': 'hv', 'mv_bus': 'mv', 'lv_bus': 'lv',
                        'bus0': 'from', 'bus1': 'to', 'element': 'to'}.get(column, 'bus')
                endpoint = {'role': role, 'element_table': bus_table, 'element_key': bus_key,
                            'element_ref': bus_refs[bus_key], 'source_port_refs': [],
                            'source_port_mapping_status': 'unavailable_or_ambiguous'}
                item['endpoints'].append(endpoint)
            item['endpoint_role_basis'] = 'native_artifact_not_verified_source_terminal_role'
            if kind == 'line':
                # Source terminals map only when the source supplies one unambiguous node per end.
                original_line = original_lines.get(native_id)
                if original_line:
                    mapping = model.get('node_map', {})
                    for endpoint in item['endpoints']:
                        computed_node = bus_names[endpoint['element_key']]
                        candidates = []
                        for terminal in original_line.get('terminals', []):
                            links = topology[str(terminal['ID'])]
                            nodes = {str(link[k]) for link in links for k in ('FIRST_NODE_ID','SECOND_NODE_ID')
                                     if link.get(k) and set(str(link[k])) != {'0'}}
                            if len(links) == 1 and len(nodes) == 1:
                                node = next(iter(nodes))
                                if mapping.get(node, node) == computed_node:
                                    candidates.append(object_ref(source, 'SG_DEV_ACLINEEND_B', terminal['ID']))
                        if len(candidates) == 1:
                            endpoint['source_port_refs'] = candidates
                            endpoint['source_port_mapping_status'] = 'mapped'
            item['mapping_status'] = 'mapped' if item['source_refs'] or item['origin'] in {'scenario_created','transformation_internal'} else 'source_mapping_missing'
            elements.append(item)
    return {**baseline, 'schema': VERSION, 'artifact_ref': artifact, 'engine': engine, 'engine_version': engine_version,
            'mapping_rule_version': VERSION, 'scenario_revision': digest(model.get('scenario_input', model.get('scenario'))),
            'mapped_elements': len(elements), 'native_key_coverage_complete': True,
            'covered_element_tables': [table for table, _, _ in table_specs],
            'omissions_file': 'source-model.json',
            'source_mapping_missing': sum(r['mapping_status'] == 'source_mapping_missing' for r in elements),
            'elements': elements}


def calculation_structure(mapping):
    streams = {s: [] for s in STREAMS}
    for item in mapping['elements']:
        ref = item['element_ref']
        streams['devices'].append({'id': ref, 'kind': item['kind'], 'name': item['label'],
                                  'element_table': item['element_table'], 'element_key': item['element_key'],
                                  'source_refs': item['source_refs'], 'origin': item['origin'], 'station_refs': []})
        if item['kind'] == 'bus':
            streams['connectivity_nodes'].append({'id': ref, 'kind': 'calculation_bus',
                                                  'source_refs': item['source_refs'], 'origin': item['origin']})
        for endpoint in item['endpoints']:
            port = 'port:' + digest([ref, endpoint['role']])
            streams['ports'].append({'id': port, 'device_id': ref, 'role': endpoint['role'],
                                    'identity_origin': 'native_model', 'station_refs': [],
                                    'source_port_refs': endpoint['source_port_refs']})
            streams['connections'].append({'id': 'connection:' + digest([port, endpoint['element_ref']]),
                'port_id': port, 'connectivity_node_id': endpoint['element_ref'], 'kind': 'native_model_endpoint'})
        if item['mapping_status'] != 'mapped':
            streams['issues'].append({'id': 'issue:' + digest([ref, 'source_mapping_missing']),
                                     'code': 'source_mapping_missing', 'subject_ref': ref})
    return streams


def write_element_map(model, loaded, target_format, engine_version, directory):
    mapping = element_map(model, loaded, target_format, engine_version)
    path = Path(directory) / 'element-map.json'
    path.write_text(canonical(mapping))
    (Path(directory)/'calculation-structure.json').write_text(canonical(calculation_structure(mapping)))
    return {'schema': VERSION, 'file': path.name, 'sha256': hashlib_file(path),
            'native_key_coverage_complete': mapping['native_key_coverage_complete'],
            'mapped_elements': mapping['mapped_elements'], 'source_mapping_missing': mapping['source_mapping_missing']}


def hashlib_file(path):
    import hashlib
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()
