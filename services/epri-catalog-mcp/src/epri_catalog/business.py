"""Source-evidenced business identities and direct relationships shared by database drivers."""
from dataclasses import dataclass

from .errors import SourceError

# The same column is used by find(object_id=...) for all registered targets.
OBJECT_ID_FIELD = 'ID'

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


def _identifier(raw, expected=None):
    """Keep text verbatim. Integer keys have a lossless decimal wire form."""
    value = str(raw) if type(raw) is int else raw
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise SourceError('object_identity_invalid', 'Source identifier cannot form a reusable object reference')
    if expected is not None and value != expected:
        raise SourceError('object_identity_mismatch', 'Database equality matched a different object identifier')
    return value


class BusinessObjects:
    def __init__(self, backend, schema='SG_DATACENTER'):
        self.backend, self.schema = backend, schema

    def _definition(self, kind):
        if kind not in OBJECTS:
            raise ValueError('Unknown business object type; discover supported object types first')
        return OBJECTS[kind]

    def _table(self, kind):
        return self.schema + '.' + self._definition(kind)[1]

    def registered_tables(self, catalog):
        """Resolve declared rules to unique visible table names without reading rows."""
        by_key = {}
        for table in catalog:
            key = table.key.casefold()
            by_key[key] = table.key if key not in by_key else None
        return {kind: actual for kind in OBJECTS
                if (actual := by_key.get(self._table(kind).casefold())) is not None}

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
        return {'relation': name, 'source_field': field, 'target_field': OBJECT_ID_FIELD, 'target_object_types': list(targets),
                'schema_status': status, 'source_field_present': present,
                'unavailable_target_types': unavailable, 'relationship_verified': False}

    def discover(self):
        # Check each mapping once. A readable identity need not have usable links.
        # A Dameng connection identity does not change when the schema changes.
        catalog = self.backend._catalog(refresh=self.backend.driver.name == 'dameng')
        mappings = {kind: self._mapping(kind, catalog) for kind in OBJECTS}
        types = []
        for kind, (label, _, relations) in OBJECTS.items():
            reason = mappings[kind].reason
            available = reason is None
            types.append({'object_type': kind, 'label': label, 'queryable': available,
                          'identity_fields': [OBJECT_ID_FIELD, 'NAME'], 'reason': reason, 'direct_relation_types': [r[0] for r in relations],
                          'direct_relations': [self._relation_schema(kind, r, mappings) for r in relations],
                          'find_tool': 'find_business_objects', 'detail_tool': 'get_business_object',
                          'exploration': {'tool':'describe_data_table','table':mappings[kind].table}})
        return {'object_types': types, 'measurement_availability_verified': False,
                'limitations': ['Directory identities and declared relations only; not electrical connectivity']}

    def _require_table(self, kind):
        mapping = self._mapping(kind, self.backend._catalog())
        if mapping.reason:
            raise SourceError(mapping.reason, 'Business object source is not available')
        return mapping.table

    def _object(self, kind, row, table, expected=None):
        return {'object_ref': {'source_instance': self.backend.source_id, 'object_type': kind, 'object_id': _identifier(row['ID'], expected)},
                'name': row['NAME'], 'object_type_label': self._definition(kind)[0],
                'source_evidence': {'table': table, 'key': {'ID': row['ID']}},
                'detail_tool': 'get_business_object',
                'exploration': {'tool':'describe_data_table','table':table,
                                'record_filter':{'ID':row['ID']}}}

    def find(self, object_type, name=None, object_id=None, limit=20, offset=0, query=''):
        self._definition(object_type)
        self.backend._page_limits(limit, offset)
        table = self._require_table(object_type)
        filters = {}
        for key, value in [('NAME', name), (OBJECT_ID_FIELD, object_id)]:
            if value is not None:
                if not isinstance(value, str) or not value or len(value) > 256:
                    raise ValueError('Object name and identifier must be nonempty strings up to 256 characters')
                filters[key] = value
        page = self.backend.query_records(table, columns=['ID', 'NAME'], filters=filters, query=query,
                                          limit=limit, offset=offset)
        return {'objects': [self._object(object_type, r, table, object_id) for r in page['rows']],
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
        table = self._require_table(kind)
        allowed = {'ID', 'NAME', 'ST_ID', 'PG_ID', 'CONNECTIVE_PG_ID', 'PARENT_ID', 'VOLTAGE_TYPE'} | {r[1] for r in self._definition(kind)[2]}
        columns = [c['name'] for c in self.backend.describe_table(table)['columns'] if c['name'] in allowed]
        rows = self.backend.query_records(table, columns=columns, filters={'ID': identifier}, limit=2)['rows']
        if len(rows) != 1:
            return {'object': None, 'relations': [], 'gaps': [{'reason': 'object_not_found' if not rows else 'object_identity_ambiguous',
                    'message': 'Exact source object identity did not resolve to one record'}]}
        row = rows[0]
        current = self._object(kind, row, table, identifier)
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
            try:
                target_id = _identifier(value)
                for target in target_types:
                    ready, why = self._availability(target)
                    if not ready:
                        unavailable.append({'object_type': target, 'reason': why})
                        continue
                    targets.extend(self.find(target, object_id=target_id, limit=2)['objects'])
            except SourceError as exc:
                if exc.reason not in ('object_identity_invalid', 'object_identity_mismatch'):
                    raise
                gaps.append({'reason': exc.reason.replace('object_', 'relation_'),
                             'message': relation, 'field': field})
                continue
            status = ('ambiguous' if len(targets) > 1 else 'incomplete' if unavailable else
                      'resolved' if len(targets) == 1 else 'unresolved')
            relations.append({'relation': relation, 'status': status, 'targets': targets,
                              'unavailable_target_types': unavailable,
                              'source_evidence': {'table': table, 'field': field, 'value': value}})
            if status != 'resolved':
                gaps.append({'reason': 'relation_' + status, 'message': relation, 'field': field})
        return {'object': current, 'source_attributes': row,
                'relations': relations, 'gaps': gaps, 'electrical_topology_verified': False,
                'scope': 'Direct source relationships; no recursive region or as-of reconstruction'}

    def reverse(self, object_ref, source_type, relation, limit=20, offset=0):
        target = self.get(object_ref)
        if target['object'] is None:
            return target
        candidates = [r for r in self._definition(source_type)[2]
                      if r[0] == relation and object_ref['object_type'] in r[2]]
        if len(candidates) != 1:
            raise ValueError('Choose a registered relation pointing to the target object type')
        _, field, target_types = candidates[0]
        table = self._require_table(source_type)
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
        for row in page['rows']:
            _identifier(row[field], object_ref['object_id'])
        return {'object':target['object'], 'objects':[self._object(source_type, r, table) for r in page['rows']],
                'relation':relation, 'source_evidence':{'table':table,'field':field,'value':object_ref['object_id']},
                'next_offset':page['next_offset'], 'stable_ordering':page['stable_ordering'],
                'target_identity_unambiguous':unique, 'target_candidates':matches,
                'unavailable_target_types':unavailable,
                'gaps':[] if unique else [{'reason':'relation_target_not_unique',
                    'message':'Reverse key matches are candidates; polymorphic target identity is ambiguous or incomplete'}],
                'historical_relationship_verified':False}
