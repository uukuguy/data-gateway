"""One container image with gateway, scan, client, and optional workbench roles."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys


def command(role, extra, env):
    backend=env.get('DATA_GATEWAY_BACKEND')
    if backend is not None and backend not in {'sqlite','dameng'}:raise ValueError('Unknown database backend')
    config=env.get('DATA_GATEWAY_CONFIG','/etc/data-gateway/gateway.json')
    if backend and config=='/etc/data-gateway/gateway.json':config='/etc/data-gateway/gateway.'+backend+'.json'
    scan_config=env.get('DATA_GATEWAY_SCAN_CONFIG','/etc/data-gateway/scan.json')
    state=Path(env.get('DATA_GATEWAY_STATE_DIR','/var/lib/data-gateway'))
    url=env.get('DATA_GATEWAY_MCP_URL','http://gateway:8000/mcp')
    python=[sys.executable,'-m']
    if role=='gateway':
        return python+['data_gateway','--config',config,'--transport','streamable-http','--host','0.0.0.0','--port','8000']+extra
    if role in {'scan','check'}:
        if backend:raise ValueError('Database deployments do not use service-bus scanning')
        return python+['data_gateway.service_scan','--config',scan_config]+(['--check-only'] if role=='check' else [])+extra
    client=python+['data_gateway.client','--gateway-config',config,'--mcp-url',url]
    if role=='client':return client+extra
    if role=='workbench':
        return client+['serve','--host','0.0.0.0','--port','8787','--runs-dir',str(state/'runs'),
                      '--presets-dir',str(state/'presets')]+extra
    raise ValueError('Unknown container role')


def seed_presets(source,destination):
    destination=Path(destination);destination.mkdir(parents=True,exist_ok=True)
    for source_file in Path(source).glob('*.json'):
        target=destination/source_file.name
        if not target.exists():shutil.copyfile(source_file,target)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('role',nargs='?',choices=['gateway','scan','check','client','workbench','doctor'],default='gateway')
    parser.add_argument('--backend',choices=['sqlite','dameng'])
    parser.add_argument('--config')
    parser.add_argument('--connect',action='store_true',help='Doctor only: probe the configured source with SELECT 1')
    args,extra=parser.parse_known_args()
    env=dict(os.environ)
    if args.backend:env['DATA_GATEWAY_BACKEND']=args.backend
    if args.config:env['DATA_GATEWAY_CONFIG']=args.config
    if args.role=='doctor' or env.get('DATA_GATEWAY_BACKEND') and args.role in {'gateway','workbench','client'}:
        from .deployment_health import check_configuration
        backend=env.get('DATA_GATEWAY_BACKEND')
        selected=command('gateway',[],env)
        config=selected[selected.index('--config')+1]
        try:report=check_configuration(config,backend,connect=args.connect)
        except Exception as exc:
            print(json.dumps({'status':'failed','backend':backend,'error':str(exc)[:500]}),file=sys.stderr)
            raise SystemExit(1) from None
        if args.role=='doctor':
            print(json.dumps(report,ensure_ascii=False));return
    state=Path(os.environ.get('DATA_GATEWAY_STATE_DIR','/var/lib/data-gateway'))
    state.mkdir(parents=True,exist_ok=True)
    os.environ.setdefault('DATA_GATEWAY_STATE_DIR', str(state))
    if args.role=='workbench':
        seed_presets('/opt/data-gateway/config/task-presets',state/'presets')
    argv=command(args.role,extra,env)
    os.execv(argv[0],argv)


if __name__=='__main__':main()
