"""Deterministic research grids: authored engineering assumptions, never real source data."""
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import random
import shutil
import sqlite3
import tempfile

SOURCE_ID = 'synthetic-grid-library-v1'
NAMES = ['青岚电网','澄江电网','星屿电网','云岭电网','锦川电网','天衡电网']
PROFILES = {'research':[800,1000,1200,2800,3200,5000], 'quick':[8,10,12,28,32,50]}

def dump(path, value):
    Path(path).write_text(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))+'\n')

def sha(path):
    h=hashlib.sha256()
    with open(path,'rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
    return h.hexdigest()

class SQLiteWriter:
    """Reusable source writer. Caller owns transaction and globally unique ID prefixes."""
    def __init__(self, db):
        self.db=db
        self.station_voltages={}
    def schema(self):
        self.db.executescript('''
CREATE TABLE SG_CON_PWRGRID_B(ID TEXT PRIMARY KEY,NAME TEXT,PARENT_ID TEXT);
CREATE TABLE SG_CON_SUBSTATION_B(ID TEXT PRIMARY KEY,NAME TEXT,PG_ID TEXT);
CREATE TABLE SG_CON_PLANT_B(ID TEXT PRIMARY KEY,NAME TEXT,CONNECTIVE_PG_ID TEXT,PLANT_TYPE INTEGER);
CREATE TABLE SG_DEV_ACLINE_B(ID TEXT PRIMARY KEY,NAME TEXT,START_ST_ID TEXT,END_ST_ID TEXT,VOLTAGE_TYPE INTEGER,LENGTH REAL);
CREATE TABLE SG_DEV_ACLINEEND_B(ID TEXT PRIMARY KEY,NAME TEXT,LINE_ID TEXT,ST_ID TEXT);
CREATE TABLE SG_CON_PWRGRID_R_TOPO(ID TEXT PRIMARY KEY,FIRST_NODE_ID TEXT,SECOND_NODE_ID TEXT);
CREATE TABLE SG_CON_PWRGRID_P_NODE(ID TEXT PRIMARY KEY,TYPE TEXT);
CREATE TABLE SG_DEV_ACLINE_P(ID TEXT PRIMARY KEY,R REAL,X REAL,C_UF REAL,IMAXLONG REAL);
CREATE TABLE SG_DEV_TRANSFMWD_B(ID TEXT PRIMARY KEY,NAME TEXT,ST_ID TEXT,VOLTAGE_TYPE INTEGER,TRANSFM_ID TEXT,MVA_RATE REAL,V_RATE REAL);
CREATE TABLE SG_DEV_PWRTRANSFM_P_EXTEND(ID TEXT PRIMARY KEY,CONNECTION_GROUP TEXT,NOLOAD_LOSS_KW REAL,NOLOAD_CURRENT REAL,SHORT_CIR_IMPED_A REAL,SHORT_CIR_LOSS_A_KW REAL);
CREATE TABLE SYN_STATION_GEOGRAPHY(ID TEXT PRIMARY KEY,GRID_ID TEXT,X_KM REAL,Y_KM REAL,AREA_INDEX INTEGER,ORIGIN TEXT);
CREATE TABLE SYN_GRID_IDENTITY(ID TEXT PRIMARY KEY,NAME TEXT,PARENT_ID TEXT,LEVEL TEXT,REPRESENTATION TEXT,SYNCHRONOUS_AREA TEXT);
CREATE TABLE SYN_GRID_SYNCHRONOUS_AREA(GRID_ID TEXT,AREA_ID TEXT,PRIMARY KEY(GRID_ID,AREA_ID));
CREATE TABLE SYN_DC_EQUIVALENT(ID TEXT PRIMARY KEY,FROM_GRID TEXT,TO_GRID TEXT,TRANSFER_MW REAL,LOSS_FRACTION REAL,REPRESENTATION TEXT);
''')
        for table in ['SG_DEV_PWRTRANSFM_B','SG_DEV_GENERATOR_B','SG_CON_LOAD_B','SG_DEV_BUSBAR_B','SG_DEV_BREAKER_B','SG_DEV_DIS_B','SG_DEV_GROUNDDIS_B']:
            self.db.execute(f'CREATE TABLE {table}(ID TEXT PRIMARY KEY,NAME TEXT,ST_ID TEXT,VOLTAGE_TYPE INTEGER)')
    def grid(self,id,name,parent,level='province',representation='full_synthetic',synchronous_area='auto'):
        self.db.execute('INSERT INTO SG_CON_PWRGRID_B VALUES(?,?,?)',(id,name,parent))
        if synchronous_area=='auto':
            synchronous_area = None if level in {'national','compatibility','specialist_collection'} else (parent if level in {'province','companion'} and str(parent).startswith('SYN-REGION-') else id)
        self.db.execute('INSERT INTO SYN_GRID_IDENTITY VALUES(?,?,?,?,?,?)',(id,name,parent,level,representation,synchronous_area))
        if synchronous_area is not None:self.db.execute('INSERT INTO SYN_GRID_SYNCHRONOUS_AREA VALUES(?,?)',(id,synchronous_area))
    def equipment(self,table,id,station,code,first=None,second=None):
        self.db.execute(f'INSERT INTO {table} VALUES(?,?,?,?)',(id,'合成 '+id,station,code))
        if first is not None:self.db.execute('INSERT INTO SG_CON_PWRGRID_R_TOPO VALUES(?,?,?)',(id,first,second))
    def station(self,grid,index,x,y,area):
        id=f'{grid}:s{index}';self.db.execute('INSERT INTO SG_CON_SUBSTATION_B VALUES(?,?,?)',(id,'合成站 '+str(index),grid))
        self.db.execute('INSERT INTO SYN_STATION_GEOGRAPHY VALUES(?,?,?,?,?,?)',(id,grid,x,y,area,'synthetic'))
        switches=[];transformers=[]
        hub=index%10==0
        levels=[('h',500,1003),('m',220,1005),('l',110,1006)] if hub else [('h',220,1005),('m',110,1006),('l',35,1008)]
        self.station_voltages[id]={kv:(level,code) for level,kv,code in levels}
        for level,kv,code in levels:
            for section in ['a','b']:
                node=f'{id}:{level}{section}';self.db.execute('INSERT INTO SG_CON_PWRGRID_P_NODE VALUES(?,?)',(node,'synthetic'))
                self.equipment('SG_DEV_BUSBAR_B',node+':bus',id,code,node)
            switch=f'{id}:{level}:section';self.equipment('SG_DEV_BREAKER_B',switch,id,code,f'{id}:{level}a',f'{id}:{level}b');switches.append(dict(id=switch,closed=True))
            disconnector=switch+':ds';self.equipment('SG_DEV_DIS_B',disconnector,id,code,f'{id}:{level}a',f'{id}:{level}b');switches.append(dict(id=disconnector,closed=True))
        ground=id+':gd';self.db.execute('INSERT INTO SG_DEV_GROUNDDIS_B VALUES(?,?,?,?)',(ground,'合成接地刀 '+id,id,1008));switches.append(dict(id=ground,closed=False))
        specs=[('hm',500,220,1003,1005,'ha','ma',600),('ml',220,110,1005,1006,'ma','la',240)] if hub else [('hm',220,110,1005,1006,'ha','ma',180),('ml',110,35,1006,1008,'ma','la',90)]
        for suffix,hv,lv,hcode,lcode,hn,ln,mva in specs:
            tid=f'{id}:t{suffix}';self.equipment('SG_DEV_PWRTRANSFM_B',tid,id,hcode)
            for side,kv,code,node in [('h',hv,hcode,hn),('l',lv,lcode,ln)]:
                wid=f'{tid}:{side}';self.db.execute('INSERT INTO SG_DEV_TRANSFMWD_B VALUES(?,?,?,?,?,?,?)',(wid,'合成绕组',id,code,tid,mva,kv));self.db.execute('INSERT INTO SG_CON_PWRGRID_R_TOPO VALUES(?,?,?)',(wid,f'{id}:{node}',None))
            self.db.execute('INSERT INTO SG_DEV_PWRTRANSFM_P_EXTEND VALUES(?,?,?,?,?,?)',(tid,'YNyn0',mva*.2,.2,12,mva*3))
            transformers.append(dict(id=tid,tap_ratio=1.))
        return id,switches,transformers
    def line(self,id,a,b,voltage=500,length=20):
        code={500:1003,220:1005,110:1006,35:1008}[voltage]
        self.db.execute('INSERT INTO SG_DEV_ACLINE_B VALUES(?,?,?,?,?,?)',(id,'合成线路 '+id,a,b,code,length))
        self.db.execute('INSERT INTO SG_DEV_ACLINE_P VALUES(?,?,?,?,?)',(id,length*.025,length*.28,length*.005,2000 if voltage==500 else 1200))
        for side,station in enumerate([a,b]):
            end=f'{id}:end{side}';self.db.execute('INSERT INTO SG_DEV_ACLINEEND_B VALUES(?,?,?,?)',(end,'合成线路端',id,station));self.db.execute('INSERT INTO SG_CON_PWRGRID_R_TOPO VALUES(?,?,?)',(end,f'{station}:{self.station_voltages[station][voltage][0]}b',None))
    def indexes(self):
        for table,cols in {'SG_CON_PWRGRID_B':['PARENT_ID'],'SG_CON_SUBSTATION_B':['PG_ID'],'SG_CON_PLANT_B':['CONNECTIVE_PG_ID'],'SG_DEV_ACLINE_B':['START_ST_ID','END_ST_ID','VOLTAGE_TYPE'],'SG_DEV_ACLINEEND_B':['LINE_ID','ST_ID'],'SG_DEV_TRANSFMWD_B':['TRANSFM_ID','ST_ID']}.items():
            for col in cols:self.db.execute(f'CREATE INDEX idx_{table}_{col} ON {table}({col})')
        for table in ['SG_DEV_PWRTRANSFM_B','SG_DEV_GENERATOR_B','SG_CON_LOAD_B','SG_DEV_BUSBAR_B','SG_DEV_BREAKER_B','SG_DEV_DIS_B','SG_DEV_GROUNDDIS_B']:
            self.db.execute(f'CREATE INDEX idx_{table}_ST_ID ON {table}(ST_ID)')


def province(writer,grid,count,region_index,seed):
    """Connected regional mesh, 3 voltage levels, dispersed generation at ten-station area hubs."""
    rng=random.Random(seed+region_index*100003+sum(map(ord,grid)))
    case=dict(name=grid+'-baseline',description='Fully synthetic authored operating case; no demo assumptions.',loads=[],generators=[],switches=[],equipment=[],transformers=[])
    coordinates=[];width=max(3,int(math.sqrt(count)))
    for i in range(count):
        x=(i%width)*12+region_index*1000+rng.random()*3;y=(i//width)*10+region_index%3*700+rng.random()*3;coordinates.append((x,y))
        sid,switches,transformers=writer.station(grid,i,x,y,i//20);case['switches']+=switches;case['transformers']+=transformers;case['equipment'] += [dict(id=t['id'],in_service=True) for t in transformers]
        load=10+(i*7+region_index*3)%31
        writer.equipment('SG_CON_LOAD_B',sid+':d',sid,1006 if i%10==0 else 1008,sid+':la')
        case['loads'].append(dict(id=sid+':load',node_id=sid+':la',p_mw=load,q_mvar=round(load*.22,4)))
    # Three electrically distinct line layers, heterogeneous provincial ties and short radials.
    edges=[(i,i+1,220) for i in range(count-1)]
    edges.extend((i,i+width,220) for i in range(count-width) if (i+region_index)%3!=0)
    edges.extend((i,i+1,220) for i in range(count-1) if i%3!=2)
    edges.extend((i,i+2,220) for i in range(count-2) if i%7==region_index%7)
    hubs=list(range(0,count,10))
    edges.extend((a,b,500) for a,b in zip(hubs,hubs[1:]))
    edges.extend((a,b,500) for a,b in zip(hubs,hubs[2:]))
    for k,(a,b,kv) in enumerate(edges):
        length=round(max(8,math.dist(coordinates[a],coordinates[b])),4);lid=f'{grid}:line{k}';writer.line(lid,f'{grid}:s{a}',f'{grid}:s{b}',kv,length);case['equipment'].append(dict(id=lid,in_service=True))
    # Generation is concentrated at each ten-station area's hub, not at every load.
    for i in range(0,count,10):
        sid=f'{grid}:s{i}';writer.equipment('SG_DEV_GENERATOR_B',sid+':g',sid,1005,sid+':ma')
        writer.db.execute('INSERT INTO SG_CON_PLANT_B VALUES(?,?,?,?)',(sid+':plant','合成电厂 '+sid,grid,1000+(i//10)%8))
        dispatch=sum(row['p_mw'] for row in case['loads'][i:i+10]);case['generators'].append(dict(id=sid+':generator',node_id=sid+':ma',control='Slack' if i==0 else 'PV',p_mw=0 if i==0 else dispatch,q_mvar=0,vm_pu=1.01,p_max_mw=3000 if i==0 else 900,q_min_mvar=-1000,q_max_mvar=1000,cost=20+region_index))
    counts=dict(stations=count,busbar_devices=count*6,source_nodes=count*6,expected_reduced_buses=count*3,lines=len(edges),transformers=count*2,line_ports=len(edges)*2,generators=len(case['generators']),loads=count,breakers=count*3)
    return case,counts


def combine(cases,name):
    result=dict(name=name,description='Union of disjoint synthetic synchronous areas; no duplicate equipment.')
    for key in ['loads','generators','switches','equipment','transformers']:result[key]=[row for case in cases for row in case[key]]
    return result


def build(root,profile='research',seed=20261028):
    if profile not in PROFILES or type(seed) is not int or not 0<=seed<=2**31-1:raise ValueError('invalid profile or seed')
    root=Path(root)
    if root.is_symlink() or (root.exists() and any(root.iterdir())):raise ValueError('fresh output directory required')
    root.mkdir(parents=True,exist_ok=True);(root/'cases').mkdir()
    entries=[];all_cases=[];all_counts=[]
    def register(id,name,level,parent,case,counts,representation):
        dump(root/'cases'/f'{id}.json',case)
        entry=dict(id=id,name=name,family='research',level=level,parent_id=parent,source_scope=dict(source_instance=SOURCE_ID,object_type='grid',object_id=id),operating_case=f'cases/{id}.json',counts=counts,representation=representation,selection_profile='station',boundary_policy='internal_only')
        entries.append(entry);return entry
    def total(rows):return {k:sum(r[k] for r in rows) for k in rows[0]}
    with sqlite3.connect(root/'data.sqlite') as db:
        w=SQLiteWriter(db);w.schema();w.grid('0101990100','国家电网',None,'compatibility','adapter_compatibility_only');w.grid('SYN-NATIONAL','合成全国经营区','0101990100','national','shared_records_union')
        for i,count in enumerate(PROFILES[profile]):
            region=f'SYN-REGION-{i}';db.execute('INSERT INTO SYN_GRID_SYNCHRONOUS_AREA VALUES(?,?)',('SYN-NATIONAL',region));w.grid(region,f'合成第{i+1}经营区','SYN-NATIONAL','region','shared_records_union');regional_cases=[];regional_counts=[]
            for companion in range(3):
                id=f'SYN-PROVINCE-{i}' if companion==0 else f'SYN-COMPANION-{i}-{companion}'
                name=NAMES[i] if companion==0 else f'合成第{i+1}区配套{companion}等值省网'
                size=count if companion==0 else (8 if profile=='research' else 3)
                representation='full_synthetic' if companion==0 else 'authored_backbone_equivalent_not_reduced_from_real_grid'
                w.grid(id,name,region,'province' if companion==0 else 'companion',representation)
                case,counts=province(w,id,size,i,seed);register(id,name,'province' if companion==0 else 'companion',region,case,counts,representation);regional_cases.append(case);regional_counts.append(counts)
            combined=combine(regional_cases,region+'-baseline');counts=total(regional_counts)
            for companion in [1,2]:
                tie=f'{region}:ac-tie{companion}';w.line(tie,f'SYN-PROVINCE-{i}:s0',f'SYN-COMPANION-{i}-{companion}:s0',500,40+companion*5)
                combined['equipment'].append(dict(id=tie,in_service=True))
                counts['lines']+=1;counts['line_ports']+=2
                for gen in combined['generators']:
                    if gen['id']==f'SYN-COMPANION-{i}-{companion}:s0:generator':
                        gen['control']='PV';gen['p_mw']=sum(r['p_mw'] for r in regional_cases[companion]['loads'][:10])
            # Explicit DC power/loss equivalents: positive load exports, negative load imports.
            if i<5:combined['loads'].append(dict(id=f'SYN-DC-{i}:export',node_id=f'SYN-PROVINCE-{i}:s0:ma',p_mw=10,q_mvar=0))
            if i>0:combined['loads'].append(dict(id=f'SYN-DC-{i-1}:import',node_id=f'SYN-PROVINCE-{i}:s0:ma',p_mw=-9.8,q_mvar=0))
            register(region,f'合成第{i+1}经营区','region','SYN-NATIONAL',combined,counts,'shared_records_union');all_cases.append(combined);all_counts.append(counts)
        register('SYN-NATIONAL','合成全国经营区','national','0101990100',combine(all_cases,'national-baseline'),total(all_counts),'shared_records_union')
        for i in range(5):db.execute('INSERT INTO SYN_DC_EQUIVALENT VALUES(?,?,?,?,?,?)',(f'SYN-DC-{i}',f'SYN-REGION-{i}',f'SYN-REGION-{i+1}',10,.02,'scheduled_active_power_and_loss_equivalent; 10MW_send_9.8MW_receive; no_converter_dynamic_model'))
        w.indexes()
    rules=Path(__file__).resolve().parents[1]/'config/business/model-selection.json'
    for name in ['model-selection.json','model-demo.json']:shutil.copyfile(rules.with_name(name),root/name)
    config=dict(data_backend='database',database=dict(driver='sqlite',data_path='data.sqlite',schemas=['main'],source_id=SOURCE_ID),measurement={'mode':'disabled'},limits={'cache_path':None},network_models=dict(cache_path='.cache/models',rules_path='model-selection.json',schema_name='main',cache_dataset_id=SOURCE_ID,max_source_rows=2000000,max_build_seconds=3600,source_cache_max_bytes=2000000000,max_cache_bytes=8000000000))
    dump(root/'gateway.json',config);dump(root/'catalog.json',dict(origin='synthetic',profile=profile,source_id=SOURCE_ID,entries=entries,assumptions={'busbars_per_station':6,'voltage_kv':[500,220,110,35],'station_mix':'every10th hub500/220/110; locals220/110/35','generation':'one hub generator per10station neighborhood','load_mw_per_station':'10..40, varying by region and station','electrical_areas':'one synchronous island per AC-connected region; standalone province uses internal_only','operating_ownership':'unique hierarchy, shared records for aggregation','dc':'10MW export and9.8MW import per link, explicit0.2MW loss; not converter model','coordinates':'fictional planar kilometers; not real geography'}))
    files={str(p.relative_to(root)):dict(sha256=sha(p),bytes=p.stat().st_size) for p in sorted(root.rglob('*')) if p.is_file()}
    manifest=dict(origin='synthetic',version=1,backend='grid_library',parameters=dict(profile=profile,seed=seed),files=files,counts=total(all_counts))
    dump(root/'manifest.json',manifest);return manifest


def validate(root):
    root=Path(root)
    if root.is_symlink() or not root.is_dir():raise ValueError('invalid root')
    if (root/'manifest.json').is_symlink() or (root/'manifest.json').stat().st_size>2_000_000:raise ValueError('invalid manifest')
    manifest=json.loads((root/'manifest.json').read_text())
    # Never trust self-asserted hashes or paths: regenerate the canonical artifact set.
    with tempfile.TemporaryDirectory(prefix='synthetic-grid-verify-') as tmp:
        reference=Path(tmp)/'reference';canonical=build(reference,**manifest['parameters'])
        expected=set(canonical['files'])|{'manifest.json'}
        actual=set()
        for p in root.rglob('*'):
            if p.is_symlink():raise ValueError('symlink in synthetic library')
            relative=str(p.relative_to(root))
            if relative=='.cache' or relative.startswith('.cache/'):continue
            if p.is_file():actual.add(relative)
        if actual!=expected:raise ValueError('unexpected synthetic library files')
        for name in expected:
            p=root/name
            if p.stat().st_size!=(reference/name).stat().st_size or sha(p)!=sha(reference/name):raise ValueError('synthetic library modified: '+name)
    return canonical
