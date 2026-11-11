"""Parameter-bound regional resource join; no user SQL or inferred region codes."""
import hashlib
import json
from grid_database.domain.region_members import RegionMembers
from data_gateway.source_errors import SourceError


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


def primary_type_summary(backend, schema, scope, member_group_ref=None, expected_summary_ref=None, limit=50, offset=0):
    from grid_database.domain.source_semantics import SourceSemantics
    from data_gateway.electrical_structure import digest, canonical
    from grid_database.domain.business import BusinessObjects
    if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
        raise ValueError('Member pages require limit 1..100 and nonnegative offset')
    if member_group_ref is not None and expected_summary_ref is None:
        raise ValueError('Members require expected_summary_ref from the summary')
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
    sql = 'SELECT "ID", "NAME", "PLANT_TYPE", "CONNECTIVE_PG_ID" FROM '+table.physical+' WHERE ('+where+') ORDER BY "ID"'
    inventory = []
    position = 0
    while True:
        paged, params = backend.driver.page(sql, ids, 5000, position)
        with backend.driver.session() as session:
            batch = session.read(paged, params, 5000)
        inventory.extend(batch)
        if len(inventory) > 500000:
            raise SourceError('resource_row_budget', 'Resource summary exceeds bounded inventory budget')
        if len(batch) < 5000:
            break
        position += 5000
    if len({row['ID'] for row in inventory}) != len(inventory):
        raise SourceError('source_changed', 'Plant identities changed during summary paging')
    summary_ref = 'resource-summary:' + digest([backend.source_id, ref, inventory])
    if expected_summary_ref is not None and expected_summary_ref != summary_ref:
        raise SourceError('resource_summary_changed', 'Inventory changed; reopen summary before reading members')
    buckets = {}
    for row in inventory:
        buckets.setdefault(canonical(row['PLANT_TYPE']), []).append(row)
    semantics = SourceSemantics(backend, schema)
    groups, selected = [], None
    for code, plants in sorted(buckets.items()):
        group_ref = 'resource-group:' + digest([summary_ref, code])
        groups.append({'classification': semantics.dictionary('SG_CON_PLANT_B', 'PLANT_TYPE', plants[0]['PLANT_TYPE']),
                       'plant_count': len(plants), 'group_ref': group_ref,
                       'members_action': {'tool': 'summarize_region_resources', 'arguments': {
                           'scope': scope, 'member_group_ref': group_ref, 'expected_summary_ref': summary_ref}}})
        if group_ref == member_group_ref:
            selected = plants
    if member_group_ref is not None and selected is None:
        raise SourceError('invalid_resource_group', 'Choose a group returned by this summary')
    membership = {}
    if selected is not None:
        objects = BusinessObjects(backend, schema)
        membership = {'members': [objects._object('plant', row) for row in selected[offset:offset+limit]],
                      'total_members': len(selected), 'returned_count': len(selected[offset:offset+limit]),
                      'next_offset': offset+limit if offset+limit < len(selected) else None,
                      'member_group_ref': member_group_ref}
    if identity!=backend.driver.cache_identity():
        raise SourceError('source_changed','Source changed while summarizing plant types')
    return {**membership, 'summary_ref':summary_ref, 'source_transaction_consistency_verified':False,
        'groups':groups,'total_plants':sum(g['plant_count'] for g in groups),
        'groups_mutually_exclusive':True,'classification_basis':'SG_CON_PLANT_B.PLANT_TYPE',
        'region_scope_ref':ref,'operating_capacity_verified':False,'historical_membership_verified':False,
        'gaps':[{'reason':'classification_code_unresolved','message':'Some source primary classification codes are missing or inactive'}]
            if any(g['classification']['status']!='resolved' for g in groups) else [],
        'limitations':['Counts each source plant identity once by its primary type, not subtype membership',
                      'Directory counts only: inactive records retained, no installed/available capacity total inferred']}
