"""Export the provider's public toolset contract, including source metadata."""
import argparse
import asyncio
import json
from pathlib import Path

from table_data_provider.partition import TOOLSET
from table_data_provider.server import create_server

async def export(config, url, auth_env, execution="mcp"):
    provider=create_server(config)
    tools={tool.name:tool for tool in await provider.list_tools()}
    environment='synthetic' if json.loads(Path(config).read_text())['database'].get('origin')=='synthetic' else 'historical'
    document={'contract_version':1,'registration_id':'table-data-provider:'+TOOLSET['id'],'id':TOOLSET['id'],
        'title':TOOLSET['title'],'description':TOOLSET['description'],'provider':'接入示范','version':'1.3.0',
        'metadata':{'provider_id':'table-data-provider','owner':{'team':'接入示范'},
            'documentation':'examples/table-data-provider/README.md',
            'tags':['数据表','目录','只读查询'],
            'data_sources':[{'id':'provider_database','name':'数据方独立数据库','type':'database',
                'origin':'synthetic' if environment=='synthetic' else 'source',
                'description':'由数据方配置并持有，网关不持有数据库连接。',
                'limitations':['可见表范围由提供方数据库权限决定；元数据存在不证明记录覆盖完整。']}],
            'limitations':['单位和业务语义未提供时保持未知，不根据字段名猜测。']},
        'connections':{'table_provider':{'kind':'mcp','url':url,'environment_id':environment,
            'headers_env':{'Authorization':auth_env} if auth_env else {},'timeout_seconds':30}},
        'tools':[{'id':name,'name':name,'description':tools[name].description,'selection':{'level':TOOLSET['level']},
            'input_schema':tools[name].inputSchema,'output_schema':tools[name].outputSchema,
            'annotations':tools[name].annotations.model_dump(exclude_none=True),'environment_required':True,
            'execution':{'kind':'mcp','target':'table_provider/'+name,'environment_id':environment},
            'metadata':{'source_ids':['provider_database'],'tags':['数据库访问'],'limitations':['不推断缺失字段含义或单位。']}}
            for name in TOOLSET['tools']]}
    if execution=='local':
        document.pop('connections')
        document['implementation']={'factory':'table_data_provider.native:load'}
        document['metadata']['data_sources'][0]['description']='使用网关实例已配置的数据源。'
        for tool in document['tools']:
            tool['execution']={'kind':'local','target':'table_data_provider.operations:TableOperations.'+tool['name'],'environment_id':environment}
    elif execution=='http':
        from table_data_provider.api import PATHS
        document['connections']={'table_provider':{'kind':'http','base_url':url,'environment_id':environment,
            'headers_env':{'Authorization':auth_env} if auth_env else {},'timeout_seconds':30,
            'operations':{name:{'method':'POST','path':path} for name,path in PATHS.items()}}}
        for tool in document['tools']:tool['execution']['kind']='http'
    return document

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--url',default='http://127.0.0.1:18009/mcp')
    parser.add_argument('--execution',choices=['local','http','mcp'],default='mcp')
    parser.add_argument('--auth-env',default='BASIC_TABLE_AUTH')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    document=asyncio.run(export(args.config,args.url,args.auth_env,args.execution))
    # Validation is a build-time check inside this repository. The data service does not load a gateway.
    try:
        from data_gateway.registration_contract import validate_contract
    except ImportError:
        validate_contract=None
    if validate_contract is not None:
        validate_contract(document)
    with args.output.open('x') as output:output.write(json.dumps(document,ensure_ascii=False,indent=2)+'\n')
    print('Exported complete toolset contract; no gateway configuration was modified.')
