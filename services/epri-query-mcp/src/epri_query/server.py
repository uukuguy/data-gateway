"""Standalone authenticated Streamable HTTP MCP entrypoint."""
import argparse
from functools import wraps, partial
import json
import logging
from pathlib import Path

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.responses import JSONResponse
from .authentication import Authentication
from .common import guarded_signature
from .execution_budget import request_budget
from .service import QueryService

GROUPS = {'query_schema': ['search_data_catalog', 'describe_data_table'], 'structured_query': ['prepare_data_query', 'execute_data_query'], 'service': ['describe_service']}
GROUP_DESCRIPTIONS = {'query_schema': ('数据表与字段目录', '搜索可查询的数据表并查看表及字段说明。'), 'structured_query': ('结构化查询', '准备和执行受约束的结构化数据查询。'), 'service': ('服务说明', '了解服务来源、能力及使用边界。')}
OPERATION_ROLES = {
    'search_data_catalog': 'table-search/1',
    'describe_data_table': 'table-description/1',
    'prepare_data_query': 'query-preflight/1',
    'execute_data_query': 'query-execution/1',
}
COMPANIONS = {
    'describe_service': ['search_data_catalog'],
    'search_data_catalog': ['describe_data_table', 'describe_service'],
    'describe_data_table': ['prepare_data_query', 'search_data_catalog', 'describe_service'],
    'prepare_data_query': ['execute_data_query', 'describe_data_table', 'describe_service'],
    'execute_data_query': ['prepare_data_query', 'describe_service'],
}
SEARCH_HINTS = {
    'describe_service': (['结构化查询服务', '查询来源', '数据环境'], '核对查询服务的来源身份、环境和读取限制'),
    'search_data_catalog': (['按字段找表', '注释找表', '检索表名', '字段组合', '业务关键词'], '不知道表名，如何按字段和注释找表'),
    'describe_data_table': (['列类型', '表结构', '主键', '索引', '数值列', '日期列'], '查看列类型与主键，哪些字段可用于数值聚合和日期过滤'),
    'prepare_data_query': (['查询预检', '扫描风险', '关联重复', '查询计划'], '估算聚合查询的扫描风险，检查关联是否放大行数'),
    'execute_data_query': (['执行查询', '受控取数', '结构化查询', '预检引用'], '按预检引用执行查询，核对返回行数和截断状态'),
}
SELECTION_CONDITIONS = {
    'describe_service': ('核对目标服务、来源和环境。后续调用逐次传入本服务的 read_constraints，缺失或不符时停止。', '声明不能证明数据新鲜度、覆盖或跨服务快照一致。'),
    'search_data_catalog': ('先核对来源。未知表名可用 metadata_terms 查名称和达梦注释，已知字段可用 required_columns。', '命中只提供候选。估算行数不等于实际记录数，空结果不能证明业务不存在。'),
    'describe_data_table': ('使用授权搜索返回的完整 table_ref。核对 readable、字段类型和主键。field_candidates 多选时用 numeric_terms 或 calendar_terms 按列名和达梦列注释缩小范围。', '字段名和类型不能证明业务含义、单位或统计粒度。'),
    'prepare_data_query': ('使用已查证的表和字段。核对请求与结构指纹、扫描风险及关联基数。', '预检不执行取数。输出行数上限不限制扫描量，也不证明聚合口径正确。'),
    'execute_data_query': ('原样提交预检请求，将 query_ref 传给 expected_query_ref。支持版本校验时传 expected_source_revision，变化后重新发现。', '结果截断时不能按全量解释。未收到终态先查回执，不自动重发。'),
}
EFFECTS = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

def create_app(config, token, host='127.0.0.1', port=8000):
    service = QueryService(config)
    server = FastMCP(service.service_name, host=host, port=port, stateless_http=True, json_response=True,
        instructions='先调用 describe_service 了解来源与边界。对象标识必须保留 source_instance；不能把同一来源当成独立证据。错误看 status/error，成功看 data 与 provenance。',
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,
            allowed_hosts=service.settings.allowed_hosts, allowed_origins=[]))
    limiter = anyio.CapacityLimiter(4)
    def bind(method):
        @wraps(method)
        async def invoke(*args, **kwargs):
            # Keep ownership until the native call exits; never abandon a running query.
            with request_budget(service.settings.request_timeout_seconds):
                with anyio.fail_after(service.settings.request_timeout_seconds):
                    return await anyio.to_thread.run_sync(partial(method,*args,**kwargs),limiter=limiter)
        guards = service.settings.require_read_constraints and method.__name__ != 'describe_service'
        ref = service.settings.require_query_ref and method.__name__ == 'execute_data_query'
        if guards or ref:
            invoke.__signature__ = guarded_signature(method, read_constraints=guards, query_ref=ref)
        return invoke
    for name in service.tools:
        group = next(group for group,names in GROUPS.items() if name in names)
        aliases, question = SEARCH_HINTS[name]
        prerequisite, boundary = SELECTION_CONDITIONS[name]
        meta = {'data-gateway/toolset': group, 'data-gateway/capability': {'semantics': {
            'search_aliases': aliases, 'applicable_questions': [question],
            'prerequisites': [prerequisite], 'out_of_scope': [boundary]}}}
        if name in OPERATION_ROLES:
            meta['data-gateway/operation-role'] = OPERATION_ROLES[name]
        if name in COMPANIONS:
            meta['data-gateway/companion-tools'] = COMPANIONS[name]
        if name == 'describe_service':
            meta['data-gateway/discovery-entry'] = True
            meta['data-gateway/discovery-role'] = 'source-description/1'
        server.add_tool(bind(getattr(service,name)),annotations=EFFECTS,meta=meta)

    @server.resource('data-gateway://toolsets', mime_type='application/json')
    def toolsets() -> str:
        return json.dumps({'contract_version':1,'provider':service.service_name,'provider_id':service.settings.provider_id,
            'version':'0.1.2','toolsets':[{'id':group,'registration_id':service.settings.provider_id+':'+group,
            'title':GROUP_DESCRIPTIONS[group][0],'description':GROUP_DESCRIPTIONS[group][1],'version':'0.1.2',
            'tools':[{'name':name,'level':'provider_global' if group=='service' else 'business'} for name in names]}
            for group,names in GROUPS.items()]},ensure_ascii=False)

    @server.custom_route('/health',methods=['GET'])
    async def health(request):
        return JSONResponse({'status':'ok','service':'epri-query-mcp','version':'0.1.2'})

    return Authentication(server.streamable_http_app(),token), server

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',required=True,type=Path)
    parser.add_argument('--host',default='127.0.0.1')
    parser.add_argument('--port',type=int,default=18023)
    args=parser.parse_args()
    config=json.loads(args.config.read_text())
    if not config.get('token_file'):parser.error('token_file is required')
    token=Path(config['token_file']).read_text().strip()
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    app,_=create_app(config,token,args.host,args.port)
    import uvicorn
    uvicorn.run(app,host=args.host,port=args.port,access_log=False)

if __name__=='__main__':main()
