"""Source-evidenced business identities and direct relationships shared by database drivers."""
from dataclasses import dataclass

from data_gateway.source_errors import SourceError

# Explicit source mappings, never inferred from names or identifier prefixes.
OBJECTS = {
    'weather_station': ('气象站', 'SG_COM_WEATHERSTATION_B', [('declared_near_station', 'NEAR_STATION', ('common_station',))]),
    'common_station': ('统一厂站', 'SG_CON_COMMONSUBSTATION_B', [('grid', 'CONNECTIVE_PG_ID', ('grid',))]),
    'feeder': ('配网馈线', 'SG_CON_FEEDERLINE_B', [('grid', 'GRID_ID', ('grid',)), ('start_station', 'START_ST_ID', ('substation',))]),
    'distribution_breaker': ('配网断路器', 'SG_DEV_DBREAKER_B', [('feeder', 'FEEDER_ID', ('feeder',))]),
    'distribution_transformer': ('配电变压器', 'SG_DEV_DPWRTRANSFM_B', [('feeder', 'FEEDER_ID', ('feeder',))]),
    'grid': ('电网', 'SG_CON_PWRGRID_B', [('parent_grid', 'PARENT_ID', ('grid',))]),
    'substation': ('变电站', 'SG_CON_SUBSTATION_B', [('grid', 'PG_ID', ('grid',))]),
    'plant': ('电厂', 'SG_CON_PLANT_B', [('grid', 'CONNECTIVE_PG_ID', ('grid',))]),
    'storage_unit': ('储能单元', 'SG_CON_ESUNIT_B', [('station', 'ST_ID', ('plant', 'substation'))]),
    'line_end': ('交流线路端点', 'SG_DEV_ACLINEEND_B', [('line', 'LINE_ID', ('line',)), ('station', 'ST_ID', ('substation', 'plant'))]),
    'line': ('交流线路', 'SG_DEV_ACLINE_B', [('start_station', 'START_ST_ID', ('substation', 'plant')), ('end_station', 'END_ST_ID', ('substation', 'plant'))]),
    'transformer': ('主变', 'SG_DEV_PWRTRANSFM_B', [('station', 'ST_ID', ('substation', 'plant'))]),
    'winding': ('变压器绕组', 'SG_DEV_TRANSFMWD_B', [('transformer', 'TRANSFM_ID', ('transformer',)), ('station', 'ST_ID', ('substation', 'plant'))]),
    'busbar': ('母线设备', 'SG_DEV_BUSBAR_B', [('station', 'ST_ID', ('substation', 'plant'))]),
    'generator': ('发电机', 'SG_DEV_GENERATOR_B', [('station', 'ST_ID', ('substation', 'plant'))]),
    'section': ('输电断面', 'SG_CON_SECTION_B', [('grid', 'PG_ID', ('grid',)), ('declared_grid', 'GRID_ID', ('grid',))]),
    'connection': ('电网联络线组', 'SG_CON_CONNECTIONLINE_B', [('first_grid', 'PG1', ('grid',)), ('second_grid', 'PG2', ('grid',))]),
    'load': ('负荷', 'SG_CON_LOAD_B', [('station', 'ST_ID', ('substation', 'plant'))]),
}
SERVICES = [('objects', '电网对象与关系'), ('network_model', '区域电网模型'),
            ('operation', '运行量测与统计'), ('resources', '电源与储能资源'),
            ('corridors', '输电通道与断面'), ('weather', '气象与电网关联'),
            ('forecasts', '预测与计划'), ('events', '运行事件与状态')]


@dataclass(frozen=True)
class _Mapping:
    table: str
    reason: str | None
    columns: set[str] | None = None


