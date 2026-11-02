"""Explicit native MCP read bindings for an already initialized, owned session.

Session establishment/credentials belong to the deployment adapter. This module
never inherits gateway tokens, discovers databases, or publishes upstream tools.
"""
from dataclasses import dataclass
from collections.abc import Callable
from datetime import timedelta
import hashlib
import inspect
import json
import math

import anyio
from jsonschema import Draft202012Validator
from referencing import Registry
from mcp.shared.exceptions import McpError
from .contracts import Result, gap, result
from .diagnostics import current_trace, identifier, span
from .execution_budget import checkpoint, remaining_timeout
from .measurement import SourceError


def tool_schema_fingerprint(tool):
    payload = {'input':tool.inputSchema,'output':tool.outputSchema}
    return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True)
class MCPReadBinding:
    operation: str
    native_tool: str
    schema_fingerprint: str
    input_mapper: Callable
    output_mapper: Callable
    read_only_reviewed: bool = False

    def __post_init__(self):
        if not identifier(self.operation) or not identifier(self.native_tool):
            raise ValueError('Explicit operation and native tool identifiers are required')
        if not isinstance(self.schema_fingerprint,str) or not self.schema_fingerprint:
            raise ValueError('A reviewed native schema fingerprint is required')
        if not callable(self.input_mapper) or not callable(self.output_mapper):
            raise ValueError('Explicit business argument and response mappers are required')
        if any(inspect.iscoroutinefunction(mapper) or inspect.iscoroutinefunction(getattr(mapper,'__call__',None)) for mapper in (self.input_mapper,self.output_mapper)):
            raise ValueError('Business mappers must be synchronous, bounded, local transformations')
        if not isinstance(self.read_only_reviewed,bool):
            raise ValueError('Read-only review must be a boolean')


class MCPProviderAdapter:
    def __init__(self, session, bindings, tools, timeout):
        self._session = session
        self._bindings = dict(bindings)
        self._tools = tools
        self._timeout = timeout
        self._valid = True

    @classmethod
    async def bind(cls, session, bindings, *, timeout=30):
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError('Positive finite native timeout required')
        selected = {}
        for binding in bindings:
            if not isinstance(binding,MCPReadBinding) or binding.operation in selected:
                raise ValueError('Each operation needs one explicit MCPReadBinding')
            selected[binding.operation] = binding
        tools = {}; cursor = None; seen = set()
        try:
            with anyio.fail_after(remaining_timeout(timeout)):
                for _ in range(32):
                    listing = await session.list_tools(cursor=cursor)
                    for tool in listing.tools:
                        if tool.name in tools or len(tools) >= 2048:
                            raise SourceError('provider_catalog_invalid','Native tool catalog is ambiguous or exceeds the binding limit')
                        tools[tool.name] = tool.model_copy(deep=True)
                    cursor = listing.nextCursor
                    if not cursor:
                        break
                    if cursor in seen:
                        raise SourceError('provider_catalog_invalid','Native tool catalog repeats a cursor')
                    seen.add(cursor)
                else:
                    raise SourceError('provider_catalog_invalid','Native tool catalog exceeds the page limit')
        except TimeoutError:
            raise SourceError('query_timeout','Native tool discovery exceeded the request budget') from None
        except (McpError,OSError,anyio.ClosedResourceError,anyio.BrokenResourceError):
            raise SourceError('source_connection_error','Native MCP discovery failed; inspect connection diagnostics') from None
        for binding in selected.values():
            tool = tools.get(binding.native_tool)
            if tool is None or tool_schema_fingerprint(tool) != binding.schema_fingerprint:
                raise SourceError('provider_contract_mismatch','Reviewed native tool schema is not present; no operation was bound')
            if not binding.read_only_reviewed and not (tool.annotations and tool.annotations.readOnlyHint):
                raise SourceError('provider_read_only_not_confirmed','Native operation requires explicit read-only review')
            try:
                Draft202012Validator.check_schema(tool.inputSchema)
            except Exception:
                raise SourceError('provider_contract_mismatch','Native input schema is invalid') from None
        return cls(session, selected, tools, timeout)

    def invalidate(self):
        """Owner must invalidate on tool-list change, reconnect or changed review."""
        self._valid = False

    def operations(self):
        def handler(binding):
            async def invoke(**arguments):
                return await self._call(binding, arguments)
            return invoke
        return {name:handler(binding) for name,binding in self._bindings.items()}

    async def _call(self, binding, arguments):
        checkpoint()
        if not self._valid:
            raise SourceError('provider_binding_invalidated','Native binding changed; rediscover and review before calling again')
        try:
            native_arguments = binding.input_mapper(arguments)
            if not isinstance(native_arguments,dict):
                raise ValueError('Native arguments must be an object')
            # Empty registry prevents resolving schemas via external network access.
            Draft202012Validator(self._tools[binding.native_tool].inputSchema,registry=Registry()).validate(native_arguments)
        except Exception:
            raise SourceError('provider_argument_contract_mismatch','Business arguments do not match the reviewed native operation') from None
        with span('upstream.mcp') as details:
            details.update(native_tool=binding.native_tool,schema_fingerprint=binding.schema_fingerprint)
            trace = current_trace()
            metadata = {k:trace[k] for k in ('task_id','run_id','trace_id') if identifier(trace.get(k))}
            if identifier(trace.get('span_id')):
                metadata['parent_span_id'] = trace['span_id']
            try:
                seconds = remaining_timeout(self._timeout)
                with anyio.fail_after(seconds):
                    native = await self._session.call_tool(binding.native_tool,native_arguments,
                        read_timeout_seconds=timedelta(seconds=seconds),meta={'gateway/diagnostics':metadata})
            except TimeoutError:
                raise SourceError('query_timeout','Native MCP request exceeded its time budget') from None
            except (OSError,anyio.ClosedResourceError,anyio.BrokenResourceError):
                raise SourceError('source_connection_error','Native MCP connection failed') from None
            except McpError as exc:
                reason = 'source_connection_error' if exc.error.code == -32000 else 'upstream_protocol_error'
                raise SourceError(reason,'Native MCP protocol request failed') from None
            checkpoint()
            if not self._valid:
                raise SourceError('provider_binding_invalidated','Native tools changed during the call; result was not accepted')
            if native.isError:
                response = result('error',gaps=[gap('upstream_tool_error','Native MCP tool returned an execution error; this is not evidence of missing data')])
            else:
                try:
                    response = Result.model_validate(binding.output_mapper(native)).model_dump(mode='json')
                except Exception:
                    raise SourceError('provider_response_contract_mismatch','Native result could not be mapped to the gateway result contract') from None
            checkpoint()
            details['result_status'] = response['status']
            response['provenance']['upstream'] = {'channel':'mcp','tool':binding.native_tool,
                'schema_fingerprint':binding.schema_fingerprint,'schema_verified_at':'binding_creation'}
            return response
