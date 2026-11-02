#!/usr/bin/env python3
"""Discover, build and receive models through MCP; never read the server artifact path."""
import argparse
import asyncio
import base64
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import tempfile
import time
import zipfile

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def validate(session,args):
    tools={t.name for t in (await session.list_tools()).tools}
    required={'discover_network_models','inspect_network_model','build_network_model',
              'get_network_model_job','get_network_model_artifact','read_network_model_artifact'}
    assert required<=tools,required-tools
    async def call(name,**arguments):
        result=await session.call_tool(name,arguments)
        assert not result.isError or (name == 'get_network_model_job' and result.structuredContent and (result.structuredContent.get('data') or {}).get('state') == 'failed'), (name,result)
        response=result.structuredContent
        assert response and (response['status'] in {'ok','partial'} or (name == 'get_network_model_job' and (response.get('data') or {}).get('state') == 'failed')), (name,response)
        return response['data']
    discovery=await call('discover_network_models')
    output=args.output;output.mkdir(parents=True,exist_ok=True)
    report={'transport':args.transport,'tool_count':len(tools),'discovery':discovery,'items':[],
            'shared_filesystem_used':False,'different_physical_machine':False,'purpose':args.purpose,'power_flow_verified':args.purpose=='demo_power_flow','power_flow_is_demo_only':args.purpose=='demo_power_flow'}
    async def wait(job):
        deadline=time.monotonic()+args.timeout
        while job['state'] in {'queued','running'}:
            assert time.monotonic()<deadline,job
            await asyncio.sleep(1)
            job=await call('get_network_model_job',job_ref=job['job_ref'])
        return job
    for scope in args.scopes:
        for fmt in ['pandapower','pypsa']:
            start=time.monotonic()
            job=await wait(await call('build_network_model',scope_id=scope,target_format=fmt,purpose=args.purpose))
            assert job['state']=='succeeded',job
            manifest=await call('get_network_model_artifact',artifact_ref=job['artifact_ref'])
            digest=hashlib.sha256();offset=0
            # Client storage is separate. File bytes arrive only in tools/call results.
            with tempfile.TemporaryDirectory(prefix='mcp-model-client-') as directory:
                path=Path(directory)/'download.zip'
                with path.open('wb') as file:
                    while True:
                        chunk=await call('read_network_model_artifact',artifact_ref=job['artifact_ref'],offset=offset)
                        raw=base64.b64decode(chunk['base64'],validate=True)
                        assert len(raw)==chunk['bytes'] and chunk['offset']==offset
                        file.write(raw);digest.update(raw);offset+=len(raw)
                        if chunk['next_offset'] is None:break
                        assert chunk['next_offset']==offset
                assert offset==manifest['bytes'] and digest.hexdigest()==manifest['sha256']
                with zipfile.ZipFile(path) as archive:
                    assert set(archive.namelist())==set(manifest['files'])
                    archive.extractall(directory)
                model_path=Path(directory)/manifest['model_file']
                from data_gateway.model_engines import validate_native
                verification=validate_native(model_path,fmt,calculate=args.purpose=='demo_power_flow')
                counts={k:verification[k] for k in ['buses','lines']}
                if args.purpose=='demo_power_flow':
                    assert manifest['quality']['demo_only'] and not manifest['quality']['real_power_flow_ready']
                    assert manifest['quality']['power_flow_ready']
                    assert verification['power_flow_converged'] and verification['optimization_converged'],verification
                    assert verification['load_mw']>0
                    assert verification['demo_counts']==manifest['loaded_counts']
                else:
                    assert verification['inactive_lines'] and verification['unknown_r']
                    assert verification['native_equipment_counts']==manifest['native_equipment_counts']
                    assert counts==manifest['loaded_counts'] and counts['lines']>0
                    assert not manifest['quality']['power_flow_ready']
                native=verification['native_equipment_counts']
            item={'scope_id':scope,'target_format':fmt,'manifest':manifest,'client_loaded_counts':counts,'client_native_equipment_counts':native,
                  'client_verification':verification,'sha256_verified':True,'bytes_received':offset,'seconds':round(time.monotonic()-start,3)}
            report['items'].append(item)
            (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
            print(f'{scope} {fmt}: received {offset} bytes, loaded {counts}',flush=True)
    strict=await wait(await call('build_network_model',scope_id=args.scopes[0],purpose='power_flow'))
    assert strict['state']=='failed' and strict['error']['reason']=='model_not_calculation_ready'
    report.update(status='passed_demo_delivery_and_client_calculation' if args.purpose=='demo_power_flow' else 'passed_topology_delivery',strict_power_flow_rejected=strict,
                  note='Explicit demo or topology delivery only; source gaps/assumptions remain. Real operating models are not asserted.')
    (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')


async def main(args):
    if args.transport=='stdio':
        from data_gateway.client import connect
        async with connect(args.config) as session:await validate(session,args)
    else:
        connection=json.loads(args.connection.read_text())
        async with httpx.AsyncClient(trust_env=False,timeout=180,headers=connection['headers']) as client:
            async with streamable_http_client(connection['url'],http_client=client) as (reader,writer,_):
                async with ClientSession(reader,writer,read_timeout_seconds=timedelta(seconds=180)) as session:
                    await session.initialize();await validate(session,args)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--purpose',choices=['topology','demo_power_flow'],default='topology')
    parser.add_argument('--transport',choices=['http','stdio'],default='http')
    parser.add_argument('--connection',type=Path,default=Path('runtime/network-gateway/connection.json'))
    parser.add_argument('--config',type=Path,default=Path('config/gateway.database.sqlite.json'))
    parser.add_argument('--scopes',nargs='+',default=['state_grid','north','east','central','northeast','northwest','southwest'])
    parser.add_argument('--timeout',type=int,default=900)
    parser.add_argument('--output',type=Path,default=Path('docs/validation/network-models-2026-10-25'))
    asyncio.run(main(parser.parse_args()))
