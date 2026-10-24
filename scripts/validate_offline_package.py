#!/usr/bin/env python3
"""Extract, import and run the actual offline bundle using its Compose deployment."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import tarfile
import tempfile
from uuid import uuid4

import httpx

ROOT=Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));return sock.getsockname()[1]


async def run(archive,output):
    output.mkdir(parents=True,exist_ok=True);facts={'status':'failed','archive':archive.name}
    with tempfile.TemporaryDirectory(prefix='gateway-package-') as directory:
        root=Path(directory)
        with tarfile.open(archive) as tar:
            names=tar.getnames();assert not any(Path(n).name=='.env' for n in names)
            tar.extractall(root,filter='data')
        package=next(p for p in root.iterdir() if p.is_dir())
        project='gateway-offline-'+uuid4().hex[:10]
        env={**os.environ,'DATA_GATEWAY_PORT':str(free_port()),'DATA_GATEWAY_WORKBENCH_PORT':str(free_port())}
        def command(argv):
            return subprocess.run(argv,cwd=package,env=env,check=True,text=True,capture_output=True).stdout
        def compose(*args):return command(['docker','compose','-p',project,*args])
        try:
            imported=await asyncio.to_thread(command,['sh','./install.sh'])
            (output/'image-import.txt').write_text(imported)
            assert (package/'.env').stat().st_mode & 0o077 == 0
            await asyncio.to_thread(compose,'up','-d','gateway')
            scanned=await asyncio.to_thread(compose,'run','--rm','scan')
            scan=json.loads(scanned.splitlines()[-1]);assert scan['alignment']['aligned']
            assert scan['synchronization']['method_count']==52
            (output/'scan.json').write_text(json.dumps(scan,ensure_ascii=False,indent=2)+'\n')
            await asyncio.to_thread(compose,'--profile','workbench','up','-d','workbench')
            async with httpx.AsyncClient(trust_env=False,timeout=2) as http:
                assert (await http.get('http://127.0.0.1:'+env['DATA_GATEWAY_PORT']+'/health')).status_code==200
                for _ in range(100):
                    try:
                        response=await http.get('http://127.0.0.1:'+env['DATA_GATEWAY_WORKBENCH_PORT']+'/api/config')
                        if response.status_code==200:break
                    except httpx.TransportError:pass
                    await asyncio.sleep(.2)
                else:raise RuntimeError('Packaged workbench did not become ready')
                assert response.json()['manual_testing_available']
            checked=await asyncio.to_thread(compose,'run','--rm','scan','check')
            check=json.loads(checked.splitlines()[-1]);assert check['synchronization']['status']=='check_only'
            facts.update(status='passed',image_imported=True,env_private=True,compose_gateway=True,
                         compose_scan=True,compose_workbench=True,compose_check_only=True,method_count=52)
        except Exception as error:
            facts['error']=f'{type(error).__name__}: {error}'
            raise
        finally:
            (output/'facts.json').write_text(json.dumps(facts,ensure_ascii=False,indent=2)+'\n')
            subprocess.run(['docker','compose','-p',project,'--profile','workbench','down','--volumes','--remove-orphans'],
                           cwd=package,env=env,capture_output=True)
    print(json.dumps(facts,ensure_ascii=False))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive',type=Path,default=ROOT/'dist/container-deployment/data-gateway-0.1.0-linux-amd64-arm64.tar.gz')
    parser.add_argument('--output-dir',type=Path,default=ROOT/'docs/validation/container-deployment-2026-10-23/offline-install')
    args=parser.parse_args();asyncio.run(run(args.archive,args.output_dir))


if __name__=='__main__':main()
