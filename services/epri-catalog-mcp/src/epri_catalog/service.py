from .common import BaseService, ExpectedEnvironment, ExpectedRevision, ExpectedService, ExpectedSource, Result, operation
from .business import BusinessObjects
from .semantic_catalog import SemanticCatalog
from .region_members import RegionMembers
from .regions import discover_region_scopes, resolve_region_scope
from .errors import SourceError


def _code(value):
    if type(value) is int:
        return str(value)
    return value if isinstance(value, str) and value.strip() else None


def _verify_metrics(rows, filters):
    for row in rows:
        if not _code(row.get('MEAS_ID')) or not _code(row.get('OBJ_ID')):
            raise SourceError('metric_identity_invalid', 'Metric definition lacks a reusable identity')
        if any(_code(row.get(key)) != _code(value) for key, value in filters.items()):
            raise SourceError('metric_identity_mismatch', 'Database equality matched a different metric identity')


def _unit_table(backend, schema):
    key = (schema + '.SG_DIC_MEASTYPE').casefold()
    matches = [t for t in backend._catalog() if t.key.casefold() == key]
    if len(matches) != 1 or not matches[0].available:
        return None
    table = matches[0].key
    fields = {c['name'] for c in backend.describe_table(table)['columns']}
    return table if {'CODE', 'DIMENSION'} <= fields else None


