"""Parameter-bound regional resource join; no user SQL or inferred region codes."""
import hashlib
import json
from .region_members import RegionMembers
from .measurement import SourceError


def scoped_resource_page(backend, schema, subtype_table, scope, limit, offset, expected_scope_ref=None):
    backend._page_limits(limit, offset)
    identity = backend.driver.cache_identity()
    service = RegionMembers(backend, schema)
    page = service.query(scope, limit=500)
    region_ref = page['scope_ref']
    grid_ids = [m['object_ref']['object_id'] for m in page['members']]
    while page['next_offset'] is not None:
        page = service.query(scope, limit=500, offset=page['next_offset'], expected_scope_ref=region_ref)
        grid_ids.extend(m['object_ref']['object_id'] for m in page['members'])
    revision = 'resource-scope:' + hashlib.sha256(json.dumps([identity, region_ref, subtype_table], sort_keys=True).encode()).hexdigest()
    if expected_scope_ref is not None and expected_scope_ref != revision:
        raise ValueError('Resource scope or source changed; restart paging')
    subtype = backend._table(subtype_table)
    plants = backend._table(schema+'.SG_CON_PLANT_B')
    for table in [subtype, plants]:
        if not table.available:
            raise SourceError('source_not_connected', 'Regional inventory requires connected source data')
        if backend.describe_table(table.key)['primary_key'] != ['ID']:
            raise SourceError('resource_identity_ambiguous', 'Regional inventory requires unique source plant IDs')
    columns = {c['name'] for c in backend.describe_table(plants.key)['columns']}
    if 'CONNECTIVE_PG_ID' not in columns:
        raise SourceError('resource_region_missing', 'Source plant grid membership is unavailable')
    if not grid_ids:
        return {'rows': [], 'next_offset': None, 'stable_ordering': True, 'scope_ref': revision, 'total_resources': 0}
    # Keep each IN list below common database expression limits. IDs are bound, never interpolated.
    predicates = ['p."CONNECTIVE_PG_ID" IN ('+','.join('?' for _ in grid_ids[i:i+500])+')' for i in range(0,len(grid_ids),500)]
    relation = f' FROM {subtype.physical} r JOIN {plants.physical} p ON r."ID"=p."ID" WHERE ('+' OR '.join(predicates)+')'
    sql, params = backend.driver.page('SELECT r."ID" AS "ID"'+relation+' ORDER BY r."ID"', grid_ids, limit+1, offset)
    with backend.driver.session() as session:
        rows = session.read(sql, params, limit+1)
        total = int(session.read('SELECT COUNT(*) AS TOTAL'+relation,grid_ids,1)[0]['TOTAL'])
    if identity != backend.driver.cache_identity():
        raise SourceError('source_changed', 'Source changed during regional inventory query')
    return {'rows': rows[:limit], 'next_offset': offset+limit if len(rows)>limit else None,
            'stable_ordering': True, 'scope_ref': revision, 'total_resources': total}


def primary_type_summary(backend, schema, scope):
    from .source_semantics import SourceSemantics
    identity=backend.driver.cache_identity()
    service=RegionMembers(backend,schema)
    page=service.query(scope,limit=500)
    ref=page['scope_ref'];ids=[m['object_ref']['object_id'] for m in page['members']]
    while page['next_offset'] is not None:
        page=service.query(scope,limit=500,offset=page['next_offset'],expected_scope_ref=ref)
        ids.extend(m['object_ref']['object_id'] for m in page['members'])
    table=backend._table(schema+'.SG_CON_PLANT_B')
    if not table.available:
        raise SourceError('source_not_connected','Plant records are not connected')
    definition=backend.describe_table(table.key)
    if definition['primary_key']!=['ID'] or not {'PLANT_TYPE','CONNECTIVE_PG_ID'}.issubset(c['name'] for c in definition['columns']):
        raise SourceError('resource_schema_unsupported','Primary type summary requires unique plants and explicit classification')
    predicates=['"CONNECTIVE_PG_ID" IN ('+','.join('?' for _ in ids[i:i+500])+')' for i in range(0,len(ids),500)]
    where=' OR '.join(predicates) if predicates else '1=0'
    sql='SELECT "PLANT_TYPE" AS TYPE_CODE, COUNT(*) AS PLANT_COUNT FROM '+table.physical+' WHERE ('+where+') GROUP BY "PLANT_TYPE" ORDER BY "PLANT_TYPE"'
    with backend.driver.session() as session:
        rows=session.read(sql,ids,1000)
    semantics=SourceSemantics(backend,schema)
    groups=[{'classification':semantics.dictionary('SG_CON_PLANT_B','PLANT_TYPE',r['TYPE_CODE']),
             'plant_count':int(r['PLANT_COUNT'])} for r in rows]
    if identity!=backend.driver.cache_identity():
        raise SourceError('source_changed','Source changed while summarizing plant types')
    return {'groups':groups,'total_plants':sum(g['plant_count'] for g in groups),
        'groups_mutually_exclusive':True,'classification_basis':'SG_CON_PLANT_B.PLANT_TYPE',
        'region_scope_ref':ref,'operating_capacity_verified':False,'historical_membership_verified':False,
        'gaps':[{'reason':'classification_code_unresolved','message':'Some source primary classification codes are missing or inactive'}]
            if any(g['classification']['status']!='resolved' for g in groups) else [],
        'limitations':['Counts each source plant identity once by its primary type, not subtype membership',
                      'Directory counts only: inactive records retained, no installed/available capacity total inferred']}
