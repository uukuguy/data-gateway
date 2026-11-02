"""Fictional business data coupled by identity, time, balances and scenario assumptions.

This module only appends to a newly generated synthetic model database. It never
opens a configured production source. Research formulas belong in this developer
fixture, not in the gateway's generic production services.
"""
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import sqlite3

VERSION = 'synthetic-business-v1'
SCENARIOS = {
    'baseline': '正常夏季', 'heatwave': '持续高温', 'outage': '高温叠加检修与通道受限',
    'mitigated': '储能及需求响应干预', 'renewable_surplus': '新能源大发低负荷',
}
METRICS = {
    'LOAD_MW': ('总需求', 'MW'), 'FORECAST_MW': ('日前负荷预测', 'MW'),
    'THERMAL_MW': ('常规电源实际出力', 'MW'), 'THERMAL_AVAILABLE_MW': ('常规电源可用容量', 'MW'),
    'RENEWABLE_AVAILABLE_MW': ('新能源可发出力', 'MW'), 'RENEWABLE_MW': ('新能源实际出力', 'MW'),
    'NET_IMPORT_MW': ('净受入功率', 'MW'), 'STORAGE_MW': ('储能净放电功率', 'MW'),
    'DR_MW': ('需求响应削减功率', 'MW'), 'UNSERVED_MW': ('未供负荷', 'MW'),
    'LOSS_MW': ('假设网损功率', 'MW'), 'CURTAILMENT_MW': ('弃新能源功率', 'MW'),
    'RESERVE_MW': ('常规电源剩余可用裕度', 'MW'),
}
THEMES = [
    ('summer', '迎峰度夏', ['baseline','heatwave','outage','mitigated'], ['load','weather','fleet','maintenance','transfer','storage','response'], '高温、检修与受电约束共同影响缺口；干预前后比较'),
    ('adequacy', '供需平衡与保供', ['baseline','outage','mitigated'], ['load','fleet','maintenance','transfer'], '逐时供需平衡、未供电量和备用裕度'),
    ('renewables', '新能源消纳', ['baseline','renewable_surplus'], ['renewables','load','storage'], '可发、实发、弃电量及消纳率'),
    ('exchange', '跨区互济', ['baseline','outage'], ['transfer','load','fleet'], '送受端守恒、损耗、计划偏差及通道约束'),
    ('maintenance', '检修与N−1', ['baseline','outage'], ['maintenance','limits','model'], '容量退出与缺口；N−1必须另运行专项潮流，不由容量表推断'),
    ('flexibility', '储能与需求响应', ['outage','mitigated'], ['storage','response','load'], 'SOC递推、削峰量、未供电量减少'),
    ('efficiency', '网损与运行效率', ['baseline','heatwave'], ['losses','load','transfer'], '假设损耗率与输送损耗分列；不是全季逐点AC潮流结果'),
]


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)+'\n')


