"""Synthetic offline source for production-adapter acceptance, never real data."""
from contextlib import contextmanager
from datetime import datetime,timedelta
import json
from pathlib import Path
import socket
import sqlite3
from unittest.mock import patch

SOURCE='synthetic-fixture-models'
BASE='SG_CON_PWRGRID_B'
TABLE='SG_CON_PWRGRID_H1_MEA_2020'
SERVICE='dcloud.model.common.ConModel'


def build(root):
    from epri_service_bus.source_directory import DEFINITIONS
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    path=root/'synthetic-source.sqlite'
    if path.exists():return
    with sqlite3.connect(path) as db:
        db.execute(f'CREATE TABLE {BASE} (ID TEXT, NAME TEXT, DATASOURCE_ID TEXT)')
        db.executemany(f'INSERT INTO {BASE} VALUES (?,?,?)',[
            ('SYN_GRID','验收电网（合成）','SYN_CHANNEL'),('SYN_FAIL','失败对象（合成）','SYN_CHANNEL')])
        fields=['ID','MEAS_TYPE','DATASOURCE_ID','CREATE_TIME']+[f'V{i:02}' for i in range(60)]
        db.execute(f'CREATE TABLE {TABLE} ('+','.join('"'+f+'" '+('TEXT' if i<4 else 'REAL') for i,f in enumerate(fields))+')')
        start=datetime(2020,6,1)
        rows=[]
        for hour in range(92*24):
            at=start+timedelta(hours=hour)
            rows.append(('SYN_GRID','SYN_LOAD','SYN_CHANNEL',at.isoformat(sep=' '),*[100+(at.hour*60+i)/60 for i in range(60)]))
        db.executemany(f'INSERT INTO {TABLE} VALUES ('+','.join('?' for _ in fields)+')',rows)
        db.execute(f'CREATE INDEX samples_scope ON {TABLE}(ID,MEAS_TYPE,DATASOURCE_ID,CREATE_TIME)')
        for table,columns,keys,label in DEFINITIONS.values():
            db.execute('CREATE TABLE '+table+' ('+','.join('"'+c+'" TEXT' for c in columns)+')')
        def insert(kind,values):
            table,columns,*_=DEFINITIONS[kind]
            db.executemany('INSERT INTO '+table+' VALUES ('+','.join('?' for _ in columns)+')',[[v.get(c,'') for c in columns] for v in values])
        insert('types',[{'CODE':'SYN_GRID_TYPE','NAME_ENG':'GRID','NAME_CHN':'合成电网','CATEGORY':'fixture'}])
        insert('tables',[{'TABLE_NAME_ENG':BASE,'TABLE_NAME_CHN':'合成电网','OBJECT_CODE':'SYN_GRID_TYPE'}, {'TABLE_NAME_ENG':TABLE,'TABLE_NAME_CHN':'合成分钟表','OBJECT_CODE':'SYN_GRID_TYPE'}])
        insert('metrics',[{'MEAS_ID':'SYN_LOAD','TABLE_NAME_ENG':BASE,'OBJ_ID':'SYN_GRID_TYPE','GEN_TYPE':'fixture','OWNER':'fixture','NAME_CHN':'合成负荷有功','DESCR':'合成夹具定义MW，非真实业务','MEAS_TYPE':'SYN_LOAD'}])
        insert('fields',[{'TABLE_NAME_ENG':TABLE,'PROPERTY_NAME_ENG':f,'PROPERTY_NAME_CHN':f,'DATA_TYPE':'REAL' if f.startswith('V') else 'TEXT'} for f in fields])


