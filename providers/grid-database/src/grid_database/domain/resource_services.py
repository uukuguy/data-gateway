"""Explicit resource subtypes and section definitions, shared by both DB drivers."""
from grid_database.domain.business import BusinessObjects
from data_gateway.source_errors import SourceError

RESOURCE_TYPES = {
    'storage': ('电化学储能电站', 'SG_CON_PLANT_B_EESS'),
    'solar': ('光伏电站', 'SG_CON_PLANT_B_PV'),
    'wind': ('风电场', 'SG_CON_PLANT_B_WIND'),
    'thermal': ('火电厂', 'SG_CON_PLANT_B_HEAT'),
    'hydro': ('水电厂', 'SG_CON_PLANT_B_HYDRO'),
    'nuclear': ('核电站', 'SG_CON_PLANT_B_NUCLEAR'),
    'coal': ('燃煤电厂', 'SG_CON_PLANT_B_COAL'),
    'gas': ('燃气电厂', 'SG_CON_PLANT_B_GAS'),
    'pumped_storage': ('抽水蓄能电站', 'SG_CON_PLANT_B_PUMPEDSTORAGE'),
    'solar_thermal': ('光热电站', 'SG_CON_PLANT_B_PVT'),
    'new_energy': ('新能源电厂', 'SG_CON_PLANT_B_NEWENERGY'),
}
# Units verified against SG_META_PROPERTY. Similar field names do not imply units.
RATINGS = {
    'storage': [('rated_power', 'RATED_POWER', 'MW'), ('rated_energy', 'RATED_ENERGY', 'MWh')],
    'solar': [('rated_capacity', 'CAPACITY', None), ('storage_capacity', 'ENERGY_STORAGE_CAPACITY', 'MW')],
    'wind': [('turbine_count', 'WINDTURBINE_NUM', '台')],
    'thermal': [('approved_capacity', 'CHECKED_P_MAX', 'MW')],
    'nuclear': [('approved_capacity', 'CHECKED_P_MAX', 'MW')],
    'hydro': [('guaranteed_output', 'BASE_P', 'MW'), ('average_annual_generation', 'MWH_PER_YEAR', 'MWh')],
}


