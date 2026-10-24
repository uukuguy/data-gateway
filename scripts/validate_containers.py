#!/usr/bin/env python3
"""Exercise both Linux images with real MCP, source scanning, persistence and workbench."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import subprocess
from uuid import uuid4

import httpx

from data_gateway.client import connect, LocalMCPClient

ROOT=Path(__file__).resolve().parents[1]


def docker(*args):
    result=subprocess.run(['docker',*map(str,args)],check=True,text=True,capture_output=True)
    return result.stdout.strip()


async def ready(url):
    async with httpx.AsyncClient(trust_env=False,timeout=2) as client:
        for _ in range(100):
            try:
                response=await client.get(url)
                if response.status_code==200:return response
            except httpx.TransportError:pass
            await asyncio.sleep(.2)
    raise RuntimeError('Container readiness timed out: '+url)


def endpoint(name,port):
    mapping=docker('port',name,f'{port}/tcp').splitlines()[0]
    return 'http://'+mapping


async def validate(arch,image,output):
    output.mkdir(parents=True,exist_ok=True)
    suffix=uuid4().hex[:10];network='gateway-validation-'+suffix;volume=network+'-state'
    gateway=network+'-mcp';workbench=network+'-ui';token=secrets.token_hex(32)
    environment=output/'runtime.env';environment.write_text('DATA_GATEWAY_TOKEN='+token+'\nDATA_GATEWAY_ALLOWED_HOSTS=gateway:8000\n')
    environment.chmod(0o600)
    original_token=os.environ.get('DATA_GATEWAY_TOKEN');os.environ['DATA_GATEWAY_TOKEN']=token
    facts={'platform':'linux/'+arch,'image':image,'status':'failed','checks':{}}
    names=[]
    try:
        inspect=json.loads(docker('image','inspect',image))[0]
        assert inspect['Architecture']==arch
        facts['image_id']=inspect['Id'];facts['configured_user']=inspect['Config']['User']
        assert facts['configured_user']=='10001:10001'
        docker('network','create',network);docker('volume','create',volume)
        shared=['--platform','linux/'+arch,'--network',network,'--env-file',environment,
                '--volume',volume+':/var/lib/data-gateway']
        docker('run','-d','--name',gateway,'--network-alias','gateway',*shared,
               '-p','127.0.0.1::8000',image,'gateway');names.append(gateway)
        base=endpoint(gateway,8000);health=(await ready(base+'/health')).json()
        assert health=={'status':'ok','service':'data-gateway','source_checked':False}
        facts['checks']['health_does_not_claim_source']=True
        async with httpx.AsyncClient(trust_env=False) as client:
            assert (await client.post(base+'/mcp',json={})).status_code==401
        facts['checks']['mcp_requires_token']=True
        pid_before=docker('inspect','--format','{{.State.Pid}}',gateway)
        async with connect(ROOT/'deploy/config/gateway.json',base+'/mcp') as session:
            client=LocalMCPClient(session,output/'mcp-trace.jsonl')
            tools=await client.request('tools/list');assert len(tools['tools'])==12
            before=await client.request('tools/call',{'name':'discover_measurement_services','arguments':{}})
            assert before['structuredContent']['data']['method_count']==0
            facts['before_methods']=0
            # Run the same image as a one-shot scanner sharing the gateway's state volume.
            scanned=await asyncio.to_thread(docker,'run','--rm',*shared,image,'scan')
            scan=json.loads(scanned.splitlines()[-1]);(output/'scan.json').write_text(json.dumps(scan,ensure_ascii=False,indent=2)+'\n')
            assert scan['alignment']['aligned'] and scan['synchronization']['status']=='synchronized'
            after=await client.request('tools/call',{'name':'discover_measurement_services','arguments':{}})
            data=after['structuredContent']['data'];assert data['method_count']==52 and len(data['services'])==4
            facts.update(after_methods=data['method_count'],after_services=len(data['services']))
            assert pid_before==docker('inspect','--format','{{.State.Pid}}',gateway)
            facts['checks']['scan_updates_running_gateway_without_restart']=True
            sample=await client.request('tools/call',{'name':'query_measurement_history','arguments':{
                'service':'dcloud.bigdata.measure.ConMeasureHis','method':'PwrgridConMeasure','request':{
                'ids':[{'sgDevId':'0101110000'}],'measType':'11012001','startTime':'2021-01-05T00:00:00+08:00',
                'endTime':'2021-01-05T00:01:00+08:00','dataType':0,'interval':1,'timeSpace':1}}})
            assert sample['structuredContent']['provenance']['source_access']['status']=='succeeded'
            assert sample['structuredContent']['data']['record_count']>0
            facts['checks']['real_source_sample']=True
        docker('exec',gateway,'python','-c',"from pathlib import Path; Path('/var/lib/data-gateway/persist-marker').write_text('persistent')")
        original_endpoint=base
        docker('restart',gateway);base=endpoint(gateway,8000);await ready(base+'/health')
        facts['restart_endpoints']={'before':original_endpoint,'after':base}
        assert docker('exec',gateway,'python','-c',"from pathlib import Path; print(Path('/var/lib/data-gateway/persist-marker').read_text())")=='persistent'
        async with connect(ROOT/'deploy/config/gateway.json',base+'/mcp') as session:
            result=await session.call_tool('discover_measurement_services',{})
            assert result.structuredContent['data']['method_count']==52
        facts['checks']['restart_preserves_discovery_and_volume']=True
        docker('run','-d','--name',workbench,*shared,'-p','127.0.0.1::8787',image,'workbench');names.append(workbench)
        ui=endpoint(workbench,8787);configuration=(await ready(ui+'/api/config')).json()
        assert configuration['manual_testing_available'] and not configuration['configured']
        async with httpx.AsyncClient(trust_env=False,timeout=30) as http:
            assert '<html' in (await http.get(ui+'/')).text.lower()
            discovered=(await http.post(ui+'/api/mcp/discover',json={'query':''}));assert discovered.status_code==200
        facts['checks']['workbench_without_model_key']=True
        facts['status']='passed'
    except Exception as error:
        facts['error']=f'{type(error).__name__}: {error}'
        for name in names:
            try:(output/(name+'-logs.txt')).write_text(docker('logs',name))
            except subprocess.CalledProcessError:pass
        raise
    finally:
        if original_token is None:os.environ.pop('DATA_GATEWAY_TOKEN',None)
        else:os.environ['DATA_GATEWAY_TOKEN']=original_token
        environment.unlink(missing_ok=True)
        (output/'facts.json').write_text(json.dumps(facts,ensure_ascii=False,indent=2)+'\n')
        for name in reversed(names):subprocess.run(['docker','rm','-f',name],capture_output=True)
        subprocess.run(['docker','volume','rm',volume],capture_output=True)
        subprocess.run(['docker','network','rm',network],capture_output=True)
    return facts


async def run(args):
    results=[]
    for arch in args.architectures:
        facts=await validate(arch,args.image+'-'+arch,args.output_dir/arch);results.append(facts)
        print(json.dumps(facts,ensure_ascii=False),flush=True)
    lines=['# 双架构容器运行验证','','amd64在arm64 Docker主机上通过平台仿真运行；arm64原生运行。','',
           '| 平台 | 结果 | 扫描前方法 | 扫描后服务/方法 |','|---|---|---|---|']
    for result in results:lines.append(f"| {result['platform']} | {result['status']} | 0 | {result['after_services']}/{result['after_methods']} |")
    lines+=['','覆盖：非root、HTTP健康、Bearer鉴权、12工具发现、同镜像扫描自动同步、真实源短窗口、重启后发现目录与数据卷保留、工作台页面及无模型密钥人工发现。',
            '配置中未附业务CSV；源样本使用已有证据确认的北京电网历史编码，不代表所有对象或窗口有数据。','']
    (args.output_dir/'report.md').write_text('\n'.join(lines))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image',default='data-gateway:0.1.0')
    parser.add_argument('--architectures',nargs='+',choices=['amd64','arm64'],default=['amd64','arm64'])
    parser.add_argument('--output-dir',type=Path,default=ROOT/'docs/validation/container-deployment-2026-10-23')
    args=parser.parse_args();asyncio.run(run(args))


if __name__=='__main__':main()
