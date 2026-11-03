#!/usr/bin/env python3
"""Run the network gateway and its HTTP-connected workbench as one supervised service."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import subprocess
import sys
import time

import httpx
if __package__:
    from .service_credentials import management_credential
else:
    from service_credentials import management_credential


def advertised_url(host, port):
    if not isinstance(host,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.\-]*',host) or host == '0.0.0.0':
        raise ValueError('Supply a reachable IP address or DNS hostname as --public-host')
    if type(port) is not int or not 1<=port<=65535:
        raise ValueError('Port must be 1..65535')
    return f'http://{host}:{port}/mcp'


def connection_config(path,url,token=None):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    if not token and path.exists():
        existing=json.loads(path.read_text())
        authorization=existing.get('headers',{}).get('Authorization','')
        if not authorization.startswith('Bearer ') or not authorization[7:]:
            raise ValueError('Existing connection file has no valid Bearer token')
        token=authorization[7:]
    token=token or secrets.token_hex(32)
    value={'transport':'streamable-http','url':url,'headers':{'Authorization':'Bearer '+token}}
    temporary=path.with_name(path.name+'.'+secrets.token_hex(6)+'.tmp')
    fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    try:
        with os.fdopen(fd,'w') as file:json.dump(value,file,ensure_ascii=False,indent=2)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return value


def check_port(host,port):
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        try:probe.bind((host,port))
        except OSError as error:raise ValueError(f'Port {port} is occupied; stop its service or choose another port') from error


def wait_ready(process,url):
    deadline=time.monotonic()+30
    with httpx.Client(trust_env=False,timeout=1) as client:
        while time.monotonic()<deadline:
            if process.poll() is not None:raise RuntimeError('Service exited during startup; inspect its log')
            try:
                if client.get(url).status_code==200:return
            except httpx.HTTPError:pass
            time.sleep(.2)
    raise RuntimeError('Service startup timed out; inspect its log')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,default=Path('config/gateway.database.dameng.json'))
    parser.add_argument('--host',default='0.0.0.0')
    parser.add_argument('--port',type=int,default=18003)
    parser.add_argument('--workbench-port',type=int,default=18789)
    parser.add_argument('--public-host',default='127.0.0.1')
    parser.add_argument('--state',type=Path,default=Path('runtime/development-gateway'))
    parser.add_argument('--environment', choices=['local_development','local_integration','remote_integration','offline_install'])
    parser.add_argument('--allow-real-source', action='store_true', help='Internal confidential environment only')
    args=parser.parse_args()
    if not args.allow_real_source:parser.error('Legacy source launcher requires --allow-real-source; use scripts/serve_offline.py for synthetic development')
    if not args.config.is_file():parser.error('Gateway config does not exist')
    host=args.public_host or '127.0.0.1'
    public=advertised_url(host,args.port)
    if args.port==args.workbench_port:parser.error('Gateway and workbench need different ports')
    for port in [args.port,args.workbench_port]:check_port(args.host,port)
    state=args.state.resolve();state.mkdir(parents=True,exist_ok=True)
    connection=connection_config(state/'connection.json',public,os.getenv('DATA_GATEWAY_TOKEN'))
    env=dict(os.environ,DATA_GATEWAY_STATE_DIR=str(state),DATA_GATEWAY_TOKEN=connection['headers']['Authorization'][7:],
             DATA_GATEWAY_PUBLIC_URL=public,
             DATA_GATEWAY_ENVIRONMENT=args.environment or os.getenv('DATA_GATEWAY_ENVIRONMENT',''),
             DATA_GATEWAY_MANAGEMENT_TOKEN=os.getenv('DATA_GATEWAY_MANAGEMENT_TOKEN') or management_credential(state,connection['headers']['Authorization'][7:]),
             DATA_GATEWAY_ALLOWED_HOSTS=','.join(filter(None,[os.getenv('DATA_GATEWAY_ALLOWED_HOSTS'),f'{host}:{args.port}',f'host.docker.internal:{args.port}'])))
    loopback='127.0.0.1' if args.host=='0.0.0.0' else args.host
    internal=f'http://{loopback}:{args.port}/mcp'
    commands=[('gateway',[sys.executable,'-m','data_gateway','--config',str(args.config.resolve()),
        '--transport','streamable-http','--host',args.host,'--port',str(args.port)],f'http://{loopback}:{args.port}/health'),
        ('workbench',[sys.executable,'-m','data_gateway.client','--gateway-config',str(args.config.resolve()),
        '--mcp-url',internal,'serve','--host',args.host,'--port',str(args.workbench_port),
        '--runs-dir',str(state/'runs'),'--presets-dir',str(state/'presets')],
        f'http://{loopback}:{args.workbench_port}/api/config')]
    processes=[];logs=[];stopping=False
    def stop(signum,frame):
        nonlocal stopping
        stopping=True
    for signum in [signal.SIGINT,signal.SIGTERM]:signal.signal(signum,stop)
    try:
        for role,command,health in commands:
            if stopping:break
            log=(state/(role+'.log')).open('a');logs.append(log)
            process=subprocess.Popen(command,env=env,stdout=log,stderr=subprocess.STDOUT)
            processes.append((role,process));wait_ready(process,health)
        if not stopping:
            status={'status':'running','mcp_url':public,'workbench_url':f'http://{host}:{args.workbench_port}',
                    'supervisor_pid':os.getpid(),'processes':{role:p.pid for role,p in processes},
                    'connection_file':str(state/'connection.json')}
            (state/'status.json').write_text(json.dumps(status,indent=2)+'\n')
            print('MCP: '+public,flush=True)
            print('Workbench: '+status['workbench_url'],flush=True)
            print('Bearer connection file: '+str(state/'connection.json'),flush=True)
        while not stopping:
            if any(p.poll() is not None for _,p in processes):
                raise RuntimeError('A service exited; stopping the paired service. Inspect runtime logs')
            time.sleep(.5)
    finally:
        for _,process in reversed(processes):
            if process.poll() is None:process.terminate()
        for _,process in reversed(processes):
            try:process.wait(timeout=10)
            except subprocess.TimeoutExpired:process.kill();process.wait()
        for log in logs:log.close()
        (state/'status.json').write_text(json.dumps({'status':'stopped','mcp_url':public})+'\n')


if __name__=='__main__':main()
