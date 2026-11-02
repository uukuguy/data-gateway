#!/usr/bin/env python3
"""Install the actual offline archives and exercise backend choice without touching old deployments."""
import argparse
import asyncio
from datetime import timedelta
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tarfile
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

ROOT=Path(__file__).resolve().parents[1]


def command(argv,cwd=None,env=None):
    result=subprocess.run(list(map(str,argv)),cwd=cwd,env=env,text=True,capture_output=True)
    if result.returncode:raise RuntimeError('Command failed: '+str(argv[:3])+'\n'+result.stderr[-3000:])
    return result.stdout


def fixture(directory):
    directory.mkdir(parents=True,exist_ok=True)
    definitions={
        'SG_CON_PWRGRID_B':(['ID','NAME','PARENT_ID'],[['0101990100','国家电网',None],['0101990101','华北电网','0101990100']]),
        'SG_CON_SUBSTATION_B':(['ID','NAME','PG_ID'],[['s1','站一','0101990101'],['s2','站二','0101990101']]),
        'SG_CON_PLANT_B':(['ID','NAME','CONNECTIVE_PG_ID'],[]),
        'SG_DEV_ACLINE_B':(['ID','NAME','START_ST_ID','END_ST_ID','VOLTAGE_TYPE','LENGTH'],[['l','线路','s1','s2','1003','12']]),
        'SG_DEV_ACLINEEND_B':(['ID','NAME','LINE_ID','ST_ID'],[['e1','端一','l','s1'],['e2','端二','l','s2']]),
        'SG_CON_PWRGRID_R_TOPO':(['ID','FIRST_NODE_ID','SECOND_NODE_ID'],[['e1','n1',None],['e2','n2',None]]),
        'SG_CON_PWRGRID_P_NODE':(['ID','TYPE'],[['n1','source'],['n2','source']]),
    }
    from data_gateway.network_model_source import EQUIPMENT
    for kind,name in EQUIPMENT.items():
        definitions.setdefault(name,(['ID','NAME','ST_ID','VOLTAGE_TYPE']+(['TRANSFM_ID'] if kind=='windings' else []),[]))
    connections={name:sqlite3.connect(directory/(name+'.sqlite')) for name in ['metadata','data']}
    try:
        for c in connections.values():
            c.execute('CREATE TABLE _dg_info(key TEXT PRIMARY KEY,value TEXT)')
            c.executemany('INSERT INTO _dg_info VALUES(?,?)',[('state','complete'),('snapshot_id','offline-validation-fixture'),('bundle_id','fixture-v1')])
        metadata=connections['metadata'];data=connections['data']
        metadata.execute('CREATE TABLE _dg_tables(source_schema TEXT,source_table TEXT,physical_name TEXT,storage TEXT,category TEXT,row_count INTEGER,schema_json TEXT,imported INTEGER)')
        for name,(columns,rows) in definitions.items():
            data.execute('CREATE TABLE "'+name+'"('+','.join('"'+n+'" TEXT' for n in columns)+')')
            if rows:data.executemany('INSERT INTO "'+name+'" VALUES('+','.join('?' for _ in columns)+')',rows)
            data.execute('CREATE INDEX "idx_'+name+'" ON "'+name+'"(ID)')
            schema={'columns':[{'name':n,'type_name':'VARCHAR','encoding':'text'} for n in columns],
                'primary_and_unique_keys':[{'CONSTRAINT_TYPE':'P','COLUMN_NAME':'ID','POSITION':1}]}
            metadata.execute('INSERT INTO _dg_tables VALUES(?,?,?,?,?,?,?,?)',('SG_DATACENTER',name,name,'data','full_model',len(rows),json.dumps(schema),1))
        for c in connections.values():c.commit()
    finally:
        for c in connections.values():c.close()
    (directory/'manifest.json').write_text(json.dumps({'complete':True,'snapshot_id':'offline-validation-fixture','bundle_id':'fixture-v1'}))
    return directory.resolve()


