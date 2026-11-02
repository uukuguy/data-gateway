#!/usr/bin/env python3
"""HTTP client scenario round-trip; all artifact bytes travel over MCP."""
import asyncio
import base64
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import tempfile
import zipfile

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from data_gateway.model_engines import validate_native


async def main():
    output=Path('docs/validation/model-inputs-2026-10-25');output.mkdir(parents=True,exist_ok=True)
    connection=json.loads(Path('runtime/network-gateway/connection.json').read_text())
    async with httpx.AsyncClient(trust_env=False,timeout=300,headers=connection['headers']) as client:
        async with streamable_http_client(connection['url'],http_client=client) as (reader,writer,_):
            async with ClientSession(reader,writer,read_timeout_seconds=timedelta(seconds=300)) as session:
                await session.initialize()
                listing=await session.list_tools()
                Path('docs/api/mcp-tools.database.json').write_text(json.dumps([t.model_dump(mode='json') for t in listing.tools],ensure_ascii=False,indent=2)+'\n')
                async def call(name,**arguments):
                    result=await session.call_tool(name,arguments)
                    assert not result.isError,(name,str(result)[:300])
                    response=result.structuredContent
                    assert response and response['status'] in ['ok','partial'],(name,response)
                    return response['data']
                async def build(**args):
                    job=await call('build_network_model',**args)
                    for _ in range(900):
                        if job['state'] not in ['queued','running']:return job
                        await asyncio.sleep(1)
                        job=await call('get_network_model_job',job_ref=job['job_ref'])
                    raise AssertionError('Model build timeout')
                async def download(ref,directory):
                    manifest=await call('get_network_model_artifact',artifact_ref=ref)
                    data=bytearray();offset=0
                    while True:
                        chunk=await call('read_network_model_artifact',artifact_ref=ref,offset=offset)
                        data.extend(base64.b64decode(chunk['base64'],validate=True))
                        if chunk['next_offset'] is None:break
                        offset=chunk['next_offset']
                    assert len(data)==manifest['bytes'] and hashlib.sha256(data).hexdigest()==manifest['sha256']
                    path=Path(directory)/'artifact.zip';path.write_bytes(data)
                    with zipfile.ZipFile(path) as archive:archive.extractall(directory)
                    return manifest,json.loads((Path(directory)/'source-model.json').read_text())
                discovery=await call('discover_network_models',detail=True)
                assert 'scenario_schema' in discovery
                report={'tool_count':len(listing.tools),'scope':'north','items':[],
                    'transport':'http','source':'real SQLite snapshot with explicit demo assumptions',
                    'scenario_origin':'validation-client synthetic case','shared_server_filesystem':False}
                baseline=await build(scope_id='north',purpose='demo_power_flow')
                assert baseline['state']=='succeeded',baseline
                with tempfile.TemporaryDirectory() as directory:
                    _,model=await download(baseline['artifact_ref'],directory)
                ids={b['id']:b['source_node_ids'][0] for b in model['buses'] if b['source_node_ids']}
                scenario={'name':'http-custom-case-v1','loads':[], 'generators':[]}
                for r in model['scenario']['loads']:
                    scenario['loads'].append({'id':'client:'+r['id'],'node_id':ids[r['bus']],
                        'p_mw':r['p_mw']*2,'q_mvar':r['q_mvar']*2})
                for r in model['scenario']['slacks']:
                    scenario['generators'].append({'id':'client:'+r['id'],'node_id':ids[r['bus']],
                        'control':'Slack','p_mw':0,'q_mvar':0,'vm_pu':1.01,'p_min_mw':0,
                        'p_max_mw':r['p_max_mw']*2,'q_min_mvar':-r['q_max_mvar']*2,'q_max_mvar':r['q_max_mvar']*2,'cost':2})
                expected=sum(r['p_mw'] for r in scenario['loads'])
                for fmt in ['pandapower','pypsa']:
                    job=await build(scope_id='north',purpose='demo_power_flow',target_format=fmt,scenario=scenario)
                    assert job['state']=='succeeded',job
                    assert job['job_ref']!=baseline['job_ref']
                    with tempfile.TemporaryDirectory() as directory:
                        manifest,model=await download(job['artifact_ref'],directory)
                        assert model['scenario_input']['name']==scenario['name']
                        assert len(model['scenario']['loads'])==len(scenario['loads'])
                        result=validate_native(Path(directory)/manifest['model_file'],fmt,True)
                        assert result['power_flow_converged'] and result['optimization_converged'],result
                        assert abs(result['load_mw']-expected)<1e-8
                    report['items'].append({'format':fmt,'manifest':manifest,'client_verification':result,
                        'expected_load_mw':expected,'sha256_verified':True})
                    print(fmt+' custom scenario passed',flush=True)
                strict=await call('inspect_network_model',scope_id='north',purpose='power_flow',scenario=scenario)
                for _ in range(450):
                    if strict['state'] not in ['queued', 'running']:
                        break
                    await asyncio.sleep(strict['poll_after_seconds'])
                    strict=await call('get_network_model_job',job_ref=strict['job_ref'])
                assert strict['state']=='succeeded',strict
                strict=strict['inspection']
                assert not strict['quality']['power_flow_ready'] and strict['quality']['checks']
                report['strict_inspection']=strict
                report['status']='passed_custom_scenario_delivery_and_client_calculation'
                (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')


if __name__=='__main__':asyncio.run(main())