class ResourceServices:
    def __init__(self, backend, schema='SG_DATACENTER'):
        self.backend, self.schema = backend, schema
        self.objects = BusinessObjects(backend, schema)

    def _table(self, kind):
        if kind not in RESOURCE_TYPES:
            raise ValueError('Unknown resource_type; use discover_power_resource_types')
        key = self.schema + '.' + RESOURCE_TYPES[kind][1]
        if not any(t.key.casefold() == key.casefold() for t in self.backend._catalog()):
            raise SourceError('resource_type_not_available', 'This resource subtype is absent from the connected catalog')
        return key

    def discover(self):
        tables = {t.key.casefold(): t for t in self.backend._catalog()}
        return {'resource_types': [{'resource_type': kind, 'name': label,
                    'available': bool(tables.get((self.schema+'.'+table).casefold()) and tables[(self.schema+'.'+table).casefold()].available),
                    'source_table': self.schema+'.'+table, 'list_tool': 'list_power_resources'}
                    for kind, (label, table) in RESOURCE_TYPES.items()],
                'types_mutually_exclusive': False,
                'limitations': ['Subtype memberships can overlap (e.g. thermal and coal); never sum inventories across types']}

    def list(self, resource_type, limit=20, offset=0, scope=None, expected_scope_ref=None):
        table = self._table(resource_type)
        if not 1 <= limit <= 100:
            raise ValueError('Resource page limit must be 1..100')
        if scope is not None:
            from grid_database.domain.resource_scope import scoped_resource_page
            page = scoped_resource_page(self.backend, self.schema, table, scope, limit, offset, expected_scope_ref)
        else:
            if expected_scope_ref is not None:
                raise ValueError('expected_scope_ref requires scope')
            page = self.backend.query_records(table, columns=['ID'], limit=limit, offset=offset)
        resources = []
        for row in page['rows']:
            matches = self.objects.find('plant', object_id=row['ID'], limit=2)['objects']
            resources.append({'resource_type': resource_type, 'source_id': row['ID'],
                'object': matches[0] if len(matches) == 1 else None,
                'identity_status': 'resolved' if len(matches) == 1 else 'unresolved_or_ambiguous',
                'source_evidence': {'table': table, 'key': {'ID': row['ID']}}})
        return {'resources': resources, 'next_offset': page['next_offset'], 'stable_ordering': page['stable_ordering'],
                'scope': scope, 'scope_ref': page.get('scope_ref'), 'total_resources': page.get('total_resources'),
                'operating_status_verified': False, 'historical_membership_verified': False,
                'detail_tool': 'get_power_resource', 'supported_resource_types': list(RESOURCE_TYPES)}

    def summary(self, scope, **arguments):
        from grid_database.domain.resource_scope import primary_type_summary
        return primary_type_summary(self.backend,self.schema,scope, **arguments)

    def get(self, object_ref):
        detail = self.objects.get(object_ref)
        if object_ref['object_type'] != 'plant':
            raise ValueError('Power resource profiles require a plant object_ref')
        if detail['object'] is None:
            raise SourceError('object_not_found', 'Resource plant identity did not resolve')
        profiles, gaps = [], list(detail['gaps'])
        for kind, (label, _) in RESOURCE_TYPES.items():
            try:
                table = self._table(kind)
            except SourceError:
                gaps.append({'reason': 'subtype_not_available', 'message': kind})
                continue
            rows = self.backend.query_records(table, filters={'ID': object_ref['object_id']}, limit=2)['rows']
            if len(rows) > 1:
                raise SourceError('resource_identity_ambiguous', 'Resource subtype identity is not unique')
            if not rows:
                continue
            row = rows[0]
            parameters = []
            for name, field, unit in RATINGS.get(kind, []):
                value = row.get(field)
                parameters.append({'parameter': name, 'source_value': value, 'unit': unit,
                    'meaning': 'Declared equipment attribute; not measured output or available capability',
                    'source_field': field})
                if value is None or unit is None:
                    gaps.append({'reason': 'parameter_missing' if value is None else 'unit_not_confirmed', 'message': kind + '.' + field})
            profiles.append({'resource_type': kind, 'label': label, 'parameters': parameters,
                'source_evidence': {'table': table, 'key': {'ID': row['ID']}}, 'source_attributes': row})
        if not profiles:
            gaps.append({'reason': 'resource_subtype_not_adapted', 'message': 'No supported subtype record found'})
        return {'object': detail['object'], 'relations': detail['relations'], 'profiles': profiles, 'gaps': gaps,
                'operating_capability_verified': False,
                'limitations': ['Not an SOC, availability, dispatch limit, generation forecast or historical state',
                               'Multiple subtype records are retained; capacities are never summed'],
                'measurement_discovery_tool': 'list_object_metrics'}

    def section(self, object_ref):
        detail = self.objects.get(object_ref)
        if object_ref['object_type'] != 'section':
            raise ValueError('Section definition requires a section object_ref')
        if detail['object'] is None:
            raise SourceError('object_not_found', 'Section identity did not resolve')
        row = detail['source_attributes']
        fields = {'description': 'COMPOSITION_DESCRIPTION', 'declared_member_count': 'MEMBER_COUNT',
                  'formula': 'FORMULA_STR', 'formula_code': 'FORMULA_CODE', 'formula_mode': 'FORMULA_MODE',
                  'effective_date': 'EFFECT_DATE', 'ineffective_date': 'DISEFFECT_DATE',
                  'state_code': 'SECTION_STATE', 'limit_reference': 'LIMITTABLE_ID'}
        return {'object': detail['object'], 'relations': detail['relations'],
                'definition': {key: {'source_value': row.get(field), 'source_field': field} for key, field in fields.items()},
                'source_evidence': detail['object']['source_evidence'], 'members': None,
                'formula_executed': False, 'transfer_limit_verified': False,
                'gaps': detail['gaps'] + [{'reason': 'section_members_not_resolved',
                    'message': 'Declared member count and description are not an equipment membership list'},
                    {'reason': 'section_calculation_not_verified', 'message': 'Formula, direction and limits are not executable in this slice'}]}