def _schema(db):
    db.executescript('''
CREATE TABLE SYN_GRID_OPERATION_2026(
 GRID_ID TEXT,SCENARIO_ID TEXT,TIME TEXT,LOAD_MW REAL,FORECAST_MW REAL,
 THERMAL_MW REAL,THERMAL_AVAILABLE_MW REAL,RENEWABLE_AVAILABLE_MW REAL,RENEWABLE_MW REAL,
 NET_IMPORT_MW REAL,STORAGE_MW REAL,DR_MW REAL,UNSERVED_MW REAL,LOSS_MW REAL,
 CURTAILMENT_MW REAL,RESERVE_MW REAL,PRIMARY KEY(GRID_ID,SCENARIO_ID,TIME));
CREATE TABLE SYN_FORECAST_2026(GRID_ID TEXT,SCENARIO_ID TEXT,ISSUED_AT TEXT,TARGET_TIME TEXT,
 P_MW REAL,MODEL_VERSION TEXT,PRIMARY KEY(GRID_ID,SCENARIO_ID,TARGET_TIME));
CREATE TABLE SYN_FLEET(ID TEXT PRIMARY KEY,GRID_ID TEXT,GENERATOR_ID TEXT,STATION_ID TEXT,
 NAME TEXT,ENERGY_TYPE TEXT,P_MAX_MW REAL,MODEL_LINK TEXT);
CREATE TABLE SYN_UNIT_OPERATION_2026(ID TEXT,SCENARIO_ID TEXT,TIME TEXT,P_MW REAL,
 AVAILABLE_MW REAL,PRIMARY KEY(ID,SCENARIO_ID,TIME));
CREATE TABLE SYN_MAINTENANCE(ID TEXT PRIMARY KEY,SCENARIO_ID TEXT,GRID_ID TEXT,DEVICE_ID TEXT,
 START_TIME TEXT,END_TIME TEXT,UNAVAILABLE_MW REAL,EVENT_TYPE TEXT);
CREATE TABLE SYN_LINE_LIMIT(ID TEXT PRIMARY KEY,GRID_ID TEXT,LINE_ID TEXT,LIMIT_MW REAL,
 VALID_FROM TEXT,VALID_TO TEXT,BASIS TEXT);
CREATE TABLE SYN_TRANSFER_ROUTE(ID TEXT PRIMARY KEY,FROM_GRID TEXT,TO_GRID TEXT,LOSS_FACTOR REAL,
 CAPACITY_MW REAL,REPRESENTATION TEXT);
CREATE TABLE SYN_TRANSFER_TS_2026(ID TEXT,SCENARIO_ID TEXT,TIME TEXT,PLAN_MW REAL,SEND_MW REAL,
 RECEIVE_MW REAL,LOSS_MW REAL,LIMIT_MW REAL,PRIMARY KEY(ID,SCENARIO_ID,TIME));
CREATE TABLE SYN_STORAGE(ID TEXT PRIMARY KEY,GRID_ID TEXT,STATION_ID TEXT,POWER_MW REAL,
 CAPACITY_MWH REAL,ETA_CHARGE REAL,ETA_DISCHARGE REAL,INITIAL_SOC_MWH REAL);
CREATE TABLE SYN_STORAGE_TS_2026(ID TEXT,SCENARIO_ID TEXT,TIME TEXT,P_MW REAL,SOC_MWH REAL,
 CAPACITY_MWH REAL,PRIMARY KEY(ID,SCENARIO_ID,TIME));
CREATE TABLE SYN_DEMAND_RESPONSE(ID TEXT PRIMARY KEY,GRID_ID TEXT,CAPACITY_MW REAL,TYPE TEXT);
CREATE TABLE SYN_DEMAND_RESPONSE_TS_2026(ID TEXT,SCENARIO_ID TEXT,TIME TEXT,REDUCTION_MW REAL,
 PRIMARY KEY(ID,SCENARIO_ID,TIME));
CREATE TABLE SYN_ALERT(ID TEXT PRIMARY KEY,SCENARIO_ID TEXT,GRID_ID TEXT,TIME TEXT,TYPE TEXT,
 VALUE_MW REAL,THRESHOLD_MW REAL,SEVERITY TEXT);
CREATE TABLE SG_CON_COMMONSUBSTATION_B(ID TEXT PRIMARY KEY,NAME TEXT,CONNECTIVE_PG_ID TEXT);
CREATE TABLE SG_COM_WEATHERSTATION_B(ID TEXT PRIMARY KEY,NAME TEXT,NEAR_STATION TEXT,LATITUDE REAL,LONGITUDE REAL);
CREATE TABLE SG_CON_PWRGRID_H_WEATHERLIVE_2026(ID TEXT,DATASOURCE_ID TEXT,DATE_TIME TEXT,
 TEMPERATURE REAL,HUMIDITY REAL,PRESSURE REAL,RAIN REAL,WIND_DIRECTION REAL,WIND_VELOCITY REAL,
 PRIMARY KEY(ID,DATASOURCE_ID,DATE_TIME));
CREATE TABLE SYN_SCENARIO(ID TEXT PRIMARY KEY,NAME TEXT,ORIGIN TEXT,VERSION TEXT);
CREATE TABLE SG_CON_ESUNIT_B(ID TEXT PRIMARY KEY,NAME TEXT,ST_ID TEXT);
CREATE TABLE SG_CON_CPSMTLINE_B(TLINE_ID TEXT PRIMARY KEY,TLINE_NAME TEXT,START_NODE_ID TEXT,END_NODE_ID TEXT);
''')
    db.execute('CREATE TABLE SG_CON_PWRGRID_H1_MEA_2026(ID TEXT,MEAS_TYPE TEXT,DATASOURCE_ID TEXT,CREATE_TIME TIMESTAMP,'+
               ','.join(f'V{i:02} REAL' for i in range(60))+',PRIMARY KEY(ID,MEAS_TYPE,DATASOURCE_ID,CREATE_TIME))')
    slots=[f'V{i//60:02}{i%60:02}' for i in range(15,1441,15)]
    db.execute('CREATE TABLE SG_CON_CPSMTLINE_F_TRANSTIELINEDAM_2026(TLINE_ID TEXT,PDATE TEXT,DATASOURCE_ID TEXT,DATA_TYPE TEXT,TLINE_DIRECTION TEXT,UPDATE_TIME TIMESTAMP,'+
               ','.join(s+' REAL' for s in slots)+',PRIMARY KEY(TLINE_ID,PDATE,DATASOURCE_ID,DATA_TYPE))')