def env_values(path):
    return dict(line.split('=',1) for line in path.read_text().splitlines() if line and not line.startswith('#') and '=' in line)


async def mcp_validate(url,token,expect_backend,models=False):
    async with httpx.AsyncClient(trust_env=False,timeout=180,headers={'Authorization':'Bearer '+token}) as client:
        async with streamable_http_client(url,http_client=client) as (reader,writer,_):
            async with ClientSession(reader,writer,read_timeout_seconds=timedelta(seconds=180)) as session:
                await session.initialize();tools=(await session.list_tools()).tools
                expected=50 if expect_backend=='sqlite' else 48
                assert len(tools)==expected,(expect_backend,len(tools))
                async def call(name,**args):
                    r=await session.call_tool(name,args);d=r.structuredContent
                    assert not r.isError and d['status'] in ['ok','partial'],(name,d)
                    return d['data']
                caps=await call('discover_data_capabilities');assert caps['database_driver']==expect_backend
                discovery=await call('discover_network_models')
                assert discovery['formats']['pandapower']['version']=='3.4.0'
                assert discovery['formats']['pypsa']['version']=='1.3.0'
                report={'tool_count':len(tools),'backend':expect_backend,'formats':discovery['formats'],
                        'source_catalog_status':caps['autonomous_exploration']['inventory']['status']}
                if expect_backend=='dameng':
                    assert not caps['autonomous_exploration']['sql_execution']['sql_text_supported']
                    assert report['source_catalog_status']=='not_scanned'
                    report['source_connection_verified']=False
                    return report
                sql='WITH x AS (SELECT ID,NAME FROM g) SELECT ID,NAME,ROW_NUMBER() OVER(ORDER BY ID) AS rn FROM x ORDER BY ID'
                result=await call('execute_readonly_sql',sql=sql,tables={'g':'SG_DATACENTER.SG_CON_PWRGRID_B'},max_rows=5)
                assert result['rows'] and not result['llm_required']
                report['native_sql_verified']=True
                if models:
                    report['models']=[]
                    for fmt in ['pandapower','pypsa']:
                        job=await call('build_network_model',scope_id='north',target_format=fmt,purpose='demo_power_flow')
                        for _ in range(300):
                            if job['state'] not in ['queued','running']:break
                            await asyncio.sleep(.2);job=await call('get_network_model_job',job_ref=job['job_ref'])
                        assert job['state']=='succeeded',job
                        artifact=await call('get_network_model_artifact',artifact_ref=job['artifact_ref'])
                        assert artifact['quality']['demo_only'] and artifact['engine_version']==('3.4.0' if fmt=='pandapower' else '1.3.0')
                        chunk=await call('read_network_model_artifact',artifact_ref=job['artifact_ref'],offset=0,length=1024)
                        assert chunk['bytes']>0
                        report['models'].append({'format':fmt,'quality':artifact['quality'],'engine_version':artifact['engine_version'],
                            'sha256':artifact['sha256'],'loaded_counts':artifact['loaded_counts'],'artifact_ref':job['artifact_ref'],'cache_hit':job['cache_hit']})
                return report


