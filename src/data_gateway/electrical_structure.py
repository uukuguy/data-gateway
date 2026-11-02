"""Source-evidenced electrical records; no layout, state inference or bus reduction."""
from collections import Counter, defaultdict
import hashlib
import json

from .model_source_tables import EQUIPMENT

VERSION = 'electrical-source-v1.2'
STREAMS = ('devices', 'ports', 'connectivity_nodes', 'connections', 'device_relations',
           'groups', 'boundaries', 'issues')
KINDS = {'busbars': 'busbar', 'breakers': 'breaker', 'disconnectors': 'disconnector',
         'ground_disconnectors': 'ground_disconnector', 'transformers': 'transformer',
         'windings': 'winding', 'generators': 'generator', 'loads': 'load', 'line': 'line'}


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def object_ref(source, table, key):
    return 'object:' + digest([source, table, str(key)])


def model_baseline(model, source):
    """Portable content identity for the selected source, not the host file identity."""
    raw = model['source_records']
    tables = {}
    for key, rows in raw.items():
        if isinstance(rows, dict):
            for name, values in rows.items():
                tables[key + '/' + name] = {'rows': len(values or []),
                                           'sha256': digest(sorted(values or [], key=canonical)),
                                           'available': values is not None}
        else:
            tables[key] = {'rows': len(rows), 'sha256': digest(sorted(rows, key=canonical)), 'available': True}
    manifest = {'source_instance': source, 'tables': tables,
                'metadata_snapshot': model.get('source_snapshot', {}).get('metadata_snapshot'),
                'missing_tables': sorted(model['quality'].get('missing_tables', [])),
                'consistency': 'frozen_read_result; source_transaction_consistency_not_verified'}
    snapshot = digest(manifest)
    selection = digest({'scope': model['scope'], 'selection': model['selection']})
    return {'model_ref': 'grid:' + model['scope']['scope_id'],
            'model_revision': digest([snapshot, selection, model.get('adapter_version'), VERSION]),
            'source_snapshot_ref': snapshot, 'selection_ref': selection, 'source_manifest': manifest,
            'capture': model.get('capture', {'source_transaction_consistency_verified': False})}


