"""One container image with gateway, scan, client, and optional workbench roles."""
import argparse
import os
from pathlib import Path
import shutil
import sys


def command(role, extra, env):
    config=env.get('DATA_GATEWAY_CONFIG','/etc/data-gateway/gateway.json')
    scan_config=env.get('DATA_GATEWAY_SCAN_CONFIG','/etc/data-gateway/scan.json')
    state=Path(env.get('DATA_GATEWAY_STATE_DIR','/var/lib/data-gateway'))
    url=env.get('DATA_GATEWAY_MCP_URL','http://gateway:8000/mcp')
    python=[sys.executable,'-m']
    if role=='gateway':
        return python+['data_gateway','--config',config,'--transport','streamable-http','--host','0.0.0.0','--port','8000']+extra
    if role in {'scan','check'}:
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
    parser.add_argument('role',nargs='?',choices=['gateway','scan','check','client','workbench'],default='gateway')
    args,extra=parser.parse_known_args()
    state=Path(os.environ.get('DATA_GATEWAY_STATE_DIR','/var/lib/data-gateway'))
    state.mkdir(parents=True,exist_ok=True)
    if args.role=='workbench':
        seed_presets('/opt/data-gateway/config/task-presets',state/'presets')
    argv=command(args.role,extra,os.environ)
    os.execv(argv[0],argv)


if __name__=='__main__':main()
