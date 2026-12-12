"""Source regional equipment inventory; no topology or operating-state inference."""
import hashlib
import json
from grid_database.domain.business import BusinessObjects
from grid_database.domain.region_members import RegionMembers
from data_gateway.source_errors import SourceError

DIRECT = {'plant':'CONNECTIVE_PG_ID','substation':'PG_ID'}
STATION = {'generator','transformer','winding','busbar','load','storage_unit','line_end'}


class RegionInventory:
    def __init__(self, backend, schema='SG_DATACENTER'):
        self.backend,self.schema=backend,schema
        self.objects=BusinessObjects(backend,schema)

    def _table(self, kind, required):
        name=self.objects._table(kind)
        try:table=self.backend._table(name)
        except ValueError as exc:raise SourceError('source_not_connected','Required inventory table is absent') from exc
        if not table.available:
            raise SourceError('source_not_connected','Required inventory records are not connected')
        definition=self.backend.describe_table(table.key)
        if definition['primary_key']!=['ID'] or not set(required).issubset(c['name'] for c in definition['columns']):
            raise SourceError('inventory_schema_unsupported','Inventory requires unique ID and verified relationship fields')
        return table

    def list(self, scope, object_type, limit=20, offset=0, expected_scope_ref=None):
        if object_type not in set(DIRECT)|STATION|{'line'}:
            raise ValueError('Supported regional objects: plant, substation, line, generator, transformer, winding, busbar, load, storage_unit, line_end')
        self.backend._page_limits(limit,offset)
        if limit>100:raise ValueError('Regional object page limit must be 1..100')
        identity=self.backend.driver.cache_identity()
        resolver=RegionMembers(self.backend,self.schema)
        page=resolver.query(scope,limit=500)
        region_ref=page['scope_ref']
        ids=[m['object_ref']['object_id'] for m in page['members']]
        while page['next_offset'] is not None:
            page=resolver.query(scope,limit=500,offset=page['next_offset'],expected_scope_ref=region_ref)
            ids.extend(m['object_ref']['object_id'] for m in page['members'])
        revision='inventory-scope:'+hashlib.sha256(json.dumps([identity,region_ref,object_type],sort_keys=True).encode()).hexdigest()
        if expected_scope_ref is not None and expected_scope_ref!=revision:
            raise SourceError(
                'inventory_scope_changed',
                '来源、区域、对象类型或清单引用不一致。请从清单首页重新查询，续页使用该清单的 scope_ref，勿拼接旧页。',
            )
        def membership(field):
            return '('+' OR '.join(field+' IN ('+','.join('?' for _ in ids[i:i+500])+')' for i in range(0,len(ids),500))+')' if ids else '1=0'
        ambiguous_sql=None
        if object_type in DIRECT:
            field=DIRECT[object_type]
            table=self._table(object_type,['ID','NAME',field])
            where=membership('r."'+field+'"');params=ids
            rule='direct_source_grid_reference'
        else:
            fields=['START_ST_ID','END_ST_ID'] if object_type=='line' else ['ST_ID']
            table=self._table(object_type,['ID','NAME',*fields])
            stations=self._table('substation',['ID','PG_ID'])
            plants=self._table('plant',['ID','CONNECTIVE_PG_ID'])
            union=f'SELECT "ID", "PG_ID" AS GRID_ID FROM {stations.physical} UNION ALL SELECT "ID", "CONNECTIVE_PG_ID" AS GRID_ID FROM {plants.physical}'
            base='SELECT a."ID" FROM ('+union+') a WHERE a."ID" IS NOT NULL GROUP BY a."ID"'
            selected=base+' HAVING COUNT(*)=1 AND MAX(CASE WHEN '+membership('a.GRID_ID')+' THEN 1 ELSE 0 END)=1'
            ambiguous_sql=base+' HAVING COUNT(*)>1'
            inside=['r."'+f+'" IN ('+selected+')' for f in fields]
            # A collision across plant/station identity domains is excluded, never guessed.
            unambiguous=['(r."'+f+'" IS NULL OR r."'+f+'" NOT IN ('+ambiguous_sql+'))' for f in fields]
            where='('+' OR '.join(inside)+') AND '+' AND '.join(unambiguous)
            params=ids*len(fields)
            rule='any_endpoint_station_in_scope' if object_type=='line' else 'unique_parent_station_in_scope'
        relation=' FROM '+table.physical+' r WHERE '+where
        sql,bindings=self.backend.driver.page('SELECT r."ID",r."NAME"'+relation+' ORDER BY r."ID"',params,limit+1,offset)
        with self.backend.driver.session() as session:
            rows=session.read(sql,bindings,limit+1)
            total=int(session.read('SELECT COUNT(*) AS TOTAL'+relation,params,1)[0]['TOTAL'])
            ambiguous=int(session.read('SELECT COUNT(*) AS TOTAL FROM ('+ambiguous_sql+') collisions',[],1)[0]['TOTAL']) if ambiguous_sql else 0
        if identity!=self.backend.driver.cache_identity():
            raise SourceError('source_changed','Source changed during inventory query')
        return {'objects':[self.objects._object(object_type,r) for r in rows[:limit]],
            'total_objects':total,'next_offset':offset+limit if len(rows)>limit else None,
            'scope_ref':revision,'region_scope_ref':region_ref,'membership_rule':rule,
            'ambiguous_station_ids_excluded':ambiguous,'ambiguous_count_scope':'whole source station identity catalog',
            'stable_ordering':True,'operating_status_verified':False,'historical_membership_verified':False,'electrical_model_complete':False,
            'gaps':[{'reason':'station_identity_collision','message':str(ambiguous)+' source station IDs are ambiguous and excluded'}] if ambiguous else [],
            'limitations':['Source ownership inventory, not active equipment or historical membership',
                          'Lines touching the scope are included, including cross-boundary lines; no induced electrical subgraph claimed',
                          'Missing or ambiguous parent relationships cannot establish regional membership']}
