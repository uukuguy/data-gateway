"""Read-only acceptance of current gateway code against an existing business SQLite copy.

No fixture generation, snapshot import, aggregate-cache startup, or live Dameng/bus calls.
Only a redacted summary is retained; business values are checked inside this process.
"""
import argparse
from contextlib import contextmanager
import asyncio
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time

from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT=Path(__file__).resolve().parents[1]


def require(value, message):
    if not value: raise AssertionError(message)


@contextmanager
def readonly(path):
    db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=20)
    db.row_factory=sqlite3.Row
    db.execute('PRAGMA query_only=ON')
    deadline=time.monotonic()+20
    db.set_progress_handler(lambda: int(time.monotonic()>deadline),1000)
    try:
        yield db
    finally:
        db.close()


def source_row(metadata, data, table, sql_tail, parameters):
    with readonly(metadata) as db:
        info=db.execute('SELECT physical_name,storage,imported FROM _dg_tables WHERE source_schema=? AND source_table=?',
                        ('SG_DATACENTER',table)).fetchone()
    require(info and info['imported'],'Required business table not imported: '+table)
    physical='"'+info['physical_name'].replace('"','""')+'"'
    with readonly(metadata if info['storage']=='metadata' else data) as db:
        rows=db.execute('SELECT * FROM '+physical+' '+sql_tail,parameters).fetchall()
    require(len(rows)==1,'Independent read must resolve one business row: '+table)
    return dict(rows[0])


