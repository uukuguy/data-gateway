#!/usr/bin/env python3
"""Fictional multi-voltage topology built solely from the adapter's synthetic test schema."""
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile


NAMES = dict(zip(['small_radial','small_loop','small_islands','medium_partitioned','medium_multivoltage','large_stress'], ['青岚电网','澄江电网','星屿电网','云岭电网','锦川电网','天衡电网']))

SCENARIOS = {
    'small_radial': (4, 'radial'), 'small_loop': (6, 'loop'),
    'small_islands': (8, 'islands'), 'medium_partitioned': (60, 'partitioned'),
    'medium_multivoltage': (80, 'multivoltage'), 'large_stress': (600, 'mesh'),
}

def build(root, *, stations=None, case='topology', scenario='small_radial'):
    if scenario not in SCENARIOS: raise ValueError('unknown scenario')
    default_stations, shape = SCENARIOS[scenario]
    stations = default_stations if stations is None else stations
    if type(stations) is not int or not 2 <= stations <= 1000 or case not in {'topology','missing_parameters','missing_topology'}:
        raise ValueError('stations must be 2..1000; unsupported case')
    edges = [(i, i+1) for i in range(stations-1)]
    if shape == 'loop': edges.append((stations-1,0))
    if shape == 'islands': edges.remove((stations//2-1,stations//2))
    if shape in {'partitioned','mesh'}:
        # Ten-station areas: local rings, radial taps, and sparse inter-area ties.
        for base in range(0,stations,10):
            end=min(base+9,stations-1)
            if end-base>=3: edges.append((base,end))
        edges.extend((i,min(i+10,stations-1)) for i in range(0,stations-10,10))
        if shape=='mesh': edges.extend((i,i+3) for i in range(0,stations-3,3))
    if shape=='multivoltage':
        edges.extend((i,i+2) for i in range(0,stations-2,2))

    if shape in {'loop','partitioned','multivoltage','mesh'}:
        edges.extend([(a,b) for a,b in edges[:max(1,len(edges)//10)]])
    root=Path(root)
    if root.is_symlink() or (root.exists() and any(root.iterdir())):
        raise ValueError('output must be empty')
    root.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(root/'data.sqlite') as db:
        db.executescript('''
CREATE TABLE SG_CON_PWRGRID_B(ID TEXT PRIMARY KEY,NAME TEXT,PARENT_ID TEXT);
CREATE TABLE SG_CON_SUBSTATION_B(ID TEXT PRIMARY KEY,NAME TEXT,PG_ID TEXT);
CREATE TABLE SG_CON_PLANT_B(ID TEXT PRIMARY KEY,NAME TEXT,CONNECTIVE_PG_ID TEXT);
CREATE TABLE SG_DEV_ACLINE_B(ID TEXT PRIMARY KEY,NAME TEXT,START_ST_ID TEXT,END_ST_ID TEXT,VOLTAGE_TYPE INTEGER,LENGTH TEXT);
CREATE TABLE SG_DEV_ACLINEEND_B(ID TEXT PRIMARY KEY,NAME TEXT,LINE_ID TEXT,ST_ID TEXT);
CREATE TABLE SG_CON_PWRGRID_R_TOPO(ID TEXT PRIMARY KEY,FIRST_NODE_ID TEXT,SECOND_NODE_ID TEXT);
CREATE TABLE SG_CON_PWRGRID_P_NODE(ID TEXT PRIMARY KEY,TYPE TEXT);
CREATE TABLE SG_DEV_ACLINE_P(ID TEXT PRIMARY KEY,R TEXT,X TEXT,B TEXT,C_UF REAL,IMAXLONG REAL);
''')
        db.executemany('INSERT INTO SG_CON_PWRGRID_B VALUES(?,?,?)',[('0101990100','国家电网',None),('0101990101','华北电网','0101990100')])
        db.execute('INSERT INTO SG_CON_PWRGRID_B VALUES(?,?,?)',('SYN-GRID-'+scenario,NAMES[scenario],'0101990101'))
        for i in range(stations):
            db.execute('INSERT INTO SG_CON_SUBSTATION_B VALUES(?,?,?)',(f's{i}',f'Fictional station {i}','SYN-GRID-'+scenario))
            db.execute('INSERT INTO SG_CON_PWRGRID_P_NODE VALUES(?,?)',(f'n{i}','synthetic'))
        for i, (left, right) in enumerate(edges):
            db.execute('INSERT INTO SG_DEV_ACLINE_B VALUES(?,?,?,?,?,?)',(f'l{i}',f'Fictional line {i}',f's{left}',f's{right}',1005 if shape=='multivoltage' and i>=stations-1 else 1003,str(12+i%9)))
            if case != 'missing_parameters':
                db.execute('INSERT INTO SG_DEV_ACLINE_P VALUES(?,?,?,?,?,?)',(f'l{i}',str((12+i%9)*.03),str((12+i%9)*.3),None,(12+i%9)*.01,1200))
            for side in range(2):
                eid=f'e{i}_{side}'
                db.execute('INSERT INTO SG_DEV_ACLINEEND_B VALUES(?,?,?,?)',(eid,'Fictional port',f'l{i}',f's{left if side==0 else right}'))
                if not(case=='missing_topology' and i==0 and side==0):
                    db.execute('INSERT INTO SG_CON_PWRGRID_R_TOPO VALUES(?,?,?)',(eid,f'lv{left if side==0 else right}' if shape=='multivoltage' and i>=stations-1 else f'n{left if side==0 else right}',None))
        for table in ['SG_DEV_PWRTRANSFM_B','SG_DEV_GENERATOR_B','SG_CON_LOAD_B','SG_DEV_BUSBAR_B','SG_DEV_BREAKER_B','SG_DEV_DIS_B','SG_DEV_GROUNDDIS_B']:
            db.execute(f'CREATE TABLE {table}(ID TEXT PRIMARY KEY,NAME TEXT,ST_ID TEXT,VOLTAGE_TYPE INTEGER)')
        db.execute('CREATE TABLE SG_DEV_TRANSFMWD_B(ID TEXT PRIMARY KEY,NAME TEXT,ST_ID TEXT,VOLTAGE_TYPE INTEGER,TRANSFM_ID TEXT,MVA_RATE REAL,V_RATE REAL)')
        db.execute('CREATE TABLE SG_DEV_PWRTRANSFM_P_EXTEND(ID TEXT PRIMARY KEY,CONNECTION_GROUP TEXT,NOLOAD_LOSS_KW REAL,NOLOAD_CURRENT REAL,SHORT_CIR_IMPED_A REAL,SHORT_CIR_LOSS_A_KW REAL)')
        for i in range(stations):
            for node in [f'lv{i}', f'section{i}']:
                db.execute('INSERT INTO SG_CON_PWRGRID_P_NODE VALUES(?,?)',(node,'synthetic'))
            for table,prefix,voltage,node in [('SG_DEV_PWRTRANSFM_B','t',1003,f'n{i}'),('SG_DEV_GENERATOR_B','g',1005,f'lv{i}'),('SG_CON_LOAD_B','d',1005,f'lv{i}'),('SG_DEV_BUSBAR_B','bus',1003,f'n{i}'),('SG_DEV_BREAKER_B','sw',1003,f'n{i}'),('SG_DEV_DIS_B','dis',1003,f'n{i}')]:
                db.execute(f'INSERT INTO {table} VALUES(?,?,?,?)',(prefix+str(i),'Fictional '+prefix,f's{i}',voltage))
                if prefix != 't':
                    db.execute('INSERT INTO SG_CON_PWRGRID_R_TOPO VALUES(?,?,?)',(prefix+str(i),node,f'section{i}' if prefix in {'sw','dis'} else None))
            for side,code,kv,node in [('h',1003,500,f'n{i}'),('l',1005,220,f'lv{i}')]:
                wid=f'w{i}{side}'
                db.execute('INSERT INTO SG_DEV_TRANSFMWD_B VALUES(?,?,?,?,?,?,?)',(wid,'Fictional winding',f's{i}',code,f't{i}',300,kv))
                db.execute('INSERT INTO SG_CON_PWRGRID_R_TOPO VALUES(?,?,?)',(wid,node,None))
            if case != 'missing_parameters':
                db.execute('INSERT INTO SG_DEV_PWRTRANSFM_P_EXTEND VALUES(?,?,?,?,?,?)',(f't{i}','YNyn0',60,.2,12,900))
    rules=Path(__file__).resolve().parents[1]/'config/business/model-selection.json'
    (root/'model-selection.json').write_bytes(rules.read_bytes())
    (root/'model-demo.json').write_bytes(rules.with_name('model-demo.json').read_bytes())
    config=dict(data_backend='database',database=dict(driver='sqlite',data_path='data.sqlite',schemas=['main'],source_id='synthetic-model-v1:'+scenario),measurement={'mode':'disabled'},limits={'cache_path':None},network_models=dict(cache_path='.cache/models',rules_path='model-selection.json',schema_name='main',cache_dataset_id='synthetic-model-v1:'+scenario))
    (root/'gateway.json').write_text(json.dumps(config,sort_keys=True,indent=2)+'\n')
    operating = dict(name='synthetic-assumed-'+scenario,description='Engineering test assumptions only; no measured operating state.',
        equipment=[dict(id=f'l{i}',in_service=True) for i in range(len(edges))]+[dict(id=f't{i}',in_service=True) for i in range(stations)],
        switches=[dict(id=f'{kind}{i}',closed=True) for i in range(stations) for kind in ['sw','dis']],
        transformers=[dict(id=f't{i}',tap_ratio=1.) for i in range(stations)],
        loads=[dict(id=f'load{i}',node_id=f'lv{i}',p_mw=20+i%5*2,q_mvar=4+i%3) for i in range(stations)],
        generators=[dict(id=f'gen{i}',node_id=f'lv{i}',control='Slack' if i==0 or (shape=='islands' and i==stations//2) else 'PV',p_mw=0 if i==0 or (shape=='islands' and i==stations//2) else 20+i%5*2, q_mvar=0,vm_pu=1.01,p_max_mw=2000,q_min_mvar=-1000,q_max_mvar=1000,cost=1) for i in range(stations)])
    if shape=='islands' and not any(g['node_id']==f'lv{stations//2}' for g in operating['generators']):
        raise ValueError('island slack placement requires compatible station count')
    (root/'operating-case.json').write_text(json.dumps(operating,sort_keys=True,indent=2)+'\n')
    manifest=dict(origin='synthetic',backend='model',version=1,parameters=dict(stations=stations,case=case,scenario=scenario),name=NAMES[scenario],source_scope={'source_instance':'synthetic-model-v1:'+scenario,'object_type':'grid','object_id':'SYN-GRID-'+scenario},scope='north',selection_profile='station',scope_note='Adapter fixture IDs are synthetic labels; no actual region contents. Other registered scopes are not validated.',oracle=dict(stations=stations,nodes=stations*3,lines=len(edges),devices=len(edges)+stations*8,ports=2*len(edges)+stations*2,links=len(edges)+stations,connected_components=2 if shape == 'islands' else 1,cycle_rank=len(edges)-stations+(2 if shape == 'islands' else 1),source_without_operating_case_ready=False),calculation=dict(purpose='power_flow',selection_profile='station',scenario_file='operating-case.json',expected_ready=case=='topology',validation_report='../power-flow-validation.json'),files={n:dict(sha256=hashlib.sha256((root/n).read_bytes()).hexdigest()) for n in ['data.sqlite','gateway.json','model-selection.json','model-demo.json','operating-case.json']})
    manifest['assumptions'] = {'voltage_kv':[500,220], 'line_units':'R/X total ohm; C_UF total microfarad; rating A; length km', 'line_per_km':{'r_ohm':.03,'x_ohm':.3,'c_uf':.01}, 'transformers':'300 MVA 500/220 kV YNyn0; 12% impedance, 900 kW copper loss, 60 kW no-load loss, 0.2% excitation; tap=1', 'operating_case':'Explicit synthetic injections and closed sectional switches; all source readiness remains false without supplied case', 'shape':shape}
    (root/'manifest.json').write_text(json.dumps(manifest,sort_keys=True,indent=2)+'\n')
    return manifest


def build_all(root):
    root=Path(root)
    if root.is_symlink() or (root.exists() and any(root.iterdir())):raise ValueError('catalog output must be empty')
    root.mkdir(parents=True,exist_ok=True)
    catalog={'origin':'synthetic','scenarios':{}}
    for scenario in SCENARIOS:
        manifest=build(root/scenario,scenario=scenario)
        catalog['scenarios'][scenario]={'name':NAMES[scenario],'config':scenario+'/gateway.json','oracle':manifest['oracle'],'source_scope':manifest['source_scope']}
    (root/'catalog.json').write_text(json.dumps(catalog,sort_keys=True,indent=2)+'\n')
    return catalog


def validate(root):
    root=Path(root)
    if root.is_symlink() or not root.is_dir():raise ValueError('invalid fixture directory')
    allowed={'data.sqlite','gateway.json','model-selection.json','manifest.json','model-demo.json','operating-case.json','.cache'}
    if any(p.name not in allowed or p.is_symlink() for p in root.iterdir()):raise ValueError('unexpected fixture entry')
    cache=root/'.cache'
    if cache.exists() and (not cache.is_dir() or any(p.is_symlink() for p in cache.rglob('*'))):raise ValueError('invalid runtime cache')
    for name in allowed-{'.cache'}:
        if not (root/name).is_file() or (root/name).stat().st_size>100_000_000:raise ValueError('invalid fixture file')
    manifest=json.loads((root/'manifest.json').read_text())
    with tempfile.TemporaryDirectory() as tmp:
        reference=Path(tmp)/'ref'; regenerated=build(reference,**manifest['parameters'])
        for name in allowed-{'.cache'}:
            if (root/name).read_bytes()!=(reference/name).read_bytes():raise ValueError('fixture differs from synthetic generation')
    return regenerated

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output-dir',type=Path,required=True);p.add_argument('--all',action='store_true');p.add_argument('--stations',type=int,default=None);p.add_argument('--scenario',choices=SCENARIOS,default='small_radial');p.add_argument('--case',choices=['topology','missing_parameters','missing_topology'],default='topology');a=p.parse_args();print(json.dumps(build_all(a.output_dir) if a.all else build(a.output_dir,stations=a.stations,case=a.case,scenario=a.scenario)))
