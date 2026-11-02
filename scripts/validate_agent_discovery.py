#!/usr/bin/env python3
"""Black-box MCP contract acceptance: only connection/auth are read, never repo contracts."""
import argparse
import asyncio
import json
from pathlib import Path
import time
import httpx
import jsonschema
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def validate(connection, output):
    output.mkdir(parents=True,exist_ok=True)
    report={'status':'running','repository_contracts_read':False,'llm_reasoning_quality_evaluated':False,'calls':[],'routes':[]}
    async with httpx.AsyncClient(headers=connection.get('headers'),trust_env=False,timeout=120) as client:
        async with streamable_http_client(connection['url'],http_client=client) as (reader,writer,_):
            async with ClientSession(reader,writer) as session:
                await session.initialize()
                tools={t.name:t for t in (await session.list_tools()).tools}
                (output/'tools.json').write_text(json.dumps([t.model_dump(mode='json') for t in tools.values()],ensure_ascii=False,indent=2))
                async def call(name,arguments=None,allow_error=False):
                    args=arguments or {};jsonschema.validate(args,tools[name].inputSchema)
                    r=await session.call_tool(name,args);payload=r.structuredContent
                    assert payload is not None,(name,r)
                    jsonschema.validate(payload,tools[name].outputSchema)
                    assert allow_error or not r.isError,(name,payload)
                    guide=payload['provenance']['agent_guidance']
                    for action in guide['next_actions']+guide.get('recovery_actions',[]):
                        assert action['tool'] in tools
                        jsonschema.validate(action['arguments'],tools[action['tool']].inputSchema)
                    report['calls'].append({'tool':name,'status':payload['status']})
                    return payload
                async def act(action):return await call(action['tool'],action['arguments'])
                try:
                    discovered=(await call('discover_gateway'))['data']
                    assert {t['name'] for t in discovered['tools']}==set(tools)
                    assert not discovered['live_data_verified']
                    contracts={}
                    for entry in discovered['tools']:
                        c=(await act(entry['contract']))['data'];contracts[entry['name']]=c
                        assert c['input_schema']==tools[entry['name']].inputSchema
                        assert c['output_schema']==tools[entry['name']].outputSchema
                        assert c['semantic_contracts']
                        for binding in c['input_bindings'].values():
                            assert all(b['tool'] in tools for b in binding['candidates'])
                    report['published_tools']=len(tools);report['contracts_checked']=len(contracts)
                    (output/'contracts.json').write_text(json.dumps(contracts,ensure_ascii=False,indent=2))
                    for item in discovered['schemas']:
                        schema=(await act(item['contract']))['data']['json_schema'];jsonschema.Draft202012Validator.check_schema(schema)
                    report['schemas_checked']=len(discovered['schemas'])
                    guide=(await act(discovered['guide']))['data']
                    (output/'guide.json').write_text(json.dumps(guide,ensure_ascii=False,indent=2))
                    assert 'source_instance' in guide['rules']['identity']['must_match']
                    assert 'partial' in guide['rules']['quality']['status']
                    resource=await session.read_resource(discovered['resource'])
                    assert json.loads(resource.contents[0].text)['contract_revision']==guide['contract_revision']
                    report['routes'].append('initialize → tools/list → discover_gateway → every published contract/schema/resource')
                    if 'find_business_objects' in tools:
                        objects=await call('find_business_objects',{'object_type':'grid','query':'华北','limit':2})
                        actions=objects['provenance']['agent_guidance']['next_actions']
                        action=next(a for a in actions if a['tool']=='get_business_object')
                        obj=(await act(action))['data']['object'];assert obj['object_ref']==action['arguments']['object_ref']
                        wrong={**obj['object_ref'],'source_instance':'different-source'}
                        error=await call('get_business_object',{'object_ref':wrong},allow_error=True)
                        assert error['status']=='error'
                        assert error['provenance']['agent_guidance']['recovery'][0]['retry_policy']=='after_correction'
                        for repair in error['provenance']['agent_guidance']['recovery_actions']: await act(repair)
                        await act(action)  # Valid identity remains usable after the failed call.
                        report['routes'].append('object search → returned detail action; reject wrong identity domain')
                    if 'search_data_catalog' in tools:
                        tables=(await call('search_data_catalog',{'query':'电网','limit':5,'readable_only':True}))['data']['tables']
                        assert tables
                        table=tables[0]['table_ref'];desc=(await call('describe_data_table',{'table':table}))['data']
                        columns=[c['name'] for c in desc['columns'][:2]]
                        page=await call('query_source_records',{'table':table,'columns':columns,'limit':1})
                        actions=page['provenance']['agent_guidance']['next_actions']
                        if actions:await act(actions[0])
                        observed=page['data']['rows'][0]
                        request={'table':table,'columns':['t.'+c for c in columns],
                                 'filters':[{'field':'t.'+c,'op':'eq','value':observed[c]} for c in columns],'limit':1}
                        req_contract=contracts['prepare_data_query']['input_schema_details'][0]
                        req_schema=(await call(req_contract['tool'],req_contract['arguments']))['data']['json_schema']
                        jsonschema.validate(request,req_schema)
                        plan=(await call('prepare_data_query',{'request':request}))['data']
                        query=(await call('execute_data_query',{'request':request,'expected_query_ref':plan['query_ref']}))['data']
                        assert query['rows']==[{'t.'+c:observed[c] for c in columns}], 'Filtered structured projection must match the observed source row'
                        report['routes'].append('semantic discovery → table schema → raw records/pagination and independent structured preflight/query')
                    if 'discover_region_scopes' in tools:
                        scopes=(await call('discover_region_scopes'))['data']
                        scope=scopes['regions'][0]['scope_id']
                        members=await call('get_region_members',{'scope':scope,'limit':1})
                        action=next(a for a in members['provenance']['agent_guidance']['next_actions'] if a['tool']=='get_region_members')
                        assert action['arguments']['expected_scope_ref']==members['data']['scope_ref']
                        await act(action);report['routes'].append('scope discovery → membership → version-bound continuation')
                    if 'discover_network_models' in tools:
                        models=(await call('discover_network_models'))['data']
                        assert models['scopes']
                        schema_action=next(a for a in contracts['read_network_model_view']['payload_schemas'] if a['arguments']['schema_ref'].endswith('v2'))
                        schema=(await act(schema_action))['data']['json_schema']
                        assert 'summary_edge' in schema['$defs']
                        assert not schema['$defs']['summary_edge']['properties']['electrical_equivalent']['const']
                        report['routes'].append('model discovery → versioned payload schema over MCP; no model build required for listing')
                    report['status']='passed'
                except Exception as exc:
                    report['status']='failed';report['failure']=type(exc).__name__+': '+str(exc);raise
                finally:
                    (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps({k:v for k,v in report.items() if k!='calls'},ensure_ascii=False))


def main():
    p=argparse.ArgumentParser();p.add_argument('--connection',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();asyncio.run(validate(json.loads(a.connection.read_text()),a.output))

if __name__=='__main__':main()
