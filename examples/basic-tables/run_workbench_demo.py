import os,json,socket,subprocess,time,argparse
from uuid import uuid4
from pathlib import Path
import httpx
root=Path(__file__).resolve().parents[2]
parser=argparse.ArgumentParser(description='Run independent data-provider MCP, gateway and registration workbench')
parser.add_argument('--state',type=Path,default=root/'runtime/examples/workbench-registration')
args=parser.parse_args()
state=args.state.resolve();state.mkdir(parents=True,exist_ok=True)
provider_config=state/'provider/native.json'
if not provider_config.exists():
 subprocess.run([str(root/'.venv/bin/python'),str(root/'examples/basic-tables/prepare.py'),'--output',str(state/'provider')],check=True,cwd=root)
for port in (18007,18793,18009):
 with socket.socket() as s:s.bind(('127.0.0.1',port))
config=state/'gateway.json';config.write_text(json.dumps({'limits':{'cache_path':None},'data_environment':'synthetic','toolset_sources':[]}))
gateway_token=uuid4().hex;provider_token=uuid4().hex
env=dict(os.environ,DATA_GATEWAY_STATE_DIR=str(state),DATA_GATEWAY_TOKEN=gateway_token,DATA_GATEWAY_MANAGEMENT_TOKEN=uuid4().hex,BASIC_TABLE_PROVIDER_TOKEN=provider_token,BASIC_TABLE_AUTH='Bearer '+provider_token)
py=str(root/'.venv/bin/python');commands=[('provider',[py,'-m','data_gateway.basic_table_toolset','--config',str(provider_config),'--port','18009']),('gateway',[py,'-m','data_gateway','--config',str(config),'--host','127.0.0.1','--port','18007']),('workbench',[py,'-m','data_gateway.client','--gateway-config',str(config),'--mcp-url','http://127.0.0.1:18007/mcp','serve','--host','127.0.0.1','--port','18793','--runs-dir',str(state/'runs'),'--presets-dir',str(state/'presets')])]
processes=[];logs=[]
try:
 for name,command in commands:
  f=(state/(name+'.log')).open('w');logs.append(f);processes.append(subprocess.Popen(command,env=env,stdout=f,stderr=subprocess.STDOUT))
 with httpx.Client(trust_env=False,timeout=2) as client:
  for url in ['http://127.0.0.1:18009/health','http://127.0.0.1:18007/health','http://127.0.0.1:18793/api/config']:
   for _ in range(100):
    if any(p.poll() is not None for p in processes):raise RuntimeError('Isolated process exited')
    try:
     r=client.get(url)
     if r.status_code in (200,404):break
    except httpx.HTTPError:pass
    time.sleep(.1)
   else:raise RuntimeError('Isolated service readiness timeout')
 connection=state/'gateway-connection.json';connection.write_text(json.dumps({'transport':'streamable-http','url':'http://127.0.0.1:18007/mcp','headers':{'Authorization':'Bearer '+gateway_token}}));connection.chmod(0o600)
 print('Data-provider MCP: http://127.0.0.1:18009/mcp',flush=True)
 print('Workbench registration: http://127.0.0.1:18793/toolsets',flush=True)
 print('Provider auth environment reference: BASIC_TABLE_AUTH',flush=True)
 while all(p.poll() is None for p in processes):time.sleep(.5)
finally:
 for p in reversed(processes):
  p.terminate()
  try:p.wait(timeout=5)
  except subprocess.TimeoutExpired:p.kill();p.wait()
 for f in logs:f.close()