class BusinessObjects:
    def __init__(self, backend, schema='SG_DATACENTER'):
        self.backend, self.schema = backend, schema

    def _definition(self, kind):
        if kind not in OBJECTS:
            raise ValueError('Unknown business object type; discover supported object types first')
        return OBJECTS[kind]

    def _table(self, kind):
        return self.schema + '.' + self._definition(kind)[1]

    def _mapping(self, kind, catalog):
        key = self._table(kind).casefold()
        matches = [table for table in catalog if table.key.casefold() == key]
        if not matches:
            return _Mapping(self._table(kind), 'source_table_not_discovered')
        if len(matches) != 1:
            return _Mapping(self._table(kind), 'source_table_ambiguous')
        table = matches[0]
        if not table.available:
            return _Mapping(table.key, 'source_not_connected')
        columns = {c['name'] for c in self.backend.describe_table(table.key)['columns']}
        if not {'ID', 'NAME'}.issubset(columns):
            return _Mapping(table.key, 'object_schema_not_supported', columns)
        return _Mapping(table.key, None, columns)

    def _availability(self, kind):
        reason = self._mapping(kind, self.backend._catalog()).reason
        return reason is None, reason

    @staticmethod
    def _relation_schema(kind, relation, mappings):
        name, field, targets = relation
        columns = mappings[kind].columns
        present = field in columns if columns is not None else None
        unavailable = [{'object_type': target, 'reason': mappings[target].reason}
                       for target in targets if mappings[target].reason is not None]
        if mappings[kind].reason:
            status = 'source_unavailable'
        elif not present:
            status = 'relation_field_missing'
        elif len(unavailable) == len(targets):
            status = 'targets_unavailable'
        elif unavailable:
            status = 'targets_incomplete'
        else:
            status = 'schema_ready'
        return {'relation': name, 'source_field': field, 'target_object_types': list(targets),
                'schema_status': status, 'source_field_present': present,
                'unavailable_target_types': unavailable, 'relationship_verified': False}

    def discover(self):
        # Check each mapping once. A readable identity need not have usable links.
        catalog = self.backend._catalog()
        mappings = {kind: self._mapping(kind, catalog) for kind in OBJECTS}
        types = []
        for kind, (label, _, relations) in OBJECTS.items():
            reason = mappings[kind].reason
            available = reason is None
            relationship_edges = []
            if kind == 'substation':
                relationship_edges = [
                    {'source_field': 'PG_ID', 'target_type': 'grid', 'target_table': 'SG_CON_PWRGRID_B',
                     'target_field': 'ID', 'semantics': 'dispatch_grid_jurisdiction'},
                    {'source_field': 'REGION', 'target_type': 'region_dictionary', 'target_table': 'SG_DIC_REGION',
                     'target_field': 'CODE', 'semantics': 'administrative_region'},
                ]
            types.append({'relationship_edges': relationship_edges, 'object_type': kind, 'label': label, 'queryable': available,
                          'identity_fields': ['ID', 'NAME'], 'reason': reason, 'direct_relation_types': [r[0] for r in relations],
                          'direct_relations': [self._relation_schema(kind, r, mappings) for r in relations],
                          'find_tool': 'find_business_objects', 'detail_tool': 'get_business_object',
                          'exploration': {'tool':'describe_data_table','table':mappings[kind].table}})
        return {'services': [{'id': key, 'name': label,
                             'implementation': 'partial' if key in {'objects', 'operation', 'network_model', 'resources', 'corridors', 'weather', 'events', 'forecasts'} else 'planned',
                             'scope': ('Exact identity/name lookup, explicit relations, province/subgrid references and regional equipment inventories' if key == 'objects' else
                                       'list_object_metrics/get_metric_availability/discover_metric_sources/query_object_series: source record extents and window coverage; grid, plant, winding, storage unit and line endpoint mappings' if key == 'operation' else
                                       'get_network_connectivity: station line connections only; no as-of reconstruction or engine export' if key == 'network_model' else
                                       'discover_power_resource_types/list_power_resources/get_power_resource: 11 overlapping subtypes, optional verified regional membership, not operating capability' if key == 'resources' else
                                       'get_transfer_route_paths and section/connection definitions: market path membership, no computed section flow or limit' if key == 'corridors' else
                                       'find_weather_stations/query_grid_weather/align_grid_weather_with_metric: declared station-grid links and exact weather-time alignment; no spatial interpolation' if key == 'weather' else
                                       'query_distribution_events/summarize_distribution_outages: source events, explicit directory identity gaps and observed closed-interval unions; no reconstructed state or complete coverage' if key == 'events' else
                                       'find_transfer_routes/query_transfer_plans: exact source metric units and direction labels; slot conventions and publication history still partial' if key == 'forecasts' else
                                       'Design approved; complete business adapter not yet implemented')}
                            for key, label in SERVICES],
                'object_types': types, 'region_tools': ['discover_region_scopes', 'resolve_region_scope', 'get_region_members'], 'requested_window_verified': False,
                'search_semantics': 'Exact name/identifier filters or optional literal keyword candidates; never auto-selected',
                'limitations': ['Region directory expansion is available separately; no model-state reconstruction',
                               'Object existence does not prove measurement availability',
                               'Relations are source records, not verified electrical connectivity']}

    def _object(self, kind, row):
        return {'object_ref': {'source_instance': self.backend.source_id, 'object_type': kind, 'object_id': row['ID']},
                'name': row['NAME'], 'object_type_label': self._definition(kind)[0],
                'source_evidence': {'table': self._table(kind), 'key': {'ID': row['ID']}},
                'detail_tool': 'get_business_object',
                'exploration': {'tool':'describe_data_table','table':self._table(kind),
                                'record_filter':{'ID':row['ID']}}}

    def find(self, object_type, name=None, object_id=None, limit=20, offset=0, query=''):
        self._definition(object_type)
        self.backend._page_limits(limit, offset)
        available, reason = self._availability(object_type)
        if not available:
            raise SourceError(reason, 'Business object source is not available')
        filters = {}
        for key, value in [('NAME', name), ('ID', object_id)]:
            if value is not None:
                if not isinstance(value, str) or not value or len(value) > 256:
                    raise ValueError('Object name and identifier must be nonempty strings up to 256 characters')
                filters[key] = value
        page = self.backend.query_records(self._table(object_type), columns=['ID', 'NAME'], filters=filters, query=query,
                                          limit=limit, offset=offset)
        return {'objects': [self._object(object_type, r) for r in page['rows']],
                'next_offset': page['next_offset'], 'stable_ordering': page['stable_ordering'],
                'auto_selected': False, 'search_mode': 'literal_source_field_candidates' if query else 'exact_filters', 'name_match': 'exact', 'limitations': page['limitations']}

    def get(self, object_ref):
        if not isinstance(object_ref, dict) or set(object_ref) != {'source_instance', 'object_type', 'object_id'}:
            raise ValueError('Use the complete object_ref returned by find_business_objects')
        if object_ref['source_instance'] != self.backend.source_id:
            raise ValueError('Object reference belongs to another source instance')
        kind, identifier = object_ref['object_type'], object_ref['object_id']
        if not isinstance(kind, str) or not isinstance(identifier, str) or not identifier or len(identifier) > 256:
            raise ValueError('Invalid object reference')
        self._definition(kind)
        available, reason = self._availability(kind)
        if not available:
            raise SourceError(reason, 'Business object source is not available')
        rows = self.backend.query_records(self._table(kind), filters={'ID': identifier}, limit=2)['rows']
        if len(rows) != 1:
            return {'object': None, 'relations': [], 'gaps': [{'reason': 'object_not_found' if not rows else 'object_identity_ambiguous',
                    'message': 'Exact source object identity did not resolve to one record'}]}
        row = rows[0]
        relations, gaps = [], []
        for relation, field, target_types in self._definition(kind)[2]:
            if field not in row:
                gaps.append({'reason': 'relation_field_missing', 'message': relation, 'field': field})
                continue
            value = row[field]
            if value is None or value == '' or set(str(value)) == {'0'}:
                gaps.append({'reason': 'relation_not_provided', 'message': relation, 'field': field})
                continue
            targets, unavailable = [], []
            for target in target_types:
                ready, why = self._availability(target)
                if not ready:
                    unavailable.append({'object_type': target, 'reason': why})
                    continue
                targets.extend(self.find(target, object_id=value, limit=2)['objects'])
            status = ('ambiguous' if len(targets) > 1 else 'incomplete' if unavailable else
                      'resolved' if len(targets) == 1 else 'unresolved')
            relations.append({'relation': relation, 'status': status, 'targets': targets,
                              'unavailable_target_types': unavailable,
                              'source_evidence': {'table': self._table(kind), 'field': field, 'value': value}})
            if status != 'resolved':
                gaps.append({'reason': 'relation_' + status, 'message': relation, 'field': field})
        return {'object': self._object(kind, row), 'source_attributes': row,
                'relations': relations, 'gaps': gaps, 'electrical_topology_verified': False,
                'scope': 'Direct source relationships; no recursive region or as-of reconstruction'}

    def detail(self, object_ref):
        """Only explicit detail requests follow the extra winding → transformer hop."""
        if not isinstance(object_ref, dict) or object_ref.get('object_type') != 'winding':
            return self.get(object_ref)
        revision = self.backend.driver.cache_identity()
        data = self.get(object_ref)
        if data['object'] is None:
            return data

        def resolved(edge):
            if edge and edge['status'] == 'resolved':
                return edge['targets'][0]['object_ref']
            return None

        direct = {edge['relation']: edge for edge in data['relations']}
        winding_station = resolved(direct.get('station'))
        transformer = resolved(direct.get('transformer'))
        parent_edge = None
        parent_status = 'transformer_unresolved'
        if transformer:
            parent = self.get(transformer)
            parent_edge = next((e for e in parent['relations'] if e['relation'] == 'station'), None)
            parent_status = parent_edge['status'] if parent_edge else parent['gaps'][0]['reason']
        if self.backend.driver.cache_identity() != revision:
            raise SourceError('source_changed', '核对厂站期间来源发生变化，请重新读取绕组详情。')

        parent_station = resolved(parent_edge)
        if not winding_station or not parent_station:
            status = 'unverified'
            data['gaps'].append({'reason': 'winding_station_unverified',
                                 'message': '无法唯一核对绕组与主变的厂站，请查证两条关系后再判断归属。'})
        elif winding_station != parent_station:
            status = 'conflict'
            data['gaps'].append({'reason': 'winding_station_conflict',
                                 'message': '绕组与主变的厂站不同。请分别核对两条路径，单列待核项，避免重复汇总。'})
        else:
            status = 'consistent'
        data['station_check'] = {
            'status': status, 'auto_selected': False,
            'winding_station_ref': winding_station, 'transformer_ref': transformer,
            'transformer_station_ref': parent_station,
            'transformer_station_status': parent_status,
            'transformer_station_evidence': parent_edge['source_evidence'] if parent_edge else None,
        }
        data['scope'] = 'Direct relationships and winding/transformer station comparison only; no topology or historical inference'
        return data

    def reverse(self, object_ref, source_type, relation, limit=20, offset=0):
        target = self.get(object_ref)
        if target['object'] is None:
            return target
        candidates = [r for r in self._definition(source_type)[2]
                      if r[0] == relation and object_ref['object_type'] in r[2]]
        if len(candidates) != 1:
            raise ValueError('Choose a registered relation pointing to the target object type')
        _, field, target_types = candidates[0]
        ready, reason = self._availability(source_type)
        if not ready:
            raise SourceError(reason, 'Reverse relation source is not available')
        table = self._table(source_type)
        fields = {c['name'] for c in self.backend.describe_table(table)['columns']}
        if field not in fields:
            raise SourceError('relation_field_missing', 'Registered reverse relation field is absent')
        matches, unavailable = [], []
        for kind in target_types:
            ready, why = self._availability(kind)
            if ready:
                matches.extend(self.find(kind, object_id=object_ref['object_id'], limit=2)['objects'])
            else:
                unavailable.append({'object_type':kind, 'reason':why})
        unique = len(matches) == 1 and not unavailable
        page = self.backend.query_records(table, columns=['ID','NAME',field],
                    filters={field:object_ref['object_id']}, limit=limit, offset=offset)
        return {'object':target['object'], 'objects':[self._object(source_type,r) for r in page['rows']],
                'relation':relation, 'source_evidence':{'table':table,'field':field,'value':object_ref['object_id']},
                'next_offset':page['next_offset'], 'stable_ordering':page['stable_ordering'],
                'target_identity_unambiguous':unique, 'target_candidates':matches,
                'unavailable_target_types':unavailable,
                'gaps':[] if unique else [{'reason':'relation_target_not_unique',
                    'message':'Reverse key matches are candidates; polymorphic target identity is ambiguous or incomplete'}],
                'historical_relationship_verified':False}
