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
from .service import CatalogService

GROUPS = {'directory_objects': ['discover_business_objects', 'find_business_objects', 'get_business_object', 'find_related_objects'], 'directory_regions': ['discover_region_scopes', 'resolve_region_scope', 'get_region_members'], 'directory_metrics': ['list_object_metrics'], 'directory_schema': ['search_data_catalog', 'describe_data_table'], 'service': ['describe_service']}
GROUP_DESCRIPTIONS = {'directory_objects': ('对象目录', '发现、检索和查看业务对象及其关联关系。'), 'directory_regions': ('区域范围', '发现和解析区域范围，查看区域成员。'), 'directory_metrics': ('对象指标', '查看业务对象可用的指标。'), 'directory_schema': ('数据表与字段目录', '搜索数据表并查看表及字段说明。'), 'service': ('服务说明', '了解服务来源、能力及使用边界。')}
OPERATION_ROLES = {
    'search_data_catalog': 'table-search/1',
    'describe_data_table': 'table-description/1',
    'discover_business_objects': 'object-types/1',
    'find_business_objects': 'object-search/1',
    'get_business_object': 'object-description/1',
    'find_related_objects': 'object-relations/1',
    'list_object_metrics': 'object-metrics/1',
    'discover_region_scopes': 'region-scopes/1',
    'resolve_region_scope': 'region-resolution/1',
    'get_region_members': 'region-members/1',
}
COMPANIONS = {
    'describe_service': ['discover_business_objects', 'discover_region_scopes', 'search_data_catalog'],
    'discover_business_objects': ['find_business_objects'],
    'find_business_objects': ['get_business_object', 'find_related_objects', 'list_object_metrics'],
    'discover_region_scopes': ['resolve_region_scope'],
    'resolve_region_scope': ['get_region_members'],
    'search_data_catalog': ['describe_data_table'],
}
SEARCH_HINTS = {
    'describe_service': (['目录来源', '目录服务', '数据环境'], '核对对象目录的来源身份、环境和读取限制'),
    'discover_business_objects': (['对象类型', '对象目录', '可用对象类别'], '有哪些可查询的业务对象类型'),
    'find_business_objects': (['查找业务对象', '按名称查找', '按编号检索'], '如何按名称或编号查找业务对象'),
    'get_business_object': (['对象详情', '对象属性', '对象引用'], '查看指定业务对象的详细属性'),
    'find_related_objects': (['对象关联关系', '关联对象', '关系检索'], '查看对象关联关系，查找关联的业务对象'),
    'discover_region_scopes': (['区域范围', '区域分类', '可用区域'], '有哪些可用的区域范围'),
    'resolve_region_scope': (['解析区域名称', '区域标识', '范围解析'], '把区域名称解析为可用的区域范围'),
    'get_region_members': (['查询区域成员', '区域成员清单', '电网层级'], '查询区域成员，按当前电网层级列出成员'),
    'list_object_metrics': (['指标定义', '指标单位', '对象指标', '量测编码'], '按对象查指标定义和单位，保留来源编码'),
    'search_data_catalog': (['目录表名', '可读表', '数据目录'], '按表名检索目录服务的可读表'),
    'describe_data_table': (['目录字段', '目录表结构'], '查看目录服务中指定表的字段定义'),
}
SELECTION_CONDITIONS = {
    'describe_service': ('核对目标服务、来源和环境。后续调用逐次传入本服务的 read_constraints，缺失或不符时停止。', '声明不能证明数据新鲜度、覆盖或跨服务快照一致。'),
    'discover_business_objects': ('先核对目录服务的来源和环境。按已声明的对象类型和关系继续检索。', '目录映射不代表量测可用或模型就绪。'),
    'find_business_objects': ('使用已发现的对象类型。按名称、编号或关键词检索，按 next_offset 续页。', '同名对象或未读完的候选不能直接选第一项。'),
    'get_business_object': ('使用本来源已确认的 object_ref，保留来源、对象类型和编号。', '仅提供目录属性与直接关系，不返回量测记录。'),
    'find_related_objects': ('使用准确的 object_ref、来源类型和已声明关系，查找指向该对象的记录。', '目录关联不能证明实际电气拓扑或当前运行状态。'),
    'discover_region_scopes': ('先核对来源，查明可用的区域范围及解析规则。', '可选范围不代表已取得成员或量测。'),
    'resolve_region_scope': ('使用已公布的区域范围或名称。遇到歧义先确认范围。', '名称解析不代表成员清单或历史归属。'),
    'get_region_members': ('使用已确认范围。续页时把首屏 scope_ref 传给 expected_scope_ref，变化后从第一页重查。', '只反映当前层级，不证明历史归属、电气连接或量测覆盖。'),
    'list_object_metrics': ('使用已确认的 object_ref。核对来源编码和单位，保留同名指标的区别。', '定义存在不能证明指定时间窗有记录，也不能推断倍率或可加性。'),
    'search_data_catalog': ('先核对目录来源，按表名检索，取数前确认表可读。', '仅检索表目录，不能据此确认字段含义或数据覆盖。'),
    'describe_data_table': ('使用目录返回的完整表引用，跨服务使用前重新核对来源和字段。', '目录结构不保证另一查询服务具有相同的授权和结构。'),
}
EFFECTS = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

def create_app(config, token, host='127.0.0.1', port=8000):
    service = CatalogService(config)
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
        if service.settings.require_read_constraints and method.__name__ != 'describe_service':
            invoke.__signature__ = guarded_signature(method)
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
        return JSONResponse({'status':'ok','service':'epri-catalog-mcp','version':'0.1.2'})

    return Authentication(server.streamable_http_app(),token), server

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',required=True,type=Path)
    parser.add_argument('--host',default='127.0.0.1')
    parser.add_argument('--port',type=int,default=18021)
    args=parser.parse_args()
    config=json.loads(args.config.read_text())
    if not config.get('token_file'):parser.error('token_file is required')
    token=Path(config['token_file']).read_text().strip()
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    app,_=create_app(config,token,args.host,args.port)
    import uvicorn
    uvicorn.run(app,host=args.host,port=args.port,access_log=False)

if __name__=='__main__':main()
