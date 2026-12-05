"""Explicit transport bindings. Connection credentials never enter discovery."""
import os

import anyio
from mcp.server.fastmcp.exceptions import ToolError

from .toolset_runtime import import_callable, invoke


def transport_handler(binding, item, connections):
    connection_id, separator, native_name = binding.target.partition('/')
    if not separator or not native_name or connection_id not in connections:
        raise ValueError('Transport target must be a configured connection/native-tool')
    connection = dict(connections[connection_id])
    if connection.get('kind') != binding.kind:
        raise ValueError('Connection transport kind does not match execution binding')
    if connection.get('environment_id') != binding.environment_id:
        raise ValueError('Connection data environment does not match tool binding')
    timeout = connection.get('timeout_seconds', 30)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 300:
        raise ValueError('Connection timeout must be within 0..300 seconds')
    if binding.kind == 'http':
        from urllib.parse import urlsplit
        import json
        import httpx
        from .connection_secrets import lookup, validate_credential_variable
        url=connection.get('base_url','')
        address=urlsplit(url)
        if address.scheme not in {'http','https'} or not address.hostname or address.username or address.password or address.query or address.fragment:
            raise ValueError('API binding needs an explicit HTTP(S) base URL without credentials')
        operation=connection.get('operations',{}).get(native_name)
        if not isinstance(operation,dict) or operation.get('method')!='POST':
            raise ValueError('API operation must explicitly declare a POST JSON endpoint')
        path=operation.get('path','')
        if not path.startswith('/') or path.startswith('//') or '?' in path or '#' in path:
            raise ValueError('API operation requires a fixed relative path')
        endpoint=url.rstrip('/')+path
        header_env=connection.get('headers_env',{})
        if not isinstance(header_env,dict) or any(not isinstance(k,str) or not isinstance(v,str) for k,v in header_env.items()):
            raise ValueError('API headers_env must reference server environment variables')
        for variable in header_env.values():
            validate_credential_variable(variable)
        async def call_api(**arguments):
            from .diagnostics import current_trace,identifier,span
            headers={}
            for name,variable in header_env.items():
                value=lookup(variable)
                if not value:raise ToolError('API connection credential is not configured')
                headers[name]=value
            trace=current_trace()
            for field,suffix in [('task_id','Task-Id'),('run_id','Run-Id'),('trace_id','Trace-Id'),('span_id','Parent-Span-Id')]:
                value=identifier(trace.get(field))
                if value:headers['X-Data-Gateway-'+suffix]=value
            try:
                with anyio.fail_after(timeout):
                    with span('upstream.http') as observation:
                        observation.update(operation=native_name)
                        async with httpx.AsyncClient(trust_env=False,follow_redirects=False,timeout=timeout,headers=headers) as client:
                            async with client.stream('POST',endpoint,json=arguments) as response:
                                if response.status_code<200 or response.status_code>=300:
                                    raise ToolError('API request failed with HTTP status '+str(response.status_code))
                                payload=bytearray()
                                async for chunk in response.aiter_bytes():
                                    payload.extend(chunk)
                                    if len(payload)>4*1024*1024:raise ToolError('API response exceeds the 4MB limit')
                                return json.loads(payload)
            except ToolError:raise
            except (httpx.TimeoutException,TimeoutError):raise ToolError('API execution deadline exceeded') from None
            except (httpx.HTTPError,ValueError):raise ToolError('API connection or JSON response failed') from None
        return call_api
    if binding.kind == 'service_bus':
        adapter = import_callable(connection['adapter'])
        async def call_bus(**arguments):
            with anyio.fail_after(timeout):
                return await invoke(adapter, {'operation': native_name, 'arguments': arguments, 'connection': dict(connection)})
        return call_bus
    url = connection.get('url')
    from urllib.parse import urlsplit
    address = urlsplit(url or '')
    if address.scheme not in {'http', 'https'} or not address.hostname or address.username or address.password or address.fragment:
        raise ValueError('Explicit MCP HTTP URL required without embedded credentials')
    header_env = connection.get('headers_env', {})
    if not isinstance(header_env, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in header_env.items()):
        raise ValueError('headers_env must map header names to environment variable names')
    from .connection_secrets import validate_credential_variable
    for variable in header_env.values():
        validate_credential_variable(variable)

    async def call_mcp(**arguments):
        from .diagnostics import current_trace
        from .mcp_session_pool import POOL
        from .connection_secrets import lookup
        headers = {}
        for name, variable in header_env.items():
            value = lookup(variable)
            if not value:
                raise ToolError('MCP connection credential is not configured')
            headers[name] = value
        trace = dict(current_trace())
        if trace.get('span_id'):
            trace['parent_span_id'] = trace.pop('span_id')
        with anyio.fail_after(timeout):
            return await POOL.invoke(url, headers, timeout, item, native_name, arguments, trace)
    return call_mcp
