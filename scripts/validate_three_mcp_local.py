"""Three isolated loopback MCP processes and a synthetic Dubbo fixture; no intranet."""
import argparse
import asyncio
from contextlib import AsyncExitStack, ExitStack
from datetime import datetime
import json
import os
from pathlib import Path
import secrets
import socket
import socketserver
import sqlite3
import subprocess
import sys
import tempfile
import threading

import httpx
from jsonschema import Draft202012Validator
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parents[1]
SERVICE = 'dcloud.bigdata.measure.ConMeasureHis'
METHOD = 'PwrgridConMeasure'
START = '2021-01-01T00:00:00+08:00'
END = '2021-01-01T00:30:00+08:00'
EPOCH = int(datetime.fromisoformat(START).timestamp()*1000)
SOURCE = 'synthetic-three-mcp'


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n')


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        return sock.getsockname()[1]


def fixture(path):
    with sqlite3.connect(path) as db:
        db.executescript('''CREATE TABLE SG_CON_PWRGRID_B(ID TEXT PRIMARY KEY, NAME TEXT, PARENT_ID TEXT);
            CREATE TABLE SG_SYS_MEAS_B(MEAS_ID TEXT PRIMARY KEY,OBJ_ID TEXT,TABLE_NAME_ENG TEXT,NAME_CHN TEXT,DESCR TEXT,MEAS_TYPE TEXT);
            CREATE TABLE SG_DIC_MEASTYPE(CODE TEXT PRIMARY KEY,DIMENSION TEXT);
            CREATE TABLE SYN_READINGS(ID TEXT,TIME INTEGER,VALUE REAL,QUALITY INTEGER,PRIMARY KEY(ID,TIME));
            CREATE TABLE PRIVATE_DATA(SECRET TEXT);''')
        db.executemany('INSERT INTO SG_CON_PWRGRID_B VALUES(?,?,NULL)',
            [('0001','合成同名电网'),('0002','合成同名电网'),('0003','合成故障电网')])
        db.execute("INSERT INTO SG_SYS_MEAS_B VALUES('M001','grid','SG_CON_PWRGRID_B','合成有功','仅联调夹具明确绑定','p')")
        db.execute("INSERT INTO SG_DIC_MEASTYPE VALUES('p','MW')")
        db.executemany('INSERT INTO SYN_READINGS VALUES(?,?,?,?)',
            [('0001',EPOCH,0,1),('0001',EPOCH+900000,99,0),('0002',EPOCH,7,1)])


class BusFixture(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self):
        self.calls = []
        super().__init__(('127.0.0.1',0), BusHandler)


