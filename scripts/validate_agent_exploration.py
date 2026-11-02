#!/usr/bin/env python3
"""Exercise discovered extraction routes over MCP; client code chooses all query scopes."""
import asyncio
from datetime import datetime,timedelta
import json
from pathlib import Path
import time
from zoneinfo import ZoneInfo

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

OUT=Path('docs/validation/agent-exploration-audit-2026-10-25')

async def main():
 OUT.mkdir(parents=True,exist_ok=True)
 connection=json.loads(Path('runtime/network-gateway/connection.json').read_text())
 async with httpx.AsyncClient(trust_env=False,headers=connection['headers'],timeout=120) as client:
  async with streamable_http_client(connection['url'],http_client=client) as (reader,writer,_):
   async with ClientSession(reader,writer,read_timeout_seconds=timedelta(seconds=120)) as session:
    init=await session.initialize();listing=await session.list_tools()
    report={'transport':'http','tool_count':len(listing.tools),'instructions':init.instructions,
        'kind':'deterministic client using returned metadata; not a Capstone LLM acceptance run','calls':[],'checks':{}}
    schemas=[t.model_dump(mode='json') for t in listing.tools]
    (OUT/'tools-after.json').write_text(json.dumps(schemas,ensure_ascii=False,indent=2)+'\n')
    Path('docs/api/mcp-tools.database.json').write_text(json.dumps(schemas,ensure_ascii=False,indent=2)+'\n')
    async def call(tool,**args):
     start=time.monotonic();r=await session.call_tool(tool,args);response=r.structuredContent
     report['calls'].append({'tool':tool,'arguments':args,'seconds':round(time.monotonic()-start,3),
        'is_error':r.isError,'response':response})
     (OUT/'mcp-after.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
     assert not r.isError and response['status'] in ['ok','partial'],(tool,response)
     print(tool,round(time.monotonic()-start,3),response['status'],flush=True)
     return response['data']
    capabilities=await call('discover_data_capabilities')
    guide=capabilities['autonomous_exploration']
    assert guide['inventory']['registered_tables']==1047
    assert guide['sql_execution']['sql_text_supported'] is True
    assert guide['sql_execution']['llm_required'] is False
    assert {'prepare_readonly_sql','execute_readonly_sql'}<={t.name for t in listing.tools}
    await call('discover_business_services')
    # Field-first discovery finds connected candidates and explicit metadata-only gaps.
    found=await call('search_data_catalog',query='短路阻抗',limit=20)
    assert any(t['matched_columns'] for t in found['tables'])
    found=await call('search_data_catalog',query='SG_DEV_ACLINE_P',limit=20)
    declaration=next(t for t in found['tables'] if t['table_ref'].endswith('.SG_DEV_ACLINE_P'))
    assert not declaration['readable'] and declaration['data_availability']=='declared_only'
    description=await call('describe_data_table',table=declaration['table_ref'])
    assert description['columns'] and not description['physical_schema_verified']
    assert description['data_access']['records_tool'] is None
    report['checks']['field_search_and_unimported_declaration']=True
    # A connected station table gives an executable sample call and evidenced relation.
    found=await call('search_data_catalog',query='气象站',readable_only=True,limit=20)
    station=next(t for t in found['tables'] if t['table_ref'].endswith('_B'))
    description=await call('describe_data_table',table=station['table_ref'])
    action=next(a for a in description['next_actions'] if a['tool']=='profile_data_table')
    await call(action['tool'],**action['arguments'])
    link=next(c for c in description['columns'] if c['gateway_relations'])
    target=link['gateway_relations'][0]['target_tables'][0]
    relation=await call('check_data_relation',left_table=station['table_ref'],left_field=link['name'],
        right_table=target,right_field='ID',sample_rows=3)
    request={'table':station['table_ref'],'joins':[{'table':target,'alias':'s','left':'t.'+link['name'],'right':'s.ID','kind':'left'}],
        'columns':['t.ID','t.NAME','s.ID','s.NAME'],'limit':3}
    plan=await call('prepare_data_query',request=request)
    result=await call('execute_data_query',request=request,expected_query_ref=plan['query_ref'])
    assert result['rows']
    report['checks']['sample_relation_prepare_execute']=True
    sql="""WITH linked AS (
        SELECT w.ID,w.NAME,s.NAME AS station_name FROM weather w LEFT JOIN stations s ON w.NEAR_STATION=s.ID)
        SELECT ID,NAME,station_name,ROW_NUMBER() OVER(ORDER BY ID) AS rn FROM linked ORDER BY ID LIMIT :n"""
    tables={'weather':station['table_ref'],'stations':target}
    native_plan=await call('prepare_readonly_sql',sql=sql,tables=tables,parameters={'n':3},max_rows=3)
    native=await call('execute_readonly_sql',sql=sql,tables=tables,parameters={'n':3},max_rows=3,
        expected_query_ref=native_plan['query_ref'])
    assert native['rows'] and native['row_format']=='array' and native['llm_required'] is False
    assert native['columns']==['ID','NAME','station_name','rn']
    report['checks']['native_sql_cte_window_bindings_no_llm']=True
    # Large-table metadata provides the real connected index and native storage layout.
    mapping=capabilities['database_series'][0]
    annual=mapping['table_pattern'].format(year=2024)
    description=await call('describe_data_table',table=annual)
    assert description['connected_indexes'] and description['storage_layout']
    action=next(a for a in description['next_actions'] if a['tool']=='profile_data_table')
    sample=await call(action['tool'],**action['arguments'])
    assert sample['sample_rows']>0 and not sample['whole_table_verified']
    request={'table':annual,'columns':['t.'+c for c in action['arguments']['columns']],'limit':2}
    plan=await call('prepare_data_query',request=request)
    assert plan['execution_allowed'] and plan['execution_plan']['data_query_executed'] is False
    # The client decides to constrain this extraction; the service does not impose that decision.
    identity_field=description['storage_layout'][0]['object_field']
    example=next(c['examples'][0] for c in sample['columns'] if c['field']==identity_field and c['examples'])
    raw=await call('query_source_records',table=annual,
        columns=list(dict.fromkeys([mapping['object_column'],mapping['measurement_column'],mapping['time_column'],mapping['source_column'],*mapping['value_columns'][:5]])),
        filters={identity_field:example},limit=2)
    assert raw['rows']
    row=raw['rows'][0]
    request={'table':annual,'columns':['t.'+c for c in raw['columns']],
        'filters':[{'field':'t.'+c,'op':'eq','value':row[c]} for c in
            [mapping['object_column'],mapping['measurement_column'],mapping['source_column'],mapping['time_column']]],'limit':2}
    plan=await call('prepare_data_query',request=request)
    result=await call('execute_data_query',request=request,expected_query_ref=plan['query_ref'])
    assert result['rows']
    # Demonstrate raw bucket decoding in CLIENT CODE and compare to the registered decoder.
    stamp=datetime.fromisoformat(str(row[mapping['time_column']])).replace(tzinfo=ZoneInfo(mapping['timezone']))
    stop=stamp+timedelta(seconds=5*mapping['sample_seconds'])
    series=await call('query_database_series',mapping=mapping['id'],object_id=row[mapping['object_column']],
        measurement_id=row[mapping['measurement_column']],source_id=row[mapping['source_column']],
        start_time=stamp.isoformat(),end_time=stop.isoformat())
    expected=[None if row[c] is None else float(row[c]) for c in mapping['value_columns'][:5]]
    points=series.get('points',series.get('series',[]))
    assert [p['value'] for p in points]==expected,(series,expected)
    report['checks']['large_table_information_and_client_decoding']=True
    report['client_decoded_example']={'source_table':annual,'object_id':row[mapping['object_column']],
        'measurement_id':row[mapping['measurement_column']],'source_id':row[mapping['source_column']],
        'start_time':stamp.isoformat(),'values':expected,'semantic_meaning_not_inferred':True}
    # Business route follows actual available years/times and chooses a source explicitly.
    objects=await call('find_business_objects',object_type='grid',name='北京电网',limit=2)
    ref=objects['objects'][0]['object_ref']
    metrics=await call('list_object_metrics',object_ref=ref,query='发电有功',limit=10)
    option=next(o for m in metrics['metrics'] for o in m['query_options'] if o['metric_ref']['mapping_id']=='grid.minute')
    availability=await call('get_metric_availability',metric_ref=option['metric_ref'],start_year=2024,end_year=2024)
    source=next(s for y in availability['years'] for s in y['sources'])
    stamp=datetime.fromisoformat(source['first_record_time']).replace(tzinfo=ZoneInfo(availability['timezone']))
    stop=stamp+timedelta(minutes=5)
    sources=await call('discover_metric_sources',metric_ref=option['metric_ref'],start_time=stamp.isoformat(),end_time=stop.isoformat())
    source=next(s for s in sources['sources'] if s['source_id']==source['source_id'])
    series=await call('query_object_series',metric_ref=option['metric_ref'],source_id=source['source_id'],
        start_time=stamp.isoformat(),end_time=stop.isoformat())
    assert len(series.get('points',series.get('series',[])))==5
    report['checks']['business_object_metric_history_source_series']=True
    report['status']='passed_agent_visible_exploration_routes'
    (OUT/'mcp-after.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(report['status'],flush=True)

if __name__=='__main__':asyncio.run(main())
