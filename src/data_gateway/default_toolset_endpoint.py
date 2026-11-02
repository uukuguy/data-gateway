"""Serve one installed toolset through MCP and HTTP without a second contract.

The process loads the installed local registration and exposes those same tools.
A gateway then imports an extension contract that points at this process.
"""
import hmac

from mcp.server.fastmcp import FastMCP
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from .server import RegisteredToolManager
from .service import Gateway
from .toolset_runtime import ToolsetRuntime


class EndpointAuthentication:
    def __init__(self, app, token):
        self.app = app
        self.token = token

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http' and scope['path'] != '/health' and self.token:
            header = dict(scope.get('headers', [])).get(b'authorization', b'')
            if not hmac.compare_digest(header, ('Bearer ' + self.token).encode()):
                await JSONResponse({'error': 'unauthorized'}, 401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def runtime_from_config(config_path):
    return ToolsetRuntime(Gateway.from_file(config_path))


def create_mcp(config_path, host='127.0.0.1', port=18009):
    runtime = runtime_from_config(config_path)
    server = FastMCP(
        '安装工具集提供方', host=host, port=port, stateless_http=True, json_response=True,
        instructions='本进程提供一份已安装工具集的原始操作。网关用同一份契约注册后调用。')
    server._tool_manager = RegisteredToolManager(server._tool_manager, runtime)
    return server


def create_http(config_path):
    runtime = runtime_from_config(config_path)

    async def health(request):
        return JSONResponse({'status': 'ok', 'service': 'default-toolset-endpoint'})

    def endpoint(name):
        async def call(request):
            try:
                arguments = await request.json()
            except Exception:
                return JSONResponse({'error': 'invalid_arguments'}, 400)
            if not isinstance(arguments, dict):
                return JSONResponse({'error': 'invalid_arguments'}, 400)
            try:
                result = await runtime.call(name, arguments)
            except Exception:
                return JSONResponse({'error': 'tool_failed'}, 400)
            if not isinstance(result.structuredContent, dict):
                return JSONResponse({'error': 'tool_failed'}, 400)
            return JSONResponse(result.structuredContent)
        return call

    routes = [Route('/health', health)]
    routes.extend(Route('/api/' + name, endpoint(name), methods=['POST']) for name in sorted(runtime.published))
    return Starlette(routes=routes)