class BusHandler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(5)
        command = self.rfile.readline(100000).decode().strip()
        if command == 'ls':
            answer = SERVICE
        elif command == 'ls -l '+SERVICE:
            answer = f'com.alibaba.fastjson.JSONObject {METHOD}(dcloud.bigdata.measure.MeasDataRequest)'
        elif command.startswith(f'invoke {SERVICE}.{METHOD}(') and command.endswith(')'):
            request = json.loads(command.split('(',1)[1][:-1])
            self.server.calls.append(request)
            ids = [obj['sgDevId'] for obj in request['ids']]
            if '0003' in ids:
                packet = {'code':500,'message':'synthetic source failure'}
            else:
                records = [{'time':EPOCH,'value':0,'isNull':1}, {'time':EPOCH+900000,'value':99,'isNull':0}]
                packet = {'code':200,'result':{json.dumps(obj):[
                    row for row in records if request['startTime'] <= row['time'] <= request['endTime']]
                    for obj in request['ids'] if obj['sgDevId']=='0001'}}
            answer = json.dumps(packet)
        else:
            answer = json.dumps({'code':500,'message':'unexpected synthetic command'})
        self.wfile.write((answer+'\ndubbo>').encode())


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def launch(stack, root, name, module, config, token, extra_env=None):
    port = free_port()
    path = root/(name+'.json')
    write_json(path, config)
    env = os.environ.copy()
    # Do not inherit real gateway credentials/configuration into the temporary lab.
    env = {k:v for k,v in env.items() if not k.startswith('DATA_GATEWAY_')}
    paths = [ROOT/'src', ROOT/'providers/epri-service-bus/src', ROOT/'providers/grid-database/src',
             ROOT/'services/epri-catalog-mcp/src', ROOT/'services/epri-query-mcp/src']
    env.update(PYTHONPATH=os.pathsep.join(map(str,paths)))
    env.update(extra_env or {})
    log = stack.enter_context((root/(name+'.log')).open('w'))
    process = subprocess.Popen([sys.executable,'-m',module,'--config',str(path),'--host','127.0.0.1','--port',str(port)],
                               cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
    stack.callback(stop,process)
    return {'name':name,'url':f'http://127.0.0.1:{port}/mcp','token':token,'process':process,'log':root/(name+'.log')}


async def connect(stack, entry):
    async with httpx.AsyncClient(trust_env=False, timeout=1) as probe:
        for _ in range(100):
            if entry['process'].poll() is not None:
                raise RuntimeError(entry['name']+' failed to start: '+entry['log'].read_text()[-3000:])
            try:
                if (await probe.get(entry['url'].replace('/mcp','/health'))).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.1)
        else:
            raise RuntimeError(entry['name']+' startup timed out')
    http = await stack.enter_async_context(httpx.AsyncClient(trust_env=False, timeout=15,
        headers={'Authorization':'Bearer '+entry['token']}))
    reader,writer,_ = await stack.enter_async_context(streamable_http_client(entry['url'],http_client=http))
    session = await stack.enter_async_context(ClientSession(reader,writer))
    await session.initialize()
    return session


