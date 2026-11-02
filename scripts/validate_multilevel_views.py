#!/usr/bin/env python3
"""Bounded actual-HTTP acceptance of v2 composites and drilldowns; no solver execution."""
import argparse
import asyncio
from datetime import timedelta
import json
from pathlib import Path
import time
import httpx
import jsonschema
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def validate(connection, output, scopes):
    output.mkdir(parents=True, exist_ok=True)
    schema=json.loads(Path('docs/api/gateway-electrical-view-v2.schema.json').read_text())
    validator=jsonschema.Draft202012Validator(schema)
    report={'status':'running','scopes':[],'solver_executed':False,'schema_responses':0}
    async with httpx.AsyncClient(headers=connection.get('headers'),trust_env=False,timeout=180) as http:
        async with streamable_http_client(connection['url'],http_client=http) as (reader,writer,_):
            async with ClientSession(reader,writer,read_timeout_seconds=timedelta(seconds=180)) as session:
                await session.initialize()
                tools=[t.model_dump(mode='json') for t in (await session.list_tools()).tools]
                (output/'tools.json').write_text(json.dumps(tools,ensure_ascii=False,indent=2))
                async def call(tool,**args):
                    r=await session.call_tool(tool,args)
                    assert not r.isError,r.structuredContent
                    data=r.structuredContent['data']
                    if data.get('schema')=='gateway-electrical-view/2':
                        validator.validate(data);report['schema_responses']+=1
                    return data
                discovery=await call('discover_network_models')
                assert discovery['count']==10
                report['model_count']=10;report['tool_count']=len(tools)
                async def read(view,stream,limit=17):
                    records=[];cursor=None
                    while True:
                        page=await call('read_network_model_view',view_ref=view['view_ref'],stream=stream,cursor=cursor,limit=limit)
                        assert page['model_revision']==view['model_revision']
                        records.extend(page['records']);cursor=page['next_cursor']
                        if cursor is None:break
                    assert len(records)==page['total_count']==len({r['id'] for r in records})
                    return records
                async def child(parent,target):
                    result=await call('open_network_model_view',model_ref=parent['model_ref'],parent_view_ref=parent['view_ref'],
                                      expected_model_revision=parent['model_revision'],target=target)
                    for field in ['schema','model_revision','source_snapshot_ref','selection_ref']:
                        assert result[field]==parent[field]
                    return result
                try:
                    for scope in scopes:
                        started=time.monotonic()
                        root=await call('open_network_model_view',model_ref='grid:'+scope,view_schema='gateway-electrical-view/2')
                        if root['state']=='preparing':
                            deadline=time.monotonic()+1800
                            while True:
                                job=await call('get_network_model_job',job_ref=root['preparation_ref'])
                                assert job['state']!='failed',job
                                if job['state']=='succeeded':break
                                assert time.monotonic()<deadline,'preparation timeout'
                                await asyncio.sleep(1)
                            root=await call('open_network_model_view',model_ref='grid:'+scope,view_schema='gateway-electrical-view/2')
                        seconds=round(time.monotonic()-started,3)
                        assert root['overview_coverage']['source_selection']['profile']==('regional' if scope in ['north','east','central','northeast','northwest','southwest'] else 'national')
                        nodes=await read(root,'summary_nodes',2);edges=await read(root,'summary_edges',2)
                        ids={n['id'] for n in nodes}
                        assert all(e['source_id'] in ids and e['target_id'] in ids for e in edges)
                        all_lines=set()
                        for edge in edges:
                            member=await child(root,edge['expand_target']);lines=await read(member,'devices')
                            assert len(lines)==edge['member_count']
                            assert all(d['kind']=='line' and d.get('source_endpoints') for d in lines)
                            assert not all_lines.intersection(d['id'] for d in lines)
                            all_lines.update(d['id'] for d in lines)
                        current=root;path=[]
                        # Deterministic nonempty descent to an actual station.
                        for depth in range(32):
                            candidates=await read(current,'summary_nodes')
                            candidates=[n for n in candidates if n.get('expand_target') and (n.get('active_station_count',0)>0 or n['group_kind']=='station')]
                            assert candidates,'No expandable active station path'
                            selected=candidates[0];current=await child(current,selected['expand_target']);path.append({'name':selected.get('name'),'kind':selected['group_kind'],'view_ref':current['view_ref']})
                            if selected['group_kind']=='station':break
                        else:raise AssertionError('directory descent exceeded bound')
                        records={s:await read(current,s) for s in ['devices','ports','connectivity_nodes','connections','boundaries']}
                        ports={p['id'] for p in records['ports']};node_ids={n['id'] for n in records['connectivity_nodes']}
                        assert all(c['port_id'] in ports and c['connectivity_node_id'] in node_ids for c in records['connections'])
                        assert records['devices']
                        device=await child(current,records['devices'][0]['id'])
                        assert device['streams']['devices']['total_count']>0
                        bad=await session.call_tool('open_network_model_view',{'model_ref':root['model_ref'],'parent_view_ref':root['view_ref'],
                              'expected_model_revision':'wrong','target':nodes[0]['id']})
                        assert bad.isError and bad.structuredContent['gaps'][0]['reason']=='revision_mismatch'
                        sample={'root':root,'summary_nodes':nodes,'summary_edges':edges,'path':path,'station':current,'station_records':records}
                        (output/(scope+'.json')).write_text(json.dumps(sample,ensure_ascii=False,indent=2))
                        result={'scope':scope,'preparation_seconds':seconds,'devices':root['streams']['devices']['total_count'],
                                'summary_nodes':len(nodes),'summary_edges':len(edges),'unique_summary_member_lines':len(all_lines),
                                'drilldown_depth':len(path),'reference_closure':True,'same_baseline':True,'revision_rejection':True}
                        report['scopes'].append(result);print(json.dumps(result,ensure_ascii=False),flush=True)
                        (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
                    report['status']='passed'
                except Exception as exc:
                    report['status']='failed';report['failure']=str(exc);raise
                finally:
                    (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))


def main():
    p=argparse.ArgumentParser();p.add_argument('--connection',type=Path,default=Path('runtime/connections/development.json'))
    p.add_argument('--output',type=Path,default=Path('docs/validation/multilevel-views-2026-10-26'))
    p.add_argument('--scopes',nargs='+',default=['north_three','south_three','three_hua','state_grid'])
    args=p.parse_args();asyncio.run(validate(json.loads(args.connection.read_text()),args.output,args.scopes))

if __name__=='__main__':main()
