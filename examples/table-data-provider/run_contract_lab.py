"""Run a synthetic contract lifecycle lab: default tools plus one provider in three modes."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import time
from uuid import uuid4
import httpx

root=Path(__file__).resolve().parents[2]
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--state',type=Path,default=root/'runtime/contract-lab')
args=parser.parse_args();state=args.state.resolve();state.mkdir(parents=True,exist_ok=True)
for port in (18007,18793,18009,18019):
    with socket.socket() as sock:sock.bind(('127.0.0.1',port))
python=str(root/'.venv/bin/python');provider=state/'provider/native.json'
if not provider.exists():subprocess.run([python,str(root/'examples/basic-tables/prepare.py'),'--output',str(state/'provider')],check=True,cwd=root)
source=json.loads(provider.read_text());database=source['database'];database['data_path']=str((provider.parent/database['data_path']).resolve())
config=state/'gateway.json'
configuration={'limits':{'cache_path':None},'data_environment':'synthetic','data_backend':'database','database':database}
config.write_text(json.dumps(configuration,ensure_ascii=False,indent=2)+'\n')
gateway_token,mcp_token,api_token=uuid4().hex,uuid4().hex,uuid4().hex
base=dict(os.environ,DATA_GATEWAY_ENVIRONMENT='synthetic_validation',DATA_GATEWAY_STATE_DIR=str(state),DATA_GATEWAY_TOKEN=gateway_token,DATA_GATEWAY_MANAGEMENT_TOKEN=uuid4().hex,TABLE_MCP_AUTH='Bearer '+mcp_token,TABLE_API_AUTH='Bearer '+api_token)
provider_env={k:v for k,v in os.environ.items() if k not in {'DATA_GATEWAY_TOKEN','DATA_GATEWAY_MANAGEMENT_TOKEN','TABLE_MCP_AUTH','TABLE_API_AUTH'}}
processes=[];logs=[]
commands=[('provider-mcp',[python,'-m','table_data_provider.server','--config',str(provider),'--port','18009'],dict(provider_env,TABLE_PROVIDER_TOKEN=mcp_token)),
 ('provider-api',[python,'-m','table_data_provider.api','--config',str(provider),'--port','18019'],dict(provider_env,TABLE_PROVIDER_TOKEN=api_token)),
 ('gateway',[python,'-m','data_gateway','--config',str(config),'--host','127.0.0.1','--port','18007'],base),
 ('workbench',[python,'-m','data_gateway.client','--gateway-config',str(config),'--mcp-url','http://127.0.0.1:18007/mcp','serve','--host','127.0.0.1','--port','18793','--runs-dir',str(state/'runs'),'--presets-dir',str(state/'presets')],base)]
try:
    for name,command,environment in commands:
        log=(state/(name+'.log')).open('a');logs.append(log)
        processes.append(subprocess.Popen(command,env=environment,stdout=log,stderr=subprocess.STDOUT,cwd=root))
    with httpx.Client(trust_env=False,timeout=2) as client:
        for url in ['http://127.0.0.1:18009/health','http://127.0.0.1:18019/health','http://127.0.0.1:18007/health','http://127.0.0.1:18793/api/config']:
            for _ in range(200):
                if any(p.poll() is not None for p in processes):raise RuntimeError('A lab process exited; inspect isolated logs')
                try:
                    if client.get(url).status_code==200:break
                except httpx.HTTPError:pass
                time.sleep(.1)
            else:raise RuntimeError('Lab startup timeout')
    connection=state/'connection.json';connection.write_text(json.dumps({'transport':'streamable-http','url':'http://127.0.0.1:18007/mcp','headers':{'Authorization':'Bearer '+gateway_token}}));connection.chmod(0o600)
    print('Contract workbench: http://127.0.0.1:18793/toolsets',flush=True)
    print('MCP provider 18009; API provider 18019; instance source is generated synthetic data.',flush=True)
    while all(p.poll() is None for p in processes):time.sleep(.5)
except KeyboardInterrupt:pass
finally:
    for process in reversed(processes):
        process.terminate()
        try:process.wait(timeout=5)
        except subprocess.TimeoutExpired:process.kill();process.wait()
    for log in logs:log.close()