async def validate(args,arch,index):
    output=args.output/arch;output.mkdir(parents=True,exist_ok=True)
    archives=list(args.package_dir.glob('*-linux-'+arch+'.tar.gz'))
    assert len(archives)==1,archives
    destination=output/'installed';destination.mkdir(exist_ok=True)
    with tarfile.open(archives[0]) as archive:archive.extractall(destination,filter='data')
    bundle=next(p for p in destination.iterdir() if p.is_dir())
    metadata=json.loads((bundle/'package.json').read_text());assert len(metadata['images'])==1
    assert metadata['images'][0]['platform']=='linux/'+arch
    image=metadata['images'][0]['image']
    data=fixture(output/'fixture')
    project='sgai-offline-test-'+arch
    port=args.port_base+index*10;ui_port=port+1
    env=dict(os.environ,DATA_GATEWAY_ARCH=arch)
    report={'status':'running','architecture':arch,'host_mode':'native' if arch=='arm64' else 'emulated_on_arm64',
            'archive':str(archives[0]),'release':metadata['release'],'fixture_only':True,'image':image}
    async def shell(*params):return await asyncio.to_thread(command,['sh',bundle/'gateway.sh',*params],bundle,env)
    try:
        await asyncio.to_thread(command,['sh',bundle/'install.sh','--backend','sqlite','--sqlite-dir',data,
            '--public-host','127.0.0.1','--port',str(port),'--workbench-port',str(ui_port),'--project-name',project],bundle,env)
        doctor=await shell('doctor');report['doctor_sqlite']=json.loads(doctor.splitlines()[-1])
        await shell('start')
        values=env_values(bundle/'.env');token=values['DATA_GATEWAY_TOKEN']
        report['sqlite']=await mcp_validate(f'http://127.0.0.1:{port}/mcp',token,'sqlite',models=True)
        async with httpx.AsyncClient(trust_env=False,timeout=60) as c:
            assert (await c.post(f'http://127.0.0.1:{port}/mcp',json={})).status_code==401
            ui=(await c.get(f'http://127.0.0.1:{ui_port}/api/config')).json()
            assert ui['gateway']['url']==f'http://127.0.0.1:{port}/mcp'
        # Switch the SAME deployment/ports/token to Dameng. Credentials intentionally target no database.
        credentials=output/'test-connection.json'
        credentials.write_text(json.dumps({'user':'not-a-real-account','password':'test-only','server':'127.0.0.1','port':9}));credentials.chmod(0o600)
        await shell('start','--backend','dameng','--dameng-config',credentials.resolve())
        assert env_values(bundle/'.env')['DATA_GATEWAY_TOKEN']==token
        report['dameng']=await mcp_validate(f'http://127.0.0.1:{port}/mcp',token,'dameng')
        report['dameng']['validation_scope']='Native driver, config/startup, offline discovery; test-only unreachable endpoint, not production connectivity'
        # Return to SQLite: the completed model cache and token must survive the backend round trip.
        await shell('start','--backend','sqlite','--sqlite-dir',data)
        report['sqlite_after_switch']=await mcp_validate(f'http://127.0.0.1:{port}/mcp',token,'sqlite',models=True)
        assert all(m['cache_hit'] for m in report['sqlite_after_switch']['models'])
        report['checks']={'offline_install':True,'sqlite_and_dameng_startup':True,'backend_switch_preserves_token':True,
            'readonly_sql':True,'workbench_same_gateway':True,'both_model_formats':True,'authentication':True}
        report['status']='passed'
    except Exception as exc:
        report.update(status='failed',error=str(exc)[-3000:])
        raise
    finally:
        try:await shell('stop')
        except Exception as cleanup:report['cleanup_error']=str(cleanup)[-1000:]
        (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    return report


async def main(args):
    args.output=args.output.resolve();args.package_dir=args.package_dir.resolve()
    args.output.mkdir(parents=True,exist_ok=True)
    reports=[]
    for index,arch in enumerate(args.architectures):
        report=await validate(args,arch,index);reports.append(report)
        print(arch+' offline install/backend switch/native models passed',flush=True)
    (args.output/'report.json').write_text(json.dumps({'status':'passed','platforms':reports},ensure_ascii=False,indent=2)+'\n')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package-dir',type=Path,default=Path('dist/offline-20261025'))
    parser.add_argument('--output',type=Path,default=Path('runtime/offline-release-validation'))
    parser.add_argument('--architectures',nargs='+',choices=['amd64','arm64'],default=['arm64','amd64'])
    parser.add_argument('--port-base',type=int,default=19320)
    asyncio.run(main(parser.parse_args()))