def source_structure(model, source):
    raw = model['source_records']
    streams = {s: [] for s in STREAMS}
    links = defaultdict(list)
    for row in raw['topology']:
        links[str(row['ID'])].append(row)
    stations = {}
    devices = {}
    device_stations = defaultdict(set)
    node_stations = defaultdict(set)
    node_devices = defaultdict(set)
    actual_nodes = {str(r['ID']): r for r in raw['nodes']}
    voltage = {str(b['id']): b['vn_kv'] for b in model['buses']}
    seen_nodes = set()

    def provenance(table, key, **extra):
        return {'source_instance': source, 'table': table, 'object_id': str(key), **extra}

    def issue(code, subject, evidence=None):
        row = {'id': 'issue:' + digest([code, subject, evidence]), 'code': code,
               'subject_ref': subject, 'evidence': evidence}
        streams['issues'].append(row)
        return row['id']

    for row in raw['stations']:
        table = row.get('source_table', 'SG_CON_SUBSTATION_B')
        ref = object_ref(source, table, row['ID'])
        stations[str(row['ID'])] = ref
        streams['groups'].append({'id': ref, 'kind': 'station', 'name': row.get('NAME'),
                                  'legacy_object_ref': 'station:' + str(row['ID']),
                                  'source_ref': provenance(table, row['ID']), 'parent_id': None,
                                  'electrical_equivalent': False})

    def device(kind, table, row, station_ids):
        ref = object_ref(source, table, row['ID'])
        item = {'id': ref, 'kind': KINDS.get(kind, kind), 'source_kind': kind,
                'name': row.get('NAME'), 'legacy_object_ref': kind + ':' + str(row['ID']),
                'source_ref': provenance(table, row['ID']), 'station_refs': [],
                'in_service': {'value': None, 'verified': False}, 'quality_refs': [],
                'source_station_ids': sorted({x for x in station_ids if x and x != 'None'})}
        if kind == 'line':
            item['source_endpoints'] = {'start_station_id':row.get('START_ST_ID'), 'end_station_id':row.get('END_ST_ID'),
                                        'direction_semantics':'source_field_order; not power_flow_direction'}
        if kind in {'breakers', 'disconnectors', 'ground_disconnectors'}:
            item['switch_position'] = {'value': 'unknown', 'verified': False, 'origin': 'unverified',
                                       'observed_at': None, 'source_ref': None}
        devices[ref] = item
        for station in station_ids:
            if station in stations:
                device_stations[ref].add(stations[station])
        item['station_refs'] = sorted(device_stations[ref])
        streams['devices'].append(item)
        return ref

    line_refs = {}
    for row in raw['lines']:
        line_refs[str(row['ID'])] = device('line', 'SG_DEV_ACLINE_B', row,
                                         [str(row.get(k)) for k in ['START_ST_ID', 'END_ST_ID']])
    equipment_refs = {}
    for kind, rows in raw['equipment'].items():
        for row in rows:
            table = EQUIPMENT.get(kind, kind)
            equipment_refs[(kind, str(row['ID']))] = device(kind, table, row, [str(row.get('ST_ID'))])

    def connections(device_id, key, terminal=None):
        rows = sorted(links.get(str(key), []), key=canonical)
        if len(rows) > 1:
            devices[device_id]['quality_refs'].append(issue('ambiguous_topology_rows', device_id, {'source_id': key, 'count': len(rows)}))
        found = False
        occurrences = Counter()
        terminal_port = None
        if terminal is not None:
            terminal_port = object_ref(source, 'SG_DEV_ACLINEEND_B', terminal['ID'])
            streams['ports'].append({'id': terminal_port, 'device_id': device_id,
                'identity_origin': 'source_terminal', 'source_ref': provenance('SG_DEV_ACLINEEND_B', terminal['ID']),
                'source_slot': None, 'sequence': None, 'role': None, 'rule_version': VERSION,
                'source_station_ids': [str(terminal['ST_ID'])] if terminal.get('ST_ID') else [],
                'station_refs': [stations[str(terminal['ST_ID'])]] if str(terminal.get('ST_ID')) in stations else [],
                'quality_refs': []})
            streams['device_relations'].append({'id': 'relation:' + digest([device_id, terminal_port]),
                'kind': 'line_terminal_membership', 'parent_id': device_id, 'child_id': terminal_port,
                'child_stream': 'ports', 'electrical_connection': False})
        for row in rows:
            row_hash = digest(row)
            ordinal = occurrences[row_hash]
            occurrences[row_hash] += 1
            values = [(slot, str(row[slot])) for slot in ['FIRST_NODE_ID', 'SECOND_NODE_ID']
                      if row.get(slot) is not None and str(row[slot]).strip() and set(str(row[slot])) != {'0'}]
            if len(values) == 2 and values[0][1] == values[1][1]:
                devices[device_id]['quality_refs'].append(issue('duplicate_node_slots', device_id, row))
            if terminal_port and len(values) > 1:
                devices[device_id]['quality_refs'].append(issue('terminal_multiple_nodes', terminal_port, row))
            for slot, node in values:
                found = True
                # Distinct source rows retain their evidence, including repeated rows.
                row_identity = [str(key), row_hash, ordinal] if len(rows) > 1 else [str(key)]
                port = terminal_port or 'port:' + digest([source, device_id, row_identity, slot, VERSION])
                source_ref = provenance('SG_CON_PWRGRID_R_TOPO', key, field=slot,
                                        row_sha256=row_hash, occurrence=ordinal)
                ownership = ([stations[str(terminal['ST_ID'])]] if terminal is not None and str(terminal.get('ST_ID')) in stations
                             else [] if terminal is not None else sorted(device_stations[device_id]))
                if terminal_port is None:
                    streams['ports'].append({'id': port, 'device_id': device_id, 'identity_origin': 'derived_incidence',
                        'source_ref': source_ref, 'source_slot': slot, 'sequence': None, 'role': None,
                        'rule_version': VERSION, 'station_refs': ownership,
                        'source_station_ids': devices[device_id]['source_station_ids'], 'quality_refs': []})
                node_ref = object_ref(source, 'SG_CON_PWRGRID_P_NODE', node)
                streams['connections'].append({'id': 'connection:' + digest([port, row_identity, slot, node_ref]),
                    'port_id': port, 'connectivity_node_id': node_ref, 'kind': 'source_connection',
                    'source_ref': source_ref, 'quality_refs': []})
                node_stations[node].update(ownership)
                node_devices[node].add(device_id)
                seen_nodes.add(node)
        if not found:
            devices[device_id]['quality_refs'].append(issue('device_topology_missing', terminal_port or device_id))

    terminal_counts = Counter(str(t.get('LINE_ID')) for t in raw['terminals'])
    for key, ref in line_refs.items():
        if terminal_counts[key] != 2:
            devices[ref]['quality_refs'].append(issue('line_terminals_incomplete', ref, {'count': terminal_counts[key]}))
    for terminal in raw['terminals']:
        parent = line_refs.get(str(terminal.get('LINE_ID')))
        if parent:
            connections(parent, terminal['ID'], terminal)
    for kind, rows in raw['equipment'].items():
        for row in rows:
            ref = equipment_refs[(kind, str(row['ID']))]
            if kind != 'transformers':
                connections(ref, row['ID'])
            if kind == 'windings':
                parent = equipment_refs.get(('transformers', str(row.get('TRANSFM_ID'))))
                if parent:
                    streams['device_relations'].append({'id': 'relation:' + digest([parent, ref]),
                        'kind': 'winding_membership', 'parent_id': parent, 'child_id': ref,
                        'child_stream': 'devices', 'electrical_connection': False})
                else:
                    devices[ref]['quality_refs'].append(issue('winding_parent_missing', ref, row.get('TRANSFM_ID')))
    for node in sorted(seen_nodes):
        ref = object_ref(source, 'SG_CON_PWRGRID_P_NODE', node)
        owners = sorted(node_stations[node])
        quality = []
        if node not in actual_nodes:
            quality.append(issue('missing_source_record', ref))
        if len(owners) > 1:
            quality.append(issue('cross_station_node', ref, owners))
        streams['connectivity_nodes'].append({'id': ref, 'kind': 'connectivity_node',
            'source_ref': provenance('SG_CON_PWRGRID_P_NODE', node),
            'source_record_present': node in actual_nodes, 'nominal_kv': voltage.get(node),
            'voltage_origin': 'adjacent_equipment_consensus' if node in voltage else 'unknown_or_conflicting',
            'ownership': {'status': 'conflict' if len(owners) > 1 else 'inferred' if owners else 'unknown',
                          'station_refs': owners, 'basis': 'adjacent_source_records'}, 'quality_refs': quality})
    for table in model['quality'].get('missing_tables', []):
        issue('equipment_source_missing', None, table)
    member_counts = Counter(station for d in streams['devices'] for station in d['station_refs'])
    for group in streams['groups']:
        group['member_count'] = member_counts[group['id']]
        group['membership_basis'] = 'direct_station_devices; child_includes_composition_dependencies'
        group['expand_target'] = group['id']
    for name in STREAMS:
        streams[name].sort(key=lambda r: r['id'])
    return streams
