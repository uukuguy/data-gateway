"""Runnable provider example: the same three table tools locally or over MCP."""
import argparse
import json
import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import Tool as MCPTool

from .grid_tool_implementations import declarations
from .toolset_registry import ExecutionBinding, ToolDefinition, ToolsetDefinition
from .toolset_runtime import RegisteredTool, RegisteredToolset

NAMES = ('list_source_tables', 'describe_source_table', 'query_source_records')
TITLE = '基础表访问'
DESCRIPTION = '发现当前数据源可见表、查看字段与主键，并分页读取明确选择的表记录。'


def methods(gateway):
    available = declarations(gateway, published_names=set(NAMES))
    from .default_toolsets.local_datasets.implementation import list_source_tables
    from .default_toolsets.shared import DefaultToolContext, bind_implementations
    context = DefaultToolContext(gateway, set(NAMES))
    for tool in bind_implementations(gateway, [list_source_tables], context=context).values():
        available[tool.name] = tool
    return {name: available[name] for name in NAMES}


def load(gateway):
    """Normal Python registration entry; no changes to platform code required."""
    from .tool_profiles import publication
    profile = publication(gateway)
    tools = []
    for name, method in methods(gateway).items():
        async def invoke(_method=method, **arguments):
            return await _method.run(arguments, convert_result=True)
        definition = ToolDefinition(name, name, 'basic_tables', method.description,
            method.parameters, method.fn_metadata.output_schema,
            ExecutionBinding('local', name, gateway.catalog.settings.data_environment))
        availability = profile['tool_availability'].get(name, {'status': 'unknown', 'live_data_verified': False})
        if name == 'list_source_tables' and gateway.database is not None and availability.get('status') != 'configured':
            availability = {'status': 'configured', 'live_data_verified': False}
        tools.append(RegisteredTool(definition, invoke, method.annotations,
            {'usage': '先列出可见表，再读取表结构，最后使用已发现的表引用读取记录；不猜测表名或字段含义。'},
            availability))
    return [RegisteredToolset(ToolsetDefinition('basic_tables', TITLE, tuple(t.definition for t in tools)),
                             tools, DESCRIPTION, '基础表访问示例', '1.0')]


def create_provider(gateway, host='127.0.0.1', port=18009):
    """Independent MCP provider, exposing only the three original data tools."""
    provider = FastMCP(TITLE, host=host, port=port, stateless_http=True, json_response=True,
                      instructions=DESCRIPTION + ' 不声明未知单位或完整覆盖。')
    for method in methods(gateway).values():
        provider.add_tool(method.fn, annotations=method.annotations, meta={'data-gateway/toolset': 'basic_tables'})
    return provider


def manifest(gateway, connection_id):
    from .toolset_import import draft
    tools = {name: MCPTool(name=name, description=method.description, inputSchema=method.parameters,
                           outputSchema=method.fn_metadata.output_schema, annotations=method.annotations).model_dump(mode='json', exclude_none=True)
             for name, method in methods(gateway).items()}
    return draft(tools, connection_id=connection_id, selections={name:name for name in NAMES},
                 toolset_id='basic_tables', title=TITLE, description=DESCRIPTION,
                 provider='基础表访问示例', version='1.0', environment_id=gateway.catalog.settings.data_environment)


def main():
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=18009)
    parser.add_argument('--export-manifest', type=Path)
    parser.add_argument('--connection-id', default='table_provider')
    args = parser.parse_args()
    from .service import Gateway
    gateway = Gateway.from_file(args.config)
    if args.export_manifest:
        with args.export_manifest.open('x') as output:
            output.write(json.dumps(manifest(gateway,args.connection_id),ensure_ascii=False,indent=2)+'\n')
        return
    provider = create_provider(gateway,args.host,args.port)
    token = os.getenv('BASIC_TABLE_PROVIDER_TOKEN')
    if args.host not in {'127.0.0.1','localhost','::1'} and not token:
        parser.error('External listening requires BASIC_TABLE_PROVIDER_TOKEN')
    from .server import BearerMiddleware
    import uvicorn
    app = provider.streamable_http_app()
    uvicorn.run(BearerMiddleware(app,token) if token else app,host=args.host,port=args.port)


if __name__ == '__main__':
    main()