class CatalogService(BaseService):
    service_name='电科院目录 MCP'
    tools=('describe_service','discover_business_objects','find_business_objects','get_business_object',
        'find_related_objects','discover_region_scopes','resolve_region_scope','get_region_members',
        'list_object_metrics','search_data_catalog','describe_data_table')

    def __init__(self,config):
        super().__init__(config)
        self.objects=BusinessObjects(self.backend,self.settings.catalog_schema)
        self.regions = RegionMembers(self.backend, self.settings.catalog_schema,
                                     service_instance=self.settings.instance_id,
                                     data_environment=self.settings.data_environment)
        self.semantic=SemanticCatalog(self.backend, published_tools=self.tools, objects=self.objects)

    @operation
    def discover_business_objects(self, *, expected_data_environment: ExpectedEnvironment=None,
            expected_source_sha256: ExpectedSource=None, expected_service_sha256: ExpectedService=None,
            expected_source_revision: ExpectedRevision=None) -> Result:
        """Discover mapped object types and available directory tables. Not measurement or model readiness."""
        return self.objects.discover()

    @operation
    def find_business_objects(self, object_type: str, name: str | None=None, object_id: str | None=None, query: str='', limit: int=20, offset: int=0, *, expected_data_environment: ExpectedEnvironment=None,
            expected_source_sha256: ExpectedSource=None, expected_service_sha256: ExpectedService=None,
            expected_source_revision: ExpectedRevision=None) -> Result:
        """Find objects by exact name/ID or literal keyword candidates. Page with next_offset. Never auto-select an ambiguous name."""
        return self.objects.find(object_type,name,object_id,limit,offset,query)

    @operation
    def get_business_object(self, object_ref: dict, *, expected_data_environment: ExpectedEnvironment=None,
            expected_source_sha256: ExpectedSource=None, expected_service_sha256: ExpectedService=None,
            expected_source_revision: ExpectedRevision=None) -> Result:
        """Read directory-only fields and declared direct relations for {source_instance,object_type,object_id}. No arbitrary row or measurement access."""
        return self.objects.get(object_ref)

    @operation
    def find_related_objects(self, object_ref: dict, source_type: str, relation: str, limit: int=20, offset: int=0, *, expected_data_environment: ExpectedEnvironment=None,
            expected_source_sha256: ExpectedSource=None, expected_service_sha256: ExpectedService=None,
            expected_source_revision: ExpectedRevision=None) -> Result:
        """Find objects pointing to object_ref using a declared relation from discover_business_objects. Source links are not verified electrical topology."""
        return self.objects.reverse(object_ref,source_type,relation,limit,offset)

    @operation
    def discover_region_scopes(self, *, expected_data_environment: ExpectedEnvironment=None,
            expected_source_sha256: ExpectedSource=None, expected_service_sha256: ExpectedService=None) -> Result:
        """List declared region scopes/aliases and statistical-basis caveats. No implicit nationwide alias."""
        return discover_region_scopes()

    @operation
    def resolve_region_scope(self, scope: str, *, expected_data_environment: ExpectedEnvironment=None,
            expected_source_sha256: ExpectedSource=None, expected_service_sha256: ExpectedService=None) -> Result:
        """Resolve an explicit approved scope name or ID; does not verify source membership or current coverage."""
        return resolve_region_scope(scope)

    @operation
    def get_region_members(self, scope: str | dict, limit: int=50, offset: int=0, expected_scope_ref: str | None=None, *, expected_data_environment: ExpectedEnvironment=None,
            expected_source_sha256: ExpectedSource=None, expected_service_sha256: ExpectedService=None,
            expected_source_revision: ExpectedRevision=None) -> Result:
        """Read current grid hierarchy members of a declared region or grid object_ref. <=500 rows/page. Pass expected_scope_ref from page one to reject changed membership, service instance or data environment. Restart from page one on change. No historical/electrical/measurement completeness claim."""
        return self.regions.query(scope,limit,offset,expected_scope_ref)

    @operation
    def list_object_metrics(self, object_ref: dict, measurement_id: str | None=None, query: str='', limit: int=50, offset: int=0, *, expected_data_environment: ExpectedEnvironment=None,
            expected_source_sha256: ExpectedSource=None, expected_service_sha256: ExpectedService=None,
            expected_source_revision: ExpectedRevision=None) -> Result:
        """List source metric definitions and units for an exact object. Source codes are retained; existence does not imply bus window availability, scale or additivity."""
        detail=self.objects.get(object_ref)
        if detail['object'] is None:
            raise SourceError(detail['gaps'][0]['reason'], 'Object must resolve uniquely before metric discovery')
        schema=self.settings.catalog_schema
        kind=object_ref['object_type']
        table=self.objects._table(kind).rsplit('.',1)[-1]
        filters={'TABLE_NAME_ENG':table}
        identities = {'storage_unit': ('0160', 'ESUNIT'), 'line_end': ('1210', 'ACLINEEND'),
                      'generator': ('1101', 'GENERATOR')}
        if kind in identities:
            code, name = identities[kind]
            defs=self.backend.query_records(schema+'.SG_META_OBJECT',columns=['CODE','NAME_ENG','EFFECT_FLAG'],filters={'CODE':code},limit=2)['rows']
            if len(defs)!=1 or _code(defs[0].get('CODE')) != code or defs[0].get('NAME_ENG')!=name or defs[0].get('EFFECT_FLAG')!='Y':
                raise SourceError('metric_object_binding_unverified','Object type binding differs from approved source mapping')
            # Generator table names are also present on grid definitions.
            if kind == 'generator':
                filters['OBJ_ID'] = code
            else:
                filters = {'OBJ_ID':code}
        if measurement_id is not None:filters['MEAS_ID']=measurement_id
        name=schema+'.SG_SYS_MEAS_B'
        allowed={'MEAS_ID','OBJ_ID','TABLE_NAME_ENG','NAME_CHN','DESCR','MEAS_TYPE'}
        columns=[c['name'] for c in self.backend.describe_table(name)['columns'] if c['name'] in allowed]
        if not {'OBJ_ID', 'MEAS_ID', *filters} <= set(columns):
            raise SourceError('metric_schema_not_supported', 'Metric definition lacks required identity or binding columns')
        page=self.backend.query_records(name,columns=columns,filters=filters,query=query,limit=limit,offset=offset)
        _verify_metrics(page['rows'], filters)
        codes = [_code(row.get('MEAS_TYPE')) for row in page['rows']]
        unit_table = _unit_table(self.backend, schema) if any(codes) else None
        units = {}
        metrics = []
        for r, code in zip(page['rows'], codes):
            if unit_table and code and code not in units:
                matches = self.backend.query_records(
                    unit_table, columns=['CODE', 'DIMENSION'], filters={'CODE': code}, limit=2
                )['rows']
                units[code] = (matches[0]['DIMENSION'] if len(matches) == 1
                               and _code(matches[0]['CODE']) == code else None)
            unit = units.get(code)
            metrics.append({'measurement_id':r['MEAS_ID'],'measurement_object_type':r['OBJ_ID'],
                'name':r.get('NAME_CHN') or r.get('DESCR'),'definition':r.get('DESCR'),'unit':unit,
                'obsolete':any('作废' in str(r.get(k) or '') for k in ('NAME_CHN','DESCR')),
                'window_data_verified':False, 'bus_binding_verified':False,
                'source_evidence':{'table':name,'key':{'OBJ_ID':r['OBJ_ID'],'MEAS_ID':r['MEAS_ID']}},
                'gaps':[] if unit else ['unit_not_confirmed']})
        return {'object':detail['object'],'metrics':metrics,'next_offset':page['next_offset'],
            'stable_ordering':page['stable_ordering'],'limitations':['Definitions are not proof of bus coverage; verify the source method and identity mapping','No implicit scaling, conversion or additivity']}

    @operation
    def search_data_catalog(self, query: str='', limit: int=20, offset: int=0, readable_only: bool=False, refresh: bool=False, *, expected_data_environment: ExpectedEnvironment=None,
            expected_source_sha256: ExpectedSource=None, expected_service_sha256: ExpectedService=None,
            expected_source_revision: ExpectedRevision=None) -> Result:
        """Search authorized physical/declared tables and business field metadata. This service exposes structures, not table records. Query permission is separately configured in query MCP."""
        if refresh:self.backend._catalog(refresh=True)
        return self.semantic.search(query,limit,offset,readable_only)

    @operation
    def describe_data_table(self, table: str, *, expected_data_environment: ExpectedEnvironment=None,
            expected_source_sha256: ExpectedSource=None, expected_service_sha256: ExpectedService=None,
            expected_source_revision: ExpectedRevision=None) -> Result:
        """Describe authorized columns, indexes and declared business links. Metadata is not evidence of measurement availability or permission in another service."""
        return self.semantic.describe(table)