class Transport:
    def __init__(self,root):self.root=Path(root)
    def _exchange(self,command,timeout=None):
        from epri_service_bus.measurement import SourceError
        text=command.decode();request=json.loads(text[text.index('(')+1:text.rindex(')')])
        if '.getDataListBySQL(' in text:sql=request['sql'].replace('SG_DB:','')
        elif '.getDataList(' in text:
            sql='SELECT '+request['propertyList']+' FROM '+request['tableName']
            if request.get('filter'):sql+=' WHERE '+request['filter']
            sql+=' ORDER BY '+request['orderStr']
        else:raise ValueError('Unknown fixture method')
        failed="'SYN_FAIL'" in sql
        with (self.root/'source-requests.jsonl').open('a') as f:
            f.write(json.dumps({'table':request.get('tablenameeng',request.get('tableName')),'page':request['pageIndex'],'failed':failed})+'\n')
        if failed:raise SourceError('source_business_error','Explicit synthetic refusal; not a real source',stage='source_response',source_accessed=True,source_outcome='failed')
        with sqlite3.connect((self.root/'synthetic-source.sqlite').as_uri()+'?mode=ro',uri=True) as db:
            db.row_factory=sqlite3.Row;db.create_function('TO_CHAR',2,lambda value,fmt:value)
            found=db.execute(sql).fetchall()
        size,index=request['pageSize'],request['pageIndex'];selected=found[(index-1)*size:index*size]
        data={'count':len(found),'values':[{key:{'value':row[key]} for key in row.keys()} for row in selected]}
        return json.dumps({'code':200,'data':data}).encode()+b'\ndubbo>'


@contextmanager
def block_network():
    original=socket.socket.connect
    def connect(sock,address):
        if sock.family in (socket.AF_INET,socket.AF_INET6):raise OSError('Synthetic acceptance forbids IP network access')
        return original(sock,address)
    def resolve(*args,**kwargs):raise OSError('Synthetic acceptance forbids DNS')
    with patch.object(socket.socket,'connect',connect),patch.object(socket,'getaddrinfo',resolve):yield


def configuration(root):
    groups=['epri_service_discovery','epri_measurement_data','epri_measurement_statistics','epri_measurement_events','epri_measurement_similarity','epri_measurement_quality','epri_structured_query','epri_advanced_exploration']
    return {'tool_selection':{'toolsets':{group:True for group in groups}},'data_environment':'synthetic','measurement':{'mode':'disabled'},'limits':{'cache_path':None,'max_query_seconds':20},
        'service_bus_models':{SOURCE:{'host':'synthetic-fixture.invalid','origin':'production','data_environment':'test',
            'tables':{BASE:{'service':SERVICE,'columns':['ID','NAME']}}}},
        'service_bus_measurements':{'synthetic_grid_2020':{'source_id':SOURCE,'service':SERVICE,'table':TABLE,'timezone':'Asia/Shanghai',
            'step_seconds':60,'slots':[f'V{i:02}' for i in range(60)],'semantics_confirmed':True,'semantics_basis':'source_definition',
            'semantics_evidence':'Synthetic fixture formula and hourly layout, not production evidence',
            'metric_units':{'SYN_LOAD':{'unit':'MW','unit_evidence':'Synthetic fixture definition','unit_basis':'source_definition','metric_name':'合成负荷有功'}}}},
        'service_bus_queries':{SOURCE:{'service':SERVICE,'allowed_tables':[TABLE],'max_rows':5000}}}


def child(config):
    from data_gateway.instance_context import InstanceContext
    from data_gateway.server import create_server
    from epri_service_bus.model_sources import ModelSources
    from epri_service_bus.investigation import Investigation
    from epri_service_bus.source_directory import SourceDirectory,DEFINITIONS
    root=Path(config).resolve().parent;build(root)
    original=ModelSources.__init__
    def init(self,sources,path,transport_factory=None):original(self,sources,path,lambda connection:Transport(root))
    with block_network(),patch.object(ModelSources,'__init__',init):
        host=InstanceContext.from_file(config)
        service=host.resource('epri-service-bus',lambda:Investigation(host))
        models=service.models;directory=SourceDirectory(models)
        for kind in DEFINITIONS:
            if not directory.search(SOURCE,kind,limit=1)['tables'][0]['complete']:
                directory.refresh(SOURCE,kind,max_pages=8,page_size=200)
        if not models.search(SOURCE,limit=1)['tables'][0]['complete']:
            models.refresh(SOURCE,BASE,max_pages=8,page_size=200)
        create_server(host).run(transport='stdio')