async def scenario(entries, bus):
    evidence = []
    async with AsyncExitStack() as stack:
        sessions = {name:await connect(stack, entry) for name,entry in entries.items()}
        definitions = {name:{tool.name:tool for tool in (await session.list_tools()).tools} for name,session in sessions.items()}
        catalogs = {name:set(tools) for name,tools in definitions.items()}
        for tools in definitions.values():
            for tool in tools.values():
                require(tool.outputSchema is not None, 'Fixture entry has no output schema')
                Draft202012Validator.check_schema(tool.inputSchema)
                Draft202012Validator.check_schema(tool.outputSchema)
        require(len(catalogs['catalog'])==11 and len(catalogs['query'])==5, 'Independent tool sets changed')
        require('query_measurement_batch' in catalogs['bus'], 'Batch tool not published')
        require('execute_data_query' not in catalogs['catalog'] and 'query_source_records' not in catalogs['bus'], 'Access boundary leaked')
        async def call(service, name, arguments, expected='ok'):
            definition=definitions[service][name]
            Draft202012Validator(definition.inputSchema).validate(arguments)
            reply = await sessions[service].call_tool(name,arguments)
            packet = reply.structuredContent
            require(isinstance(packet,dict), f'{service}/{name} missing structured result: {reply}')
            Draft202012Validator(definition.outputSchema).validate(packet)
            evidence.append({'service':service,'tool':name,'arguments':arguments,'result':packet})
            if expected is not None:
                require(packet['status']==expected, f'{service}/{name}: {packet}')
            return packet

        for name,entry in entries.items():
            async with httpx.AsyncClient(trust_env=False) as client:
                wrong = await client.post(entry['url'],headers={'Authorization':'Bearer '+entries['catalog' if name!='catalog' else 'query']['token']},json={})
                require(wrong.status_code==401,'Another service credential was accepted')
        for name in ['catalog','query']:
            info = await call(name,'describe_service',{})
            require(info['data']['source_instance']==SOURCE, 'Source identity mismatch')
        discovered = await call('bus','discover_gateway',{})
        require({p['id'] for p in discovered['data']['providers']}=={'epri-service-bus'}, 'Wrong provider scope')
        ambiguous = await call('catalog','find_business_objects',{'object_type':'grid','name':'合成同名电网'})
        require(len(ambiguous['data']['objects'])==2,'Same-name candidates silently collapsed')
        objects=[]; offset=0
        while True:
            page = await call('catalog','find_business_objects',{'object_type':'grid','limit':1,'offset':offset})
            objects.extend(page['data']['objects'])
            offset=page['data']['next_offset']
            if offset is None: break
            require(offset<=3,'Directory paging did not progress')
        refs = [obj['object_ref'] for obj in objects]
        require({r['object_id'] for r in refs}=={'0001','0002','0003'},'Source IDs changed or directory pagination lost objects')
        await call('catalog','get_business_object',{'object_ref':{**refs[0],'source_instance':'other-environment'}},'error')
        metrics = await call('catalog','list_object_metrics',{'object_ref':refs[0]})
        metric = metrics['data']['metrics'][0]
        require(not metric['window_data_verified'] and not metric['bus_binding_verified'],'Catalog claimed live measurement coverage')
        require(metric['unit']=='MW', 'Fixture metric missing unit')
        methods = await call('bus','discover_measurement_services',{})
        require(methods['data']['callable_method_count']==1,'Synthetic method not discovered')
        args = {'service':SERVICE,'method':METHOD,'request':{'ids':[{'sgDevId':r['object_id']} for r in refs],
            'measType':metric['measurement_id'],'startTime':START,'endTime':END,'interval':1,'timeSpace':15},'max_chunks':2}
        packets=[]; observed=[]
        for _ in range(10):
            packet = await call('bus','query_measurement_batch',args,expected=None)
            packets.append(packet)
            for chunk in packet['data']['chunks']:
                for obj in (chunk['result'].get('data') or {}).get('objects',[]):
                    observed.extend({'ID':obj['object']['sgDevId'],**row} for row in obj['records'])
            offset=packet['data']['next_offset']
            if offset is None: break
            args={**args,'offset':offset,'plan_id':packet['data']['plan_id']}
        else: raise AssertionError('Batch paging did not terminate')
        require(len(observed)==2 and observed[0]['value']==0 and observed[1]['isNull']==0,'Zero or quality information lost')
        reasons={gap['reason'] for page in packets for gap in page['gaps']}
        require({'no_records','source_business_error','source_unit_not_provided'} <= reasons,'Missing, error and unknown-unit states conflated')
        require(sum(len(p['data']['failed_chunks']) for p in packets)==2,'Failed fragments lost')
        keys=[(tuple(obj['sgDevId'] for obj in c['ids']),c['startTime'],c['endTime']) for c in bus.calls]
        require(len(keys)==len(set(keys))==6,'Duplicate source attempts or missing chunks')
        # This fixture explicitly binds the source IDs and time axis. No real-world binding is inferred.
        tables=await call('query','search_data_catalog',{'query':'SYN_READINGS'})
        table=tables['data']['tables'][0]['table_ref']
        await call('query','describe_data_table',{'table':table})
        request={'table':table,'columns':['t.ID','t.TIME','t.VALUE','t.QUALITY'],
            'filters':[{'field':'t.TIME','op':'range','value':[EPOCH,EPOCH+1800000]}],'limit':10}
        prepared=await call('query','prepare_data_query',{'request':request})
        checked=await call('query','execute_data_query',{'request':request,'expected_query_ref':prepared['data']['query_ref']})
        rows=checked['data']['rows']
        require(checked['data']['whole_result_returned'] and not checked['data']['truncated'],'Query result truncated')
        by_key={(r['t.ID'],r['t.TIME']):r for r in rows}
        for item in observed:
            matching=by_key[item['ID'],item['time']]
            require((item['value'],item['isNull'])==(matching['t.VALUE'],matching['t.QUALITY']),'Cross-interface fixture mismatch')
        require(('0002',EPOCH) in by_key and not any(r['ID']=='0002' for r in observed),'Empty bus fixture did not differ from database')
        await call('query','execute_data_query',{'request':{**request,'limit':1},'expected_query_ref':prepared['data']['query_ref']},'error')
        await call('query','execute_data_query',{'request':{'table':'main.PRIVATE_DATA'}},'error')
        # Service independence: stopping the gateway must leave both independent MCPs callable.
        stop(entries['bus']['process'])
        await call('catalog','get_business_object',{'object_ref':refs[0]})
        await call('query','execute_data_query',{'request':request,'expected_query_ref':prepared['data']['query_ref']})
        stop(entries['catalog']['process'])
        await call('query','describe_service',{})
        return {'status':'passed','transport':'three separate loopback HTTP MCP processes + synthetic Dubbo TCP',
            'tool_counts':{k:len(v) for k,v in catalogs.items()},'directory_objects':len(refs),
            'batch_pages':len(packets),'source_attempts':len(bus.calls),'returned_source_records':len(observed),
            'failed_chunks':2,'same_name_candidates':2,'cross_checked_records':len(observed),
            'explicit_discrepancy':{'object_id':'0002','bus_records':0,'database_records':1,'automatically_filled':False},
            'calls_verified':len(evidence),'schema_validation':'all discovered schemas and every recorded call input/output',
            'checks':['separate credentials','provider scope','directory pagination and source identity',
                'batch continuation without retries','zero and missing-quality preservation','unit uncertainty retained',
                'query fingerprint and table authorization','gateway stopped: independent services still work',
                'catalog stopped: query service still works'],
            'limitations':['synthetic mapping only; no real bus ID or metric binding validation',
                'shared synthetic source is not independent evidence','no Capstone model or full agent task run',
                'no intranet access or deployment']}, evidence


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='three-mcp-') as directory, ExitStack() as stack:
        root=Path(directory); db=root/'synthetic.sqlite'; fixture(db)
        bus=stack.enter_context(BusFixture())
        thread=threading.Thread(target=bus.serve_forever,daemon=True);thread.start()
        stack.callback(bus.shutdown)
        entries={}
        for name,module in [('catalog','epri_catalog.server'),('query','epri_query.server')]:
            token=secrets.token_hex(24); token_path=root/(name+'.token');token_path.write_text(token);token_path.chmod(0o600)
            allowed=['main.SG_CON_PWRGRID_B','main.SG_SYS_MEAS_B','main.SG_DIC_MEASTYPE'] if name=='catalog' else ['main.SYN_READINGS']
            config={'driver':'sqlite','data_path':str(db),'source_id':SOURCE,'instance_id':'synthetic-'+name,
                'schemas':['main'],'catalog_schema':'main','allowed_tables':allowed,'token_file':str(token_path)}
            entries[name]=launch(stack,root,name,module,config,token)
        bus_token=secrets.token_hex(24);access=root/'access.json'
        write_json(access,{bus_token:{'providers':['epri-service-bus']}});access.chmod(0o600)
        config={'data_environment':'synthetic','toolset_sources':[str(ROOT/'src/data_gateway/assets/toolsets/defaults'/f'{name}.json') for name in ('epri_service_discovery','epri_measurement_data','epri_measurement_statistics','epri_measurement_events','epri_measurement_similarity','epri_measurement_quality')],
            'measurement':{'mode':'dubbo_diagnostic','host':'127.0.0.1','port':bus.server_address[1]},
            'tool_selection':{'toolsets':{name:True for name in ('epri_service_discovery','epri_measurement_data','epri_measurement_statistics','epri_measurement_events','epri_measurement_similarity','epri_measurement_quality')}},
            'limits':{'cache_path':None,'max_output_points':1,'max_query_seconds':5}}
        entries['bus']=launch(stack,root,'bus','data_gateway',config,bus_token,
            {'DATA_GATEWAY_TOKEN':secrets.token_hex(24),'DATA_GATEWAY_ACCESS_FILE':str(access),'DATA_GATEWAY_STATE_DIR':str(root/'state')})
        try:
            summary,evidence=asyncio.run(scenario(entries,bus))
            write_json(args.output/'summary.json',summary)
            write_json(args.output/'calls.json',evidence)
        except Exception:
            for name,entry in entries.items():
                (args.output/(name+'.log')).write_text(entry['log'].read_text())
            raise
    require(all(entry["process"].poll() is not None for entry in entries.values()), "Temporary service process was not cleaned up")
    summary["process_cleanup"] = "all three MCP child processes exited"
    write_json(args.output/"summary.json",summary)
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
