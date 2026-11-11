"""Implementations supplied by the grid data team, loaded through the toolset contract."""
import json
import logging
import time
from functools import partial
from typing import Literal
import anyio
from mcp.server.fastmcp.tools import Tool
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from ..contracts import CacheMode, Result, StatisticsQuery, StatisticName, StatisticsResolution
from ..measurement_api import MeasurementRequest
from ..model_scenario import ModelScenario
LOG = logging.getLogger('data_gateway')
ANNOTATIONS = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

from contextvars import ContextVar
from functools import wraps
_current=ContextVar('default_data_tool_context')
def current_context():return _current.get()

def tool_definition(**options):
    def decorate(function):
        function._tool_options=options
        return function
    return decorate

class DefaultToolContext:
    def __init__(self,gateway,published_names=None):
        from ..tool_profiles import publication
        from .facade import provider_context
        self.gateway=provider_context(gateway)
        gateway=self.gateway
        self.tool_profile=publication(gateway)
        availability={}
        for name,declared in self.tool_profile['tool_availability'].items():
            item=dict(declared)
            if item.get('status')=='disabled':
                item['status']=item.pop('configuration_status','unknown')
                item.pop('reason',None)
                if item['status']=='not_configured':item['reason']='required_backend_or_adapter_not_configured'
            availability[name]=item
        self.tool_profile={**self.tool_profile,'tool_availability':availability,
                           'configured_tools':sorted(name for name,item in availability.items() if item['status']=='configured')}

        if published_names is not None:
            self.tool_profile={**self.tool_profile,'published_tools':sorted(published_names),'configured_tools':sorted(set(self.tool_profile['configured_tools']) & set(published_names))}
        self.limiter=anyio.CapacityLimiter(4)
        self.declared_tools={}
        self.contracts=None
    def set_publication(self, targets):
        self.public_names={name:targets[tool.meta['data-gateway/target']] for name,tool in self.declared_tools.items() if tool.meta['data-gateway/target'] in targets}
        self.tool_profile={**self.tool_profile,'published_tools':sorted(self.public_names)}
        self.contracts=None

    async def contract_service(self):
        if self.contracts is None:
            from mcp.types import Tool as MCPTool
            from ..gateway_contracts import GatewayContracts
            tools=[MCPTool(name=t.name,description=t.description,inputSchema=t.parameters,outputSchema=t.fn_metadata.output_schema)
                   for t in self.declared_tools.values() if t.name in self.tool_profile['published_tools']]
            self.contracts=GatewayContracts(tools,self.tool_profile)
        return self.contracts

    async def wrap_response(self, name, arguments, response):
        response = Result.model_validate(response).model_dump(mode='json')
        from ..diagnostics import current_trace
        response['provenance'].update(current_trace())
        guidance = (await self.contract_service()).guidance(name, arguments, response)
        names=getattr(self,'public_names',{})
        def translate(value):
            if isinstance(value,list):return [translate(item) for item in value]
            if isinstance(value,dict):return {key:(names.get(item,item) if key in {'tool','tool_name','name'} and isinstance(item,str) else translate(item)) for key,item in value.items()}
            return value
        response['provenance']['agent_guidance'] = translate(guidance)
        return CallToolResult(content=[TextContent(type='text', text=json.dumps(response, ensure_ascii=False, allow_nan=False))], structuredContent=response, isError=response['status'] == 'error')

    async def execute(self, tool_name, **kwargs):
        start = time.monotonic()
        from ..contracts import ArgumentRejection, result, gap
        from ..measurement import SourceError
        availability = self.tool_profile['tool_availability'].get(tool_name, {})
        if availability.get('status') == 'not_configured':
            return await self.wrap_response(tool_name, kwargs, result('unavailable', gaps=[gap('source_capability_not_configured', '当前数据源未配置此工具所需能力；不能据此判断业务数据不存在。', tool=tool_name, requirement=availability.get('requirement'), configuration_reason=availability.get('reason'), alternatives=availability.get('alternatives', []))], provenance={'source_access': {'status': 'not_attempted'}, 'availability': availability}))
        effective_bounds={}
        try:
            def call():
                from ..time_defaults import resolve_time_arguments
                resolved=resolve_time_arguments(self.gateway,tool_name,kwargs)
                effective_bounds.update({k:resolved[k] for k in ('start_time','end_time') if k in resolved})
                return getattr(self.gateway,tool_name)(**resolved)
            if tool_name in {'query_source_records', 'query_database_series', 'query_object_series'} or any(k in kwargs and kwargs[k] is None for k in ('start_time','end_time')):
                from ..execution_budget import run_with_budget
                response = await run_with_budget(call, self.gateway.limits.max_query_seconds, self.limiter)
            else:
                response = await anyio.to_thread.run_sync(call, limiter=self.limiter)
            response = Result.model_validate(response).model_dump(mode='json')
        except SourceError as exc:
            response = result('error', gaps=[gap(exc.reason, str(exc))])
        except ArgumentRejection as exc:
            response = result('error', gaps=[gap('invalid_arguments', str(exc), **exc.scope)])
        except ValueError as exc:
            response = result('error', gaps=[gap('invalid_arguments', str(exc))])
        except Exception as exc:
            from ..source_errors import SourceError as GatewaySourceError
            # Only this leaked reason is unavailable. Other source_errors stay internal_error.
            if isinstance(exc, GatewaySourceError) and exc.reason == 'binding_unavailable':
                response = result('unavailable', gaps=[gap(exc.reason, str(exc))])
            else:
                response = result('error', gaps=[gap('internal_error', 'Tool execution failed; inspect gateway diagnostics before retrying')])
                LOG.exception('tool=%s request_id=%s failed', tool_name, response['provenance']['request_id'])
        response = Result.model_validate(response).model_dump(mode='json')
        from ..result_assessment import assess
        assess(tool_name,response)
        if effective_bounds:
            response['provenance']['effective_time_bounds']=effective_bounds
        LOG.info('tool=%s request_id=%s status=%s elapsed_ms=%.1f', tool_name, response['provenance']['request_id'], response['status'], (time.monotonic() - start) * 1000)
        return await self.wrap_response(tool_name, kwargs, response)


def bind_implementations(gateway,functions,contract=None,context=None):
    if context is None:
        context=getattr(gateway,'_default_tool_context',None)
        if context is None:
            context=DefaultToolContext(gateway);gateway._default_tool_context=context
    targets={t['execution']['target'] for t in contract['tools']} if contract is not None else None
    result={}
    for function in functions:
        target=function.__module__+':'+function.__name__
        if targets is not None and target not in targets:continue
        def bind(fn):
            @wraps(fn)
            async def invoke(*args,**kwargs):
                token=_current.set(context)
                try:return await fn(*args,**kwargs)
                finally:_current.reset(token)
            return invoke
        method=Tool.from_function(bind(function),**function._tool_options)
        method.meta={**(method.meta or {}),'data-gateway/target':target,'data-gateway/availability':context.tool_profile['tool_availability'].get(method.name,{'status':'unknown','live_data_verified':False})}
        context.declared_tools[method.name]=method;result[target]=method
    return result