async def verify(config, state, metadata, data, runtime_python=None):
    env={k:v for k,v in os.environ.items() if not k.startswith('DATA_GATEWAY_')}
    env.update(DATA_GATEWAY_STATE_DIR=str(state), PYTHONPATH=os.pathsep.join(str(ROOT/p) for p in
        ['src','providers/grid-database/src','providers/epri-service-bus/src']))
    env['DATA_GATEWAY_AGGREGATE_AUTOSTART']='0'
    if runtime_python:
        env.pop('PYTHONPATH', None)
    parameters=StdioServerParameters(command=str(runtime_python) if runtime_python else sys.executable,
        args=(['-I'] if runtime_python else [])+['-m','data_gateway','--config',str(config),'--transport','stdio'],env=env,cwd=str(state.parent))
    checks=[]
    async with stdio_client(parameters) as (reader,writer):
        async with ClientSession(reader,writer) as session:
            await session.initialize()
            definitions={t.name:t for t in (await session.list_tools()).tools}
            require('query_measurement_history' not in definitions,'Bus must not be enabled for this acceptance')
            async def call(name,args,expected=('ok','partial')):
                began=time.monotonic()
                Draft202012Validator(definitions[name].inputSchema).validate(args)
                response=await session.call_tool(name,args)
                value=response.structuredContent
                require(isinstance(value,dict),'Missing structured response: '+name)
                Draft202012Validator(definitions[name].outputSchema).validate(value)
                entry={'tool':name,'status':value['status'],'seconds':round(time.monotonic()-began,3),
                       'gap_reasons':[g['reason'] for g in value.get('gaps',[])],
                       'response_sha256':hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()}
                checks.append(entry)
                print(json.dumps(entry,ensure_ascii=False),flush=True)
                require(value['status'] in expected,'Unexpected business result: '+name+' ('+value['status']+')')
                return value
            await call('discover_gateway',{})
            await call('discover_business_services',{})
            await call('search_data_catalog',{'query':'电网','limit':5})
            await call('describe_data_table',{'table':'SG_CON_PWRGRID_B'})
            found=await call('find_business_objects',{'object_type':'grid','object_id':'0101110000'})
            ref=found['data']['objects'][0]['object_ref']
            detail=await call('get_business_object',{'object_ref':ref})
            direct=source_row(metadata,data,'SG_CON_PWRGRID_B','WHERE ID=? LIMIT 2',('0101110000',))
            require(detail['data']['object']['name']==direct['NAME'],'Object detail differs from direct SQLite read')
            first=await call('get_region_members',{'scope':ref,'limit':5})
            require(first['data']['next_offset'] is not None,'Expected a multi-page business region')
            second=await call('get_region_members',{'scope':ref,'limit':5,'offset':first['data']['next_offset'],'expected_scope_ref':first['data']['scope_ref']})
            require({x['object_ref']['object_id'] for x in first['data']['members']}.isdisjoint(
                    x['object_ref']['object_id'] for x in second['data']['members']),'Pagination repeated region members')
            metrics=await call('list_object_metrics',{'object_ref':ref})
            power=next(m for m in metrics['data']['metrics'] if m['measurement_id']=='11012001')
            metric=next(q['metric_ref'] for q in power['query_options'] if q['sample_seconds']==60)
            window={'start_time':'2025-06-01T00:00:00+08:00','end_time':'2025-06-01T00:05:00+08:00'}
            sources=await call('discover_metric_sources',{'metric_ref':metric,**window})
            require(any(s['source_id']=='0021110000' for s in sources['data']['sources']),'Expected source not available in business snapshot')
            series=await call('query_object_series',{'metric_ref':metric,'source_id':'0021110000',**window})
            points=series['data']['points']
            require(len(points)==5,'Five-minute business slice did not return five points')
            direct_series=source_row(metadata,data,'SG_CON_PWRGRID_H1_MEA_2025',
                'WHERE ID=? AND DATASOURCE_ID=? AND MEAS_TYPE=? AND CREATE_TIME>=? AND CREATE_TIME<? LIMIT 2',
                ('0101110000','0021110000','11012001','2025-06-01 00:00:00','2025-06-01 01:00:00'))
            require(all(math.isclose(float(p['value']),float(direct_series[f'V{i:02d}']),rel_tol=1e-12) for i,p in enumerate(points)),
                    'Native minute values differ from direct SQLite read')
            stats=await call('query_database_series',{'mapping':'grid.minute','object_id':'0101110000','measurement_id':'11012001',
                'source_id':'0021110000',**window,'statistics':['min','max','mean','count'],'cache_mode':'bypass'})
            stats_data=stats['data'][0]['result']['data']
            require(stats_data['count']==5,'Statistics count mismatch')
            for key,expected in [('min',min(p['value'] for p in points)),('max',max(p['value'] for p in points)),
                                 ('mean',sum(p['value'] for p in points)/5)]:
                actual=stats_data[key]['value'] if isinstance(stats_data[key],dict) else stats_data[key]
                require(math.isclose(actual,expected,rel_tol=1e-12),'Statistics mismatch: '+key)
            seconds=await call('query_database_series',{'mapping':'grid.frequency.seconds','object_id':'0101110000','measurement_id':'00001001',
                'source_id':'0021110000','start_time':'2025-01-01T00:00:00+08:00','end_time':'2025-01-01T00:00:05+08:00'})
            require(len(seconds['data']['points'])==5,'Second-resolution business slice failed')
            query={'table':'SG_CON_PWRGRID_B','columns':['t.ID','t.NAME'],'filters':[{'field':'t.ID','op':'eq','value':ref['object_id']}],'limit':2}
            prepared=await call('prepare_data_query',{'request':query})
            rows=await call('execute_data_query',{'request':query,'expected_query_ref':prepared['data']['query_ref']})
            require(rows['data']['rows']==[{'t.ID':direct['ID'],'t.NAME':direct['NAME']}],'Structured query differs from direct SQLite read')
            units=await call('query_source_records',{'table':'SG_DIC_MEASTYPE','columns':['CODE','DIMENSION'],'filters':{'CODE':'1001'},'limit':2})
            require(units['data']['rows'] and units['data']['rows'][0]['DIMENSION']=='Hz','Frequency unit dictionary mismatch')
            region=await call('list_region_objects',{'scope':ref,'object_type':'substation','limit':3})
            require(region['data']['total_objects']>0,'Region object inventory empty')
            await call('discover_power_resource_types',{})
            resources=await call('list_power_resources',{'resource_type':'storage','limit':3})
            require(resources['data']['resources'],'Resource inventory empty')
            weather_objects=await call('find_business_objects',{'object_type':'grid','object_id':'0101420502'})
            weather=await call('query_grid_weather',{'object_ref':weather_objects['data']['objects'][0]['object_ref'],
                'start_time':'2025-06-12T10:00:00+08:00','end_time':'2025-06-12T10:01:00+08:00','source_id':'0021990100'})
            require(weather['data']['observations'],'Weather slice empty')
            events=await call('query_distribution_events',{'event_type':'breaker_signal','start_time':'2026-01-01T00:00:00+08:00',
                'end_time':'2026-01-02T00:00:00+08:00'})
            require(events['data']['events'],'Event slice empty')
            routes=await call('find_transfer_routes',{'route_type':'corridor','route_id':'043099010003000765'})
            plans=await call('query_transfer_plans',{'route_ref':routes['data']['routes'][0]['route_ref'],'trading_date':'2024-08-05','plan_type':'day_ahead'})
            require(plans['data']['plans'],'Plan slice empty')
            return {'status':'passed','transport':'real MCP stdio, '+('installed release in isolated Python' if runtime_python else 'current source in separate process'),'published_tools':len(definitions),
                'checks':checks,'direct_sqlite_crosschecks':['object identity/name','five minute values','structured row'],
                'scope':'Existing local business SQLite copy; sampled windows, not full data coverage',
                'live_dameng_verified':False,'cache_rebuild_started':False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,default=ROOT/'config/gateway.database.sqlite.json')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--runtime-python',type=Path,help='Validate an installed release in isolated Python mode')
    args=parser.parse_args()
    original=args.config.resolve();settings=json.loads(original.read_text())
    require(settings.get('data_backend')=='database' and settings['database']['driver']=='sqlite','Requires existing SQLite business configuration')
    require(settings['database'].get('origin')!='synthetic','Synthetic fixtures are not accepted')
    files={k:(original.parent/settings['database'][k]).resolve() for k in ['metadata_path','data_path']}
    require(all(p.is_file() for p in files.values()),'Business SQLite files not found')
    before={k:(p.stat().st_size,p.stat().st_mtime_ns) for k,p in files.items()}
    args.output.mkdir(parents=True,exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='business-sqlite-acceptance-') as temp:
        root=Path(temp)
        settings['database'].update({k:str(p) for k,p in files.items()})
        settings['limits']={**settings.get('limits',{}),'cache_path':None}
        # Preserve model declarations but isolate any incidental derived files.
        if settings.get('network_models'):
            model=settings['network_models']
            if model.get('rules_path'):model['rules_path']=str((original.parent/model['rules_path']).resolve())
            model['cache_path']=str(root/'models')
        settings['measurement']={'mode':'disabled'}
        settings.pop('external_mcp',None)
        path=root/'gateway.json';path.write_text(json.dumps(settings))
        try:
            summary=asyncio.run(verify(path,root/'state',files['metadata_path'],files['data_path'],args.runtime_python))
        except Exception as exc:
            (args.output/'summary.json').write_text(json.dumps({'status':'failed','error_type':type(exc).__name__,'scope':'existing local business SQLite'},indent=2)+'\n')
            raise
    unchanged=all((p.stat().st_size,p.stat().st_mtime_ns)==before[k] for k,p in files.items())
    require(unchanged,'Business SQLite file size or modification time changed')
    summary.update(database_files_unchanged=True,source_id=settings['database'].get('source_id'),
                   database_bytes={k:v[0] for k,v in before.items()})
    (args.output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'status':'passed','checks':len(summary['checks']),'database_files_unchanged':True},ensure_ascii=False))


if __name__=='__main__':main()
