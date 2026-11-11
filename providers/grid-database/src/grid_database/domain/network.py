"""Bounded source line connectivity, explicitly distinct from electrical bus reduction."""
import time
from grid_database.domain.business import BusinessObjects
from data_gateway.source_errors import SourceError


class NetworkConnectivity:
    def __init__(self, backend, schema='SG_DATACENTER', timeout=120):
        self.backend, self.schema, self.timeout = backend, schema, timeout
        self.objects = BusinessObjects(backend, schema)

    def query(self, station_refs, at_time=None, max_lines=20):
        if at_time is not None:
            raise SourceError('model_time_not_supported', 'Historical model/state reconstruction is not implemented; request the source snapshot explicitly')
        if not isinstance(station_refs, list) or not 1 <= len(station_refs) <= 10:
            raise ValueError('Select 1..10 explicit station references')
        if type(max_lines) is not int or not 1 <= max_lines <= 100:
            raise ValueError('max_lines must be 1..100')
        deadline = time.monotonic() + self.timeout
        def read(table, filters, limit):
            if time.monotonic() >= deadline:
                raise SourceError('source_timeout', 'Network query deadline exceeded')
            source = self.schema + '.' + table
            try:
                self.backend._table(source)
            except ValueError as exc:
                raise SourceError('model_source_missing', 'Required network source table was not discovered') from exc
            page = self.backend.query_records(source, filters=filters, limit=min(limit, self.backend.max_rows))
            if page['next_offset'] is not None:
                raise SourceError('model_result_limit', 'Network result exceeds bounded query; narrow the station selection')
            return page['rows']

        stations, ids = [], set()
        for ref in station_refs:
            if not isinstance(ref, dict) or ref.get('object_type') not in {'substation', 'plant'}:
                raise ValueError('Network selection requires substation or plant object references')
            detail = self.objects.get(ref)
            if detail['object'] is None:
                raise SourceError('station_not_resolved', 'Selected station identity is missing or ambiguous')
            # ST_ID has no discriminator: a collision across station types is unsafe.
            candidates = []
            for kind in ['substation', 'plant']:
                ready, _ = self.objects._availability(kind)
                if not ready:
                    raise SourceError('station_scope_unverified', 'Both station identity domains must be readable')
                candidates.extend(self.objects.find(kind, object_id=ref['object_id'], limit=2)['objects'])
            if len(candidates) != 1:
                raise SourceError('station_identity_ambiguous', 'Station identifier exists in multiple identity domains')
            if ref['object_id'] not in ids:
                stations.append(detail['object']); ids.add(ref['object_id'])
        selected = {}
        for identifier in sorted(ids):
            for field in ['START_ST_ID', 'END_ST_ID']:
                for row in read('SG_DEV_ACLINE_B', {field: identifier}, max_lines + 1):
                    if row['ID'] in selected and selected[row['ID']] != row:
                        raise SourceError('line_identity_ambiguous', 'Conflicting line records share an identifier')
                    selected[row['ID']] = row
                    if len(selected) > max_lines:
                        raise SourceError('model_result_limit', 'Too many lines; narrow the station selection')
        nodes, lines, boundary, gaps = {}, [], set(), []
        def issue(reason, identifier):
            gaps.append({'reason': reason, 'message': identifier})
        for identifier, row in sorted(selected.items()):
            terminals = []
            ends = read('SG_DEV_ACLINEEND_B', {'LINE_ID': identifier}, 10)
            if len(ends) != 2:
                issue('line_terminal_count_not_two', identifier)
            expected_stations = {row.get('START_ST_ID'), row.get('END_ST_ID')}
            if {e.get('ST_ID') for e in ends} != expected_stations:
                issue('line_station_endpoint_mismatch', identifier)
            for station in expected_stations:
                if station and set(str(station)) != {'0'} and station not in ids:
                    boundary.add(station)
            for end in ends:
                links = read('SG_CON_PWRGRID_R_TOPO', {'ID': end['ID']}, 10)
                if len(links) != 1:
                    issue('terminal_topology_missing_or_ambiguous', end['ID'])
                node_ids = set()
                for link in links:
                    for field in ['FIRST_NODE_ID', 'SECOND_NODE_ID']:
                        value = link.get(field)
                        if value and set(str(value)) != {'0'}:
                            node_ids.add(value)
                if len(node_ids) != 1:
                    issue('terminal_connection_count_not_one', end['ID'])
                for node_id in sorted(node_ids):
                    if node_id in nodes:
                        continue
                    found = read('SG_CON_PWRGRID_P_NODE', {'ID': node_id}, 2)
                    if len(found) != 1:
                        issue('connection_node_missing' if not found else 'connection_node_ambiguous', node_id)
                        continue
                    nodes[node_id] = {'id': node_id, 'source_attributes': found[0],
                                      'source_table': self.schema + '.SG_CON_PWRGRID_P_NODE'}
                terminals.append({'id': end['ID'], 'station_id': end.get('ST_ID'),
                                  'node_ids': sorted(node_ids), 'source_attributes': end,
                                  'topology_evidence': links})
            lines.append({'object': self.objects._object('line', row), 'terminals': terminals,
                          'source_attributes': row})
        return {'representation': 'station_line_connections', 'stations': stations, 'lines': lines,
                'nodes': list(nodes.values()), 'boundary_station_ids': sorted(boundary),
                'quality': {'selection_lines_not_truncated': True, 'regional_model_complete': False,
                            'electrical_bus_reduction_performed': False, 'as_of_verified': False,
                            'line_connectivity_consistent': not gaps},
                'omitted_equipment': ['station_internal_connections', 'switch_states', 'transformers', 'generators', 'loads'],
                'source_snapshot': self.backend.provenance(),
                'gaps': gaps + [{'reason': 'model_scope_partial', 'message': 'Only station-associated line connections; not a complete regional electrical model'}]}
