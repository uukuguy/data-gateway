"""Source dictionaries read through ConModel, never through a database connection.

Only fixed metadata queries exist here. The public API accepts no SQL.
The existing generation cache provides bounded refresh and offline searches.
"""
from copy import deepcopy
from contextlib import contextmanager
import hashlib
import json

from .model_sources import ModelSources, IDENTIFIER, integer, stamp
from .measurement import SourceError

SERVICE = 'dcloud.model.common.ConModel'
DEFINITIONS = {
    'metrics': ('SG_SYS_MEAS_B', ['MEAS_ID','TABLE_NAME_ENG','OBJ_ID','GEN_TYPE','OWNER','NAME_CHN','DESCR','MEAS_TYPE'], ['MEAS_ID','TABLE_NAME_ENG','OBJ_ID','GEN_TYPE','OWNER'], 'NAME_CHN'),
    'tables': ('SG_META_TABLE', ['TABLE_NAME_ENG','TABLE_NAME_CHN','OBJECT_CODE','EFFECT_FLAG','NOTES'], ['TABLE_NAME_ENG'], 'TABLE_NAME_CHN'),
    'types': ('SG_META_OBJECT', ['CODE','NAME_ENG','NAME_CHN','CATEGORY','EFFECT_FLAG','NOTES','SN_LENGTH'], ['CODE'], 'NAME_CHN'),
    'fields': ('SG_META_PROPERTY', ['TABLE_NAME_ENG','PROPERTY_NAME_ENG','PROPERTY_NAME_CHN','DATA_TYPE','CONSTRAINT','MAINTENANCE_MODE','EFFECT_FLAG','NOTES'], ['TABLE_NAME_ENG','PROPERTY_NAME_ENG'], 'PROPERTY_NAME_CHN'),
}

