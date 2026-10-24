#!/usr/bin/env python3
"""Prove zero-service -> scan -> automatic discovery in one isolated MCP process."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

import httpx

from data_gateway.client import connect, LocalMCPClient
from data_gateway.service_scan import scan

ROOT=Path(__file__).resolve().parents[1]


def save(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')


async def run(gateway_config,output):
    gateway_config=Path(gateway_config).resolve();output=Path(output).resolve();output.mkdir(parents=True,exist_ok=True)
    original=gateway_config.read_bytes();config=json.loads(original)
    if config.get('source_metadata'):
        config['source_metadata']['directory']=str((gateway_config.parent/config['source_metadata']['directory']).resolve())
    config['datasets']=[];config.setdefault('limits',{})['cache_path']=None
    proof={'status':'failed','purpose':'isolated_gateway_real_provider_zero_to_discovered',
           'source_config_sha256':hashlib.sha256(original).hexdigest()}
    with tempfile.TemporaryDirectory(prefix='gateway-discovery-') as directory:
        root=Path(directory);config['measurement']['discovery_manifest']=str(root/'discovery.json')
        path=root/'gateway.json';save(path,config)
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1',0));port=reservation.getsockname()[1]
        url=f'http://127.0.0.1:{port}/mcp'
        with (output/'gateway.log').open('w') as log:
            process=subprocess.Popen([sys.executable,'-m','data_gateway','--config',str(path),
                '--transport','streamable-http','--port',str(port)],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
            proof['gateway_pid']=process.pid
            try:
                async with httpx.AsyncClient(trust_env=False,timeout=1) as http:
                    for _ in range(100):
                        if process.poll() is not None:raise RuntimeError('Temporary gateway stopped before readiness')
                        try:
                            if (await http.get(f'http://127.0.0.1:{port}/health')).status_code==200:break
                        except httpx.TransportError:pass
                        await asyncio.sleep(.1)
                    else:raise RuntimeError('Temporary gateway readiness timed out')
                async with connect(path,url) as session:
                    client=LocalMCPClient(session,output/'before-after-mcp.jsonl')
                    before=await client.request('tools/call',{'name':'discover_measurement_services','arguments':{}})
                    save(output/'before.json',before)
                    assert before['structuredContent']['data']['method_count']==0
                    assert before['structuredContent']['status']=='unavailable'
                    scan_config=root/'scan.json'
                    settings={'gateway_config':str(path),'mcp_url':url,'output_dir':str(output/'check-before'),'probes':[]}
                    save(scan_config,settings)
                    check_before=await scan(scan_config,synchronize=False)
                    assert check_before['status']=='failed' and not (root/'discovery.json').exists()
                    settings['output_dir']=str(output/'synchronized-scan');save(scan_config,settings)
                    synchronized=await scan(scan_config)
                    assert synchronized['status'] in {'passed','passed_with_gaps'}
                    assert synchronized['alignment']['aligned']
                    assert synchronized['synchronization']['status']=='synchronized'
                    after=await client.request('tools/call',{'name':'discover_measurement_services','arguments':{}})
                    save(output/'after.json',after)
                    discovered=after['structuredContent']['data']
                    assert discovered['method_count']==synchronized['alignment']['provider_methods']>0
                    assert discovered['callable_method_count']==discovered['method_count']
                    assert process.poll() is None
                    (output/'published-manifest.json').write_bytes((root/'discovery.json').read_bytes())
                    # Use a key confirmed in the existing source metadata and prior real-source evidence.
                    returned=await client.request('tools/call',{'name':'query_measurement_history','arguments':{
                        'service':'dcloud.bigdata.measure.ConMeasureHis','method':'PwrgridConMeasure','request':{
                        'ids':[{'sgDevId':'0101110000'}],'measType':'11012001','startTime':'2021-01-05T00:00:00+08:00',
                        'endTime':'2021-01-05T00:01:00+08:00','dataType':0,'interval':1,'timeSpace':1}}})
                    save(output/'call-after.json',returned)
                    result=returned['structuredContent']
                    assert result['provenance']['source_access']['status']=='succeeded'
                    assert result['data']['record_count']>0
                    proof.update(status='passed',before_service_count=0,before_method_count=0,
                        after_service_count=len(discovered['services']),after_method_count=discovered['method_count'],
                        source_config_unchanged=gateway_config.read_bytes()==original,
                        same_gateway_process=True,sample_records=result['data']['record_count'],
                        metadata_alignment=synchronized['metadata_alignment'])
                    assert proof['source_config_unchanged']
            except Exception as error:
                proof['error']=f'{type(error).__name__}: {error}'
                raise
            finally:
                save(output/'proof.json',proof)
                process.terminate()
                try:await asyncio.to_thread(process.wait,timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill();await asyncio.to_thread(process.wait)
    lines=['# 从0服务到自动发现的真实验证','',f"状态：{proof['status']}。",'',
        '| 阶段 | 服务数 | 方法数 | 发现状态 |','|---|---|---|---|',
        '| 扫描前 | 0 | 0 | unavailable，尚未登记 |',
        f"| 扫描同步后 | {proof['after_service_count']} | {proof['after_method_count']} | 已读取扫描发布目录 |",'',
        '同一个临时HTTP MCP进程、同一个客户端session完成扫描前后检查，无重启；原始源配置未修改。',
        f"同步后原生量测实际调用返回{proof['sample_records']}条源记录。配置元数据快照核对通过。",'',
        'check-before记录只检查不会把0服务变为已发现；synchronized-scan记录默认扫描发布目录并验证对齐。',
        'published-manifest.json是扫描写入目录的副本；before.json/after.json与before-after-mcp.jsonl为实际MCP证据。',
        '本验证使用独立临时网关及真实研发提供者；未改远端服务或量测，未改现有源目录。未取样方法只验证发现与适配声明，不声称全部有业务数据。','']
    (output/'report.md').write_text('\n'.join(lines));print(json.dumps(proof,ensure_ascii=False))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gateway-config',type=Path,default=ROOT/'config/gateway.epri.json')
    parser.add_argument('--output-dir',type=Path,default=ROOT/'docs/validation/zero-service-sync-2026-10-23')
    args=parser.parse_args();asyncio.run(run(args.gateway_config,args.output_dir))


if __name__=='__main__':main()
