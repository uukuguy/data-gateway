"""Independent table provider using only the shared database access library."""
import argparse
from functools import partial
import hmac
import json
import os
from pathlib import Path

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from starlette.responses import JSONResponse

from data_gateway.contracts import DatabaseConfig, Result
from data_gateway.database.factory import create_backend
from data_gateway.database.source_access import DatabaseSourceAccess

from .partition import NATIVE, TOOLSET, tool_names

EFFECTS = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def create_server(config_path, host='127.0.0.1', port=18009):
    path = Path(config_path).resolve()
    config = json.loads(path.read_text())
    from .operations import TableOperations
    operations=TableOperations.from_file(path)
    server=FastMCP('数据表服务',host=host,port=port,stateless_http=True,json_response=True,
        instructions='先发现可见表，再读取结构和记录；单位与覆盖未知时保持未知。')
    for name in tool_names():
        server.add_tool(getattr(operations,name),annotations=EFFECTS,meta={'data-gateway/toolset':TOOLSET['id']})
    for name in NATIVE['tools']:
        server.add_tool(getattr(operations,name),annotations=EFFECTS,meta={'data-gateway/toolset':NATIVE['id']})

    @server.resource('data-gateway://toolsets', mime_type='application/json', description='本服务按工具集划分。同一工具集内的工具使用同一层级。')
    def toolset_descriptor() -> str:
        def entry(toolset):
            return {'id':toolset['id'],'registration_id':'table-data-provider:'+toolset['id'],'title':toolset['title'],
                'description':toolset['description'],'version':toolset.get('version','1.3.0'),
                'tools':[{'name':name,'level':toolset['level']} for name in toolset['tools']]}
        return json.dumps({'contract_version':1,'provider':'数据表服务','provider_id':'table-data-provider','version':'1.3.0',
            'toolsets':[entry(TOOLSET), entry(NATIVE)]},ensure_ascii=False)

    @server.custom_route('/health',methods=['GET'])
    async def health(request):
        return JSONResponse({'status':'ok','service':'table-data-provider'})
    return server


from .authentication import Authentication


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--host',default='127.0.0.1')
    parser.add_argument('--port',type=int,default=18009)
    args=parser.parse_args()
    token=os.getenv('TABLE_PROVIDER_TOKEN')
    if args.host not in {'127.0.0.1','localhost','::1'} and not token:
        parser.error('Remote listening requires TABLE_PROVIDER_TOKEN')
    import uvicorn
    server=create_server(args.config,args.host,args.port)
    uvicorn.run(Authentication(server.streamable_http_app(),token),host=args.host,port=args.port)


if __name__=='__main__':main()