def append_business(root, *, days=92, variant_days=7):
    """Add summer data; ``root`` is the fresh synthetic builder's output only."""
    if type(days) is not int or not 1 <= days <= 92 or type(variant_days) is not int or not 1 <= variant_days <= 7:
        raise ValueError('days=1..92 and variant_days=1..7 required')
    root=Path(root)
    catalog=json.loads((root/'catalog.json').read_text())
    entries=[e for e in catalog['entries'] if e.get('family','research')=='research']
    with sqlite3.connect(root/'data.sqlite') as db:
        db.row_factory=sqlite3.Row
        # Select by actual station ownership, not by assumptions about level labels.
        counts=dict(db.execute('SELECT PG_ID,count(*) FROM SG_CON_SUBSTATION_B GROUP BY PG_ID'))
        provinces=[e for e in entries if e['id'] in counts]
        if not provinces: raise ValueError('No synthetic provinces with station ownership')
        if db.execute("SELECT count(*) FROM sqlite_master WHERE name='SYN_SCENARIO'").fetchone()[0]:
            raise ValueError('Business data already present')
        _schema(db)
        scales={e['id']:max(200.,e.get('counts',{}).get('stations',counts[e['id']])*16.) for e in provinces}
        fleet={}; unit_available={}
        for i,e in enumerate(provinces):
            gid=e['id'];scale=scales[gid]
            station=db.execute('SELECT ID,NAME FROM SG_CON_SUBSTATION_B WHERE PG_ID=? ORDER BY ID LIMIT 1',(gid,)).fetchone()
            generators=list(db.execute('SELECT g.ID,g.ST_ID FROM SG_DEV_GENERATOR_B g JOIN SG_CON_SUBSTATION_B s ON g.ST_ID=s.ID WHERE s.PG_ID=? ORDER BY g.ID',(gid,)))
            if not generators: raise ValueError('Synthetic province lacks generation identities: '+gid)
            # Fleet is a planning envelope, explicitly linked to model generator IDs.
            fleet[gid]=[(g['ID'],g['ST_ID']) for g in generators]
            db.executemany('INSERT INTO SYN_FLEET VALUES(?,?,?,?,?,?,?,?)',[(g['ID'],gid,g['ID'],g['ST_ID'],'合成机组规划包络','mixed_planning_envelope',scale*.85/len(generators),'source_generator_identity; scenario capacity, not converted nameplate') for g in generators])
            db.execute('INSERT INTO SG_CON_COMMONSUBSTATION_B VALUES(?,?,?)',(station['ID'],station['NAME'],gid))
            db.execute('INSERT INTO SG_COM_WEATHERSTATION_B VALUES(?,?,?,?,?)',('weather:'+gid,'合成气象站'+str(i),station['ID'],20+i*.1,100+i*.1))
            db.execute('INSERT INTO SYN_STORAGE VALUES(?,?,?,?,?,?,?,?)',('storage:'+gid,gid,station['ID'],scale*.1,scale*.4,.95,.95,scale*.08))
            db.execute('INSERT INTO SG_CON_ESUNIT_B VALUES(?,?,?)',('storage:'+gid,'合成储能单元'+str(i),station['ID']))
            db.execute('INSERT INTO SYN_DEMAND_RESPONSE VALUES(?,?,?,?)',('dr:'+gid,gid,scale*.08,'curtailment_not_load_shifting'))
            line=db.execute('SELECT ID FROM SG_DEV_ACLINE_B WHERE START_ST_ID=? OR END_ST_ID=? ORDER BY ID LIMIT 1',(station['ID'],station['ID'])).fetchone()
            if line:db.execute('INSERT INTO SYN_LINE_LIMIT VALUES(?,?,?,?,?,?,?)',('limit:'+gid,gid,line['ID'],scale*.15,'2026-06-01','2026-09-01','synthetic_planning_limit_not_AC_rating'))
            unit_available[gid]={};remaining=scale*.30
            for g in generators:
                capacity=scale*.85/len(generators)
                withdrawn=min(capacity,remaining);remaining=max(0.,remaining-withdrawn)
                unit_available[gid][g['ID']]=capacity-withdrawn
                if withdrawn:
                    for scenario in ['outage','mitigated']:
                        db.execute('INSERT INTO SYN_MAINTENANCE VALUES(?,?,?,?,?,?,?,?)',('maintenance:'+g['ID']+':'+scenario,scenario,gid,g['ID'],'2026-07-15 00:00:00','2026-07-22 00:00:00',withdrawn,'planned_capacity_withdrawal'))
        routes=[]
        for i,e in enumerate(provinces):
            target=provinces[(i+1)%len(provinces)]
            if e['id']==target['id']:continue
            capacity=min(scales[e['id']],scales[target['id']])*.12
            routes.append(('transfer:'+str(i),e['id'],target['id'],.02,capacity))
        db.executemany('INSERT INTO SYN_TRANSFER_ROUTE VALUES(?,?,?,?,?,?)',[(*r,'aggregate_contract_transfer; not_verified_electrical_path') for r in routes])
        db.executemany('INSERT INTO SG_CON_CPSMTLINE_B VALUES(?,?,?,?)',[(r[0],'合成交换计划'+str(i),r[1],r[2]) for i,r in enumerate(routes)])
        db.executemany('INSERT INTO SYN_SCENARIO VALUES(?,?,?,?)',[(k,v,'synthetic',VERSION) for k,v in SCENARIOS.items()])
        oracle={}; windows={}
        aggregate=[e for e in entries if e['id'] not in scales]
        # Topological order: aggregate children before parents, reject missing cycles.
        ordered=[]; known=set(scales)
        remaining=list(aggregate)
        while remaining:
            ready=[e for e in remaining if all(c['id'] in known for c in entries if c.get('parent_id')==e['id'])]
            if not ready:raise ValueError('Catalog aggregation cycle')
            ordered.extend(ready);known.update(e['id'] for e in ready)
            remaining=[e for e in remaining if e not in ready]
        # A quick profile covers the same July dates as variants; research covers
        # the entire summer. Scenario comparisons always use their intersection.
        start_base=datetime(2026,6,1) if days>=51 else datetime(2026,7,15)
        for scenario in SCENARIOS:
            start=start_base if scenario=='baseline' else datetime(2026,7,15)
            n_days=days if scenario=='baseline' else variant_days
            windows[scenario]=[start.isoformat()+'+08:00',(start+timedelta(days=n_days)).isoformat()+'+08:00']
            soc={gid:scale*.08 for gid,scale in scales.items()}
            buckets={}; summary={}
            for step in range(n_days*96):
                now=start+timedelta(minutes=15*step); stamp=now.isoformat(sep=' ')
                h=now.hour+now.minute/60
                imports={gid:0. for gid in scales}
                transfer_rows=[]
                for rid,a,b,loss_factor,capacity in routes:
                    plan=capacity*(.5+.2*math.sin(2*math.pi*h/24))
                    limit=capacity*(.3 if scenario in {'outage','mitigated'} else 1)
                    send=min(plan,limit);loss=send*loss_factor
                    imports[a]-=send;imports[b]+=send-loss
                    transfer_rows.append((rid,scenario,stamp,plan,send,send-loss,loss,limit))
                db.executemany('INSERT INTO SYN_TRANSFER_TS_2026 VALUES(?,?,?,?,?,?,?,?)',transfer_rows)
                values={}
                for i,e in enumerate(provinces):
                    gid=e['id'];scale=scales[gid]
                    heat=6. if scenario in {'heatwave','outage','mitigated'} else 0.
                    temp=29+4*math.sin((h-9)*math.pi/12)+2*math.sin((now.timetuple().tm_yday-150)*math.pi/92)+heat
                    demand=scale*(.58+.16*math.exp(-((h-14)/4)**2)+.22*math.exp(-((h-19)/2.5)**2))*(1+max(0,temp-28)*.018)
                    if scenario=='renewable_surplus':demand*=.65
                    absolute_step=int((now-datetime(2026,1,1)).total_seconds()/900)
                    forecast=demand*(1+.025*math.sin(absolute_step*.17+i))
                    thermal_available=scale*(.55 if scenario in {'outage','mitigated'} else .85)
                    solar=max(0.,math.sin((h-6)*math.pi/12))
                    wind=.5+.25*math.sin(absolute_step*.09+i)
                    renewable=scale*(.26*solar+.15*wind)
                    if scenario=='renewable_surplus':renewable*=3.5
                    if scenario in {'outage','mitigated'}:renewable*=.55
                    storage=0.
                    if scenario=='mitigated':
                        # Four charge hours, four discharge hours. Efficiency losses explicit.
                        storage=-scale*.06 if 1<=h<5 else scale*.06*.95**2 if 17<=h<21 else 0.
                    soc[gid]+=(-storage*.95 if storage<0 else -storage/.95)*.25
                    dr=scale*.08 if scenario=='mitigated' and 17<=h<21 else 0.
                    loss=demand*(.025+.006*(demand/scale)**2)
                    required=demand-dr+loss-imports[gid]-storage
                    used_renewable=min(renewable,max(0.,required))
                    thermal=min(thermal_available,max(0.,required-used_renewable))
                    unserved=max(0.,required-used_renewable-thermal)
                    row=dict(zip(METRICS,[demand,forecast,thermal,thermal_available,renewable,used_renewable,imports[gid],storage,dr,unserved,loss,renewable-used_renewable,thermal_available-thermal]))
                    values[gid]=row
                    db.execute('INSERT INTO SG_CON_PWRGRID_H_WEATHERLIVE_2026 VALUES(?,?,?,?,?,?,?,?,?)',(gid,'synthetic:'+scenario,stamp,temp,55.,1010.,0.,180.,4+wind*3))
                    db.execute('INSERT INTO SYN_STORAGE_TS_2026 VALUES(?,?,?,?,?,?)',('storage:'+gid,scenario,stamp,storage,soc[gid],scale*.4))
                    db.execute('INSERT INTO SYN_DEMAND_RESPONSE_TS_2026 VALUES(?,?,?,?)',('dr:'+gid,scenario,stamp,dr))
                    issued=(now.replace(hour=0,minute=0)-timedelta(hours=12)).isoformat(sep=' ')
                    db.execute('INSERT INTO SYN_FORECAST_2026 VALUES(?,?,?,?,?,?)',(gid,scenario,issued,stamp,forecast,VERSION))
                    # Hourly unit detail over a bounded week, aligned to the exact model IDs.
                    if (step<7*96 or datetime(2026,7,15)<=now<datetime(2026,7,22)) and now.minute==0:
                        available=unit_available[gid] if scenario in {'outage','mitigated'} else {device:thermal_available/len(fleet[gid]) for device,_ in fleet[gid]}
                        db.executemany('INSERT INTO SYN_UNIT_OPERATION_2026 VALUES(?,?,?,?,?)',[(device,scenario,stamp,thermal*available[device]/thermal_available,available[device]) for device,_ in fleet[gid]])
                    if unserved>0 and now.minute==0:
                        db.execute('INSERT INTO SYN_ALERT VALUES(?,?,?,?,?,?,?,?)',('alert:'+gid+':'+scenario+':'+str(step),scenario,gid,stamp,'capacity_deficit',unserved,0.,'critical'))
                for entry in ordered:
                    children=[values[c['id']] for c in entries if c.get('parent_id')==entry['id']]
                    values[entry['id']]={key:sum(v[key] for v in children) for key in METRICS}
                for gid,row in values.items():
                    db.execute('INSERT INTO SYN_GRID_OPERATION_2026 VALUES('+','.join('?' for _ in range(16))+')',(gid,scenario,stamp,*row.values()))
                    for metric,value in row.items():
                        acc=summary.setdefault((gid,metric),{'count':0,'sum':0.,'min':value,'max':value})
                        acc['count']+=1;acc['sum']+=value;acc['min']=min(acc['min'],value);acc['max']=max(acc['max'],value)
                        buckets.setdefault((gid,metric),[]).append(value)
                if now.minute==45:
                    hour=now.replace(minute=0).isoformat(sep=' ')
                    # Preserve the production 60-column minute layout. The authored
                    # quarter-hour signal is held constant within each interval.
                    db.executemany('INSERT INTO SG_CON_PWRGRID_H1_MEA_2026 VALUES('+','.join('?' for _ in range(64))+')',[(gid,metric,'synthetic:'+scenario,hour,*[v[i//15] for i in range(60)]) for (gid,metric),v in buckets.items()])
                    buckets.clear()
            oracle[scenario]={gid:{metric:{**summary[(gid,metric)],'mean':summary[(gid,metric)]['sum']/summary[(gid,metric)]['count']} for metric in METRICS} for gid in values}
        db.execute('CREATE INDEX syn_operations_scenario_time ON SYN_GRID_OPERATION_2026(SCENARIO_ID,TIME,GRID_ID)')
        for scenario in SCENARIOS:
            for rid,*_ in routes:
                plans={}
                for stamp,power in db.execute('SELECT TIME,PLAN_MW FROM SYN_TRANSFER_TS_2026 WHERE ID=? AND SCENARIO_ID=? ORDER BY TIME',(rid,scenario)):
                    plans.setdefault(stamp[:10],[]).append(power)
                for day,powers in plans.items():
                    if len(powers)!=96:raise ValueError('Incomplete daily transfer plan')
                    issued=(datetime.fromisoformat(day)-timedelta(hours=12)).isoformat(sep=' ')
                    db.execute('INSERT INTO SG_CON_CPSMTLINE_F_TRANSTIELINEDAM_2026 VALUES('+','.join('?' for _ in range(102))+')',(rid,day,'synthetic:'+scenario,'PLAN_MW','forward',issued,*powers))
        counts={r[0]:db.execute('SELECT count(*) FROM "'+r[0]+'"').fetchone()[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND (name LIKE 'SYN_%' OR name LIKE '%WEATHER%')").fetchall()}
    config=json.loads((root/'gateway.json').read_text())
    from complete_synthetic_records import fill_history
    fill_history(root)
    columns=[f'V{i:02}' for i in range(60)]
    config.setdefault('database_series',[]).append(dict(id='grid.minute',object_table='main.SG_CON_PWRGRID_B',object_type='0101',table_pattern='main.SG_CON_PWRGRID_H1_MEA_{year}',value_columns=columns,sample_seconds=60,bucket_seconds=3600))
    for mapping_id, table, object_type, pattern, object_column in (
        ('plant.minute','SG_CON_PLANT_B','0111','main.SG_CON_PLANT_H1_MEA_{year}','ID'),
        ('storage_unit.minute','SG_CON_ESUNIT_B','0160','main.SG_CON_ESUNIT_H1_MEA_{year}','ID'),
        ('winding.minute','SG_DEV_TRANSFMWD_B','1312','main.SG_DEV_TRANSFMWD_H1_MEA_{year}','ID'),
        ('line_end.minute','SG_DEV_ACLINEEND_B','1210','main.SG_DEV_ACLINE_H1_MEA_{year}','ACLINEEND_ID')):
        config['database_series'].append(dict(id=mapping_id,object_table='main.'+table,object_type=object_type,object_column=object_column,table_pattern=pattern,value_columns=columns,sample_seconds=60,bucket_seconds=3600))
    config.setdefault('datasets',[]).extend(dict(id=f'business.{e["id"]}.{scenario}.{metric}',backend='database',database_mapping='grid.minute',object_id=e['id'],measurement_id=metric,source_id='synthetic:'+scenario,object_name=e['name'],indicator=label,unit=unit,value_kind='power',semantics_confirmed=True,origin='synthetic',step_minutes=1,available_start=windows[scenario][0],available_end=windows[scenario][1],definition='合成规划场景；正净受入、正储能放电；分钟源序列由15分钟合成信号零阶保持生成；禁止混合场景或重复汇总父子电网。') for e in entries for scenario in SCENARIOS for metric,(label,unit) in METRICS.items())
    _write(root/'gateway.json',config)
    themes=[dict(id=i,name=n,scenarios=s,dependencies=d,acceptance=a) for i,n,s,d,a in THEMES]
    manifest=dict(origin='synthetic',version=VERSION,parameters=dict(days=days,variant_days=variant_days),timezone='Asia/Shanghai',interval_minutes=15,native_series_sample_seconds=60,native_series_generation='zero-order hold of authored quarter-hour signal; V00..V59 retain minute semantics',soc_convention='SOC_MWH is end-of-interval; TIME is interval start',interval='[start,end)',windows=windows,metrics={k:dict(name=v[0],unit=v[1]) for k,v in METRICS.items()},themes=themes,table_counts=counts,oracle=oracle,scenario_changes={'heatwave':['temperature +6 Celsius'], 'outage':['temperature +6 Celsius','thermal capacity .85 to .55 of scale','transfer limit to30%','renewable availability to55% (assumed low-wind/cloud event)'],'mitigated':['same outage assumptions','storage daily charge/discharge','17:00..21:00 demand curtailment'],'renewable_surplus':['demand to65%','renewable availability x3.5']},limitations=[
        'Seasonal planning balances are synthetic envelopes, not full-season AC power-flow solutions.',
        'Fleet capacity scenarios link source generator IDs but are not nameplate ratings.',
        'Transfer contracts are explicit aggregate exchanges, not verified physical branch paths.',
        'Grid loss is a declared demand-dependent formula; transfer loss is separately conserved.',
        'Unit detail is hourly for the first seven days and July15..21 comparison week; missing periods are not fabricated.',
        'N-1 topology effects require specialist/native solver validation; capacity outages alone do not prove N-1 security.',
        'Weather stations cover provincial representative stations; regional temperatures are not summed.',
    ])
    _write(root/'business-manifest.json',manifest)
    return manifest


def analyze(root):
    """Independent SQL acceptance against stored rows; no external model invocation."""
    root=Path(root)
    with sqlite3.connect('file:'+str(root/'data.sqlite')+'?mode=ro',uri=True) as db:
        national=next(e['id'] for e in json.loads((root/'catalog.json').read_text())['entries'] if e['level']=='national')
        windows=json.loads((root/'business-manifest.json').read_text())['windows']
        left=max(v[0] for v in windows.values()).replace('T',' ').replace('+08:00','')
        right=min(v[1] for v in windows.values()).replace('T',' ').replace('+08:00','')
        if left>=right:raise ValueError('No common scenario window')
        result={'origin':'synthetic','scenarios':{},'checks':{},'comparison_window':[left,right],'comparison_timezone':'Asia/Shanghai'}
        for r in db.execute('''SELECT SCENARIO_ID,max(LOAD_MW),sum(UNSERVED_MW)*.25,sum(CURTAILMENT_MW)*.25,
            sum(LOSS_MW)*.25,sum(DR_MW)*.25,min(RESERVE_MW),sum(abs(LOAD_MW-FORECAST_MW))/sum(LOAD_MW)
            FROM SYN_GRID_OPERATION_2026 WHERE GRID_ID=? AND TIME>=? AND TIME<? GROUP BY SCENARIO_ID''',(national,left,right)):
            result['scenarios'][r[0]]=dict(zip(['peak_load_mw','unserved_mwh','curtailment_mwh','loss_mwh','demand_response_mwh','min_reserve_mw','forecast_wape'],r[1:]))
        residual=db.execute('''SELECT max(abs(THERMAL_MW+RENEWABLE_MW+NET_IMPORT_MW+STORAGE_MW-
            (LOAD_MW-DR_MW-UNSERVED_MW+LOSS_MW))) FROM SYN_GRID_OPERATION_2026''').fetchone()[0]
        storage_bad=db.execute('SELECT count(*) FROM SYN_STORAGE_TS_2026 WHERE SOC_MWH<-.000001 OR SOC_MWH>CAPACITY_MWH+.000001').fetchone()[0]
        transfer_error=db.execute('SELECT max(abs(SEND_MW-RECEIVE_MW-LOSS_MW)) FROM SYN_TRANSFER_TS_2026').fetchone()[0] or 0.
        unit_bad=db.execute('''SELECT count(*) FROM SYN_UNIT_OPERATION_2026 u JOIN SYN_FLEET f ON f.ID=u.ID
            WHERE u.P_MW>u.AVAILABLE_MW+.000001 OR u.AVAILABLE_MW>f.P_MAX_MW+.000001 OR u.P_MW<-.000001''').fetchone()[0]
        maintenance_bad=db.execute('''SELECT count(*) FROM SYN_MAINTENANCE m JOIN SYN_FLEET f ON f.ID=m.DEVICE_ID
            WHERE m.UNAVAILABLE_MW>f.P_MAX_MW+.000001''').fetchone()[0]
        forecast_bad=db.execute('SELECT count(*) FROM SYN_FORECAST_2026 WHERE ISSUED_AT>=TARGET_TIME').fetchone()[0]
        soc_error=0.
        for sid,scenario in db.execute('SELECT DISTINCT ID,SCENARIO_ID FROM SYN_STORAGE_TS_2026'):
            eta_c,eta_d,previous=db.execute('SELECT ETA_CHARGE,ETA_DISCHARGE,INITIAL_SOC_MWH FROM SYN_STORAGE WHERE ID=?',(sid,)).fetchone()
            for power,soc in db.execute('SELECT P_MW,SOC_MWH FROM SYN_STORAGE_TS_2026 WHERE ID=? AND SCENARIO_ID=? ORDER BY TIME',(sid,scenario)):
                expected=previous+(-power*eta_c if power<0 else -power/eta_d)*.25
                soc_error=max(soc_error,abs(soc-expected));previous=soc
        result['checks']={'balance':residual<1e-6,'storage_bounds':storage_bad==0,'storage_recurrence':soc_error<1e-6,
                          'transfer_balance':transfer_error<1e-6,'unit_limits':unit_bad==0,
                          'maintenance_capacity':maintenance_bad==0,'forecast_causality':forecast_bad==0}
        result['max_balance_residual_mw']=residual
        result['accounting_checks_passed']=all(result['checks'].values())
        result['scope']='Synthetic accounting/temporal checks; not N-1 or full-season AC verification'
    return result