class SourceDirectory(ModelSources):
    def __init__(self, models):
        configs=deepcopy(models.sources)
        for config in configs.values():
            config['tables']={table:{'service':SERVICE,'columns':['ID','NAME','SOURCE_CELLS']+columns}
                              for table,columns,keys,label in DEFINITIONS.values()}
        super().__init__(configs, models.root/'source-dictionaries', models.transport_factory)

    @contextmanager
    def _db(self, source):
        with super()._db(source) as db:
            db.execute("CREATE INDEX IF NOT EXISTS directory_table_codes ON objects(name,generation,json_extract(record,'$.codes.TABLE_NAME_ENG'),id)")
            db.execute("CREATE INDEX IF NOT EXISTS directory_table_values ON objects(name,generation,json_extract(record,'$.values.TABLE_NAME_ENG'),id)")
            yield db

    @staticmethod
    def _definition(kind):
        if not isinstance(kind,str) or kind not in DEFINITIONS:
            raise ValueError('kind must be tables, types, fields or metrics')
        return DEFINITIONS[kind]

    def fingerprint(self, source):
        config=self._source(source)
        identity={'source':source,'host':config['host'],'port':config.get('port',20880),
                  'origin':config['origin'],'service':SERVICE,'namespace':'SG_DB','format':1}
        return hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()

    def query(self, source, table, columns=None, filters=None, page_index=1, page_size=50, search_predicate=None):
        config=self._source(source,online=True)
        definition=next((d for d in DEFINITIONS.values() if d[0]==table),None)
        if definition is None:raise ValueError('Not a supported source dictionary')
        table,fields,keys,label=definition
        integer(page_index,'page_index',1,1000000);integer(page_size,'page_size',1,200)
        projection=','.join(('"CONSTRAINT"' if f=='CONSTRAINT' else f) for f in fields)
        request={'sql':'SELECT '+projection+' FROM SG_DB:'+table+(' WHERE '+search_predicate if search_predicate else '')+' ORDER BY '+','.join(keys),
                 'tablenameeng':table,'pageSize':page_size,'pageIndex':page_index}
        transport_config=self._transport_config(config)
        command=('invoke '+SERVICE+'.getDataListBySQL('+json.dumps(request,separators=(',',':'))+')\r\n').encode('ascii')
        packet=self._packet(self.transport_factory(transport_config)._exchange(command,timeout=transport_config.timeout_seconds))
        if str(packet['code'])!='200':raise SourceError('source_business_error',f"Dictionary request rejected: code={packet['code']}")
        data=packet.get('data')
        if isinstance(data,str):
            try:data=json.loads(data)
            except ValueError as error:raise SourceError('source_protocol_error','Invalid dictionary data') from error
        if not isinstance(data,dict) or type(data.get('count')) is not int or data['count']<0 or not isinstance(data.get('values'),list):
            raise SourceError('source_protocol_error','Invalid dictionary page/count')
        total=data['count'];cells=data['values'];offset=(page_index-1)*page_size
        if len(cells)!=min(page_size,max(0,total-offset)):
            raise SourceError('source_protocol_error','Dictionary count contradicts page')
        rows=[];normalized=[]
        for record in cells:
            if not isinstance(record,dict) or set(record)-set(fields):raise SourceError('source_protocol_error','Unexpected dictionary fields')
            values={}
            for field,cell in record.items():
                if isinstance(cell,dict):
                    if 'value' not in cell:raise SourceError('source_protocol_error','Invalid dictionary cell')
                    values[field]=cell.get('code') if cell.get('code') is not None else cell['value']
                else:values[field]=cell
            if any(not isinstance(values.get(k),str) or (not values[k] and table!='SG_SYS_MEAS_B') for k in keys) or (table=='SG_SYS_MEAS_B' and not values.get('MEAS_ID')):
                raise SourceError('source_protocol_error','Missing dictionary identifier')
            values['ID']=json.dumps([values[k] for k in keys],ensure_ascii=False,separators=(',',':')) if table=='SG_SYS_MEAS_B' else '.'.join(values[k] for k in keys)
            values['NAME']=' '.join(str(v) for v in [values.get(label),values.get('NAME_ENG')] if v is not None)
            values['SOURCE_CELLS']=deepcopy(record)
            rows.append(values)
            normalized.append({k:{'code':v,'value':v} for k,v in values.items()})
        return {'rows':rows,'source_cells':normalized,'reported_count':total,
                'next_page':page_index+1 if offset+len(rows)<total else None,'read_at':stamp()}

    def refresh(self, source, kind, max_pages=1, page_size=100, reset=False):
        table=self._definition(kind)[0]
        response=super().refresh(source,table,max_pages,page_size,reset)
        response.update(dictionary_kind=kind,service=SERVICE,method='getDataListBySQL',direct_database_access=False)
        return response

    def _source_search_fields(self, table):
        definition=next(d for d in DEFINITIONS.values() if d[0]==table)
        return definition[2], definition[3]

    def search(self, source, kind=None, query='', table=None, limit=20, offset=0, object_code=None, metric_id=None, bound_tables=None, source_lookup=False):
        if kind is None:
            return super().search(source, query=query, limit=limit, offset=offset)
        metadata_table=self._definition(kind)[0]
        filters=[]
        if table is not None:
            if kind not in {'tables','fields','metrics'} or not isinstance(table,str) or not IDENTIFIER.fullmatch(table):
                raise ValueError('table requires a valid identifier and kind tables, fields or metrics')
            filters=[{'field':'TABLE_NAME_ENG','op':'eq','value':table}]
        if object_code is not None:
            if kind not in {'tables','types','metrics'} or not isinstance(object_code,str) or not object_code or len(object_code)>256:
                raise ValueError('object_code requires kind tables, types or metrics and a bounded string')
            filters.append({'field':'OBJECT_CODE' if kind=='tables' else 'OBJ_ID' if kind=='metrics' else 'CODE','op':'eq','value':object_code})
        if metric_id is not None:
            if kind!='metrics' or not isinstance(metric_id,str) or not metric_id or len(metric_id)>256:raise ValueError('metric_id requires kind metrics and a bounded string')
            filters.append({'field':'MEAS_ID','op':'eq','value':metric_id})
        attribute_in=None
        if bound_tables is not None:
            if not isinstance(bound_tables,list) or len(bound_tables)>2000 or any(not isinstance(t,str) or not IDENTIFIER.fullmatch(t) for t in bound_tables):raise ValueError('Invalid configured directory scope')
            if kind=='types':
                with self._db(source) as db:
                    state=db.execute('SELECT * FROM state WHERE name=?',('SG_META_TABLE',)).fetchone();generation=(state['active'] or state['staging']) if state else None
                    codes=[]
                    if bound_tables:
                        records=db.execute('SELECT record FROM objects WHERE name=? AND generation=?',('SG_META_TABLE',generation))
                        codes=list({json.loads(r['record'])['values'].get('OBJECT_CODE') for r in records if json.loads(r['record'])['values'].get('TABLE_NAME_ENG') in bound_tables})
                if source_lookup and (source_lookup == 'force' or not state or not state['active'] or not state['complete']):
                    codes=[];position=0
                    while bound_tables:
                        page=self.search(source,'tables',limit=100,offset=position,bound_tables=bound_tables,source_lookup=True)
                        codes.extend(row['attributes'].get('OBJECT_CODE') for row in page['objects'])
                        position=page.get('next_offset')
                        if position is None:break
                        if position>=2000:raise SourceError('source_search_budget_exceeded','Narrow table scope for object type lookup')
                attribute_in={'CODE':[c for c in codes if isinstance(c,str)]}
            else:attribute_in={'TABLE_NAME_ENG':bound_tables}
        response=super().search(source,query,metadata_table,limit,offset,filters=filters,attribute_in=attribute_in,source_lookup=source_lookup)
        if kind=='tables':
            with self._db(source) as db:
                state=db.execute('SELECT * FROM state WHERE name=?',('SG_META_PROPERTY',)).fetchone();generation=(state['active'] or state['staging']) if state else None
                cache_key=(source,generation,state['active_updated'] if state and state['active'] else state['updated'] if state else None)
                if getattr(self,'_field_count_key',None)!=cache_key:
                    self._field_counts={r['table_name']:r['n'] for r in db.execute("SELECT json_extract(record,'$.values.TABLE_NAME_ENG') AS table_name,count(*) AS n FROM objects WHERE name=? AND generation=? GROUP BY table_name",('SG_META_PROPERTY',generation))}
                    self._field_count_key=cache_key
                complete=bool(state and state['active'] and state['complete'])
                for row in response['objects']:
                    row['field_count']=self._field_counts.get(row['attributes']['TABLE_NAME_ENG'],0) if state else None
                    row['field_count_complete']=complete
                    row['field_count_updated_at']=state['active_updated'] if state and state['active'] else state['updated'] if state else None

        if kind=='metrics':
            for row in response['objects']:
                name=str(row['attributes'].get('NAME_CHN') or '')
                unit= '1' if '功率因数' in name else None
                if unit is None and not any(word in name for word in ['率变化','变化率','百分','占比','负荷率']):
                    unit=next((u for word,u in [('无功功率','Mvar'),('有功功率','MW'),('备用容量','MW'),('频率','Hz'),('温度','℃')] if word in name),None)
                row['unit_suggestion']={'unit':unit,'basis':'engineering_inference' if unit else 'unknown','evidence':'Source metric name: '+name+'; engineering convention, no magnitude conversion applied'}
        response.update(dictionary_kind=kind,service=SERVICE,method='getDataListBySQL',
                        direct_database_access=False,table_binding_verified=False,
                        relationship_definitions='Not inferred from field names',unit_definitions='Unknown unless supplied in source definitions')
        return response
