import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.applications import Starlette
from starlette.testclient import TestClient

from data_gateway.http_middleware import BearerMiddleware
from data_gateway.instance_context import InstanceContext
from data_gateway.mcp_session_pool import MCPSessionPool, _Lane
from data_gateway.service import Gateway
from data_gateway.task_ui import create_task_app
from data_gateway.toolset_runtime import RegisteredTool
from data_gateway.toolset_registry import ExecutionBinding, ToolDefinition


class P2ArchitectureTests(unittest.TestCase):
    def test_instance_context_explicit_methods(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = Path(directory) / 'gateway.json'
            cfg.write_text(json.dumps({'limits': {'cache_path': None}}))
            ctx = InstanceContext.from_file(cfg)
            ctx._default_tool_context = object()
            ctx._grid_facade = object()
            ctx.reset_tool_contexts()
            self.assertNotIn('_default_tool_context', ctx.__dict__)
            self.assertNotIn('_grid_facade', ctx.__dict__)
            ctx.set_access_policy(provider_source_access_allowed=lambda p: True, published_tool_names=lambda: {'a'})
            self.assertTrue(ctx._provider_source_access_allowed('x'))
            self.assertEqual(ctx._published_tool_names(), {'a'})

    def test_registered_tool_caches_jsonschema_validators(self):
        schema = {'type': 'object', 'properties': {'x': {'type': 'integer'}}, 'required': ['x'], 'additionalProperties': False}
        out = {'type': 'object', 'properties': {'status': {'type': 'string'}}}
        defn = ToolDefinition(
            tool_id='t', name='t', toolset_id='ts', description='d',
            input_schema=schema, output_schema=out,
            execution=ExecutionBinding(kind='local', target='m:f', environment_id=None),
            environment_required=False,
        )
        tool = RegisteredTool(definition=defn, handler=lambda **kw: kw)
        v1 = tool.input_validator()
        v2 = tool.input_validator()
        self.assertIs(v1, v2)
        self.assertIs(tool.output_validator(), tool.output_validator())
        v1.validate({'x': 1})
        from jsonschema.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            v1.validate({'x': 'bad'})

    def test_bearer_middleware_caches_grants_by_file_stat_and_reloads_on_change(self):
        with tempfile.TemporaryDirectory() as directory:
            access_file = Path(directory) / 'access.json'
            access_file.write_text(json.dumps({'tok-a': {'providers': ['p1']}}))
            app = Starlette(routes=[Route('/mcp', lambda request: PlainTextResponse('ok'))])
            with patch.dict(os.environ, {'DATA_GATEWAY_ACCESS_FILE': str(access_file)}):
                mw = BearerMiddleware(app, 'root-token', 'mgmt-token')
                with patch('data_gateway.http_middleware.load_grants', wraps=__import__('data_gateway.provider_access', fromlist=['load_grants']).load_grants) as spy:
                    with TestClient(mw) as client:
                        self.assertEqual(client.get('/mcp', headers={'Authorization': 'Bearer tok-a'}).status_code, 200)
                        self.assertEqual(client.get('/mcp', headers={'Authorization': 'Bearer tok-a'}).status_code, 200)
                        self.assertEqual(spy.call_count, 0)
                        access_file.write_text(json.dumps({'tok-b': {'providers': ['p2']}}))
                        st = access_file.stat()
                        os.utime(access_file, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
                        self.assertEqual(client.get('/mcp', headers={'Authorization': 'Bearer tok-a'}).status_code, 401)
                        self.assertEqual(client.get('/mcp', headers={'Authorization': 'Bearer tok-b'}).status_code, 200)
                        self.assertEqual(spy.call_count, 1)
                        access_file.unlink()
                        self.assertEqual(client.get('/mcp', headers={'Authorization': 'Bearer tok-b'}).status_code, 503)

    def test_mcp_session_pool_evicts_idle_lanes_and_closes_cleanly(self):
        async def run():
            pool = MCPSessionPool(max_lanes=2, idle_ttl=60.0)
            fake_lanes = []
            clock = {'now': 100.0}

            class FakeLane:
                def __init__(self, url, headers, timeout, catalog_ttl=0.0):
                    self.url = url
                    self.last_used = clock['now']
                    self._inflight = 0
                    self.closed = False
                    self._task = type('T', (), {'done': lambda s: False})()
                    fake_lanes.append(self)

                async def request(self, *args):
                    return {'ok': self.url}

                async def close(self):
                    self.closed = True

            with patch('data_gateway.mcp_session_pool._Lane', FakeLane), \
                 patch('data_gateway.mcp_session_pool.time.monotonic', side_effect=lambda: clock['now']):
                await pool.invoke('http://127.0.0.1:9001/mcp', {}, 10, {}, 't', {}, {})
                clock['now'] = 110.0
                await pool.invoke('http://127.0.0.1:9002/mcp', {}, 10, {}, 't', {}, {})
                clock['now'] = 120.0
                from mcp.server.fastmcp.exceptions import ToolError
                for lane in fake_lanes:
                    lane._inflight = 1
                with self.assertRaisesRegex(ToolError, 'at capacity'):
                    await pool.invoke('http://127.0.0.1:9003/mcp', {}, 10, {}, 't', {}, {})
                self.assertEqual(len(fake_lanes), 2)
                for lane in fake_lanes:
                    lane._inflight = 0
                # Adding 3rd lane hits max_lanes=2 and evicts least-recently-used (9001)
                await pool.invoke('http://127.0.0.1:9003/mcp', {}, 10, {}, 't', {}, {})
                self.assertTrue(fake_lanes[0].closed)
                self.assertFalse(fake_lanes[1].closed)
                self.assertEqual(len(pool._lanes), 2)
                # Advancing past idle_ttl evicts idle lane 9002 (used at 110.0) and keeps 9003 (used at 120.0)
                clock['now'] = 175.0
                await pool.invoke('http://127.0.0.1:9003/mcp', {}, 10, {}, 't', {}, {})
                self.assertTrue(fake_lanes[1].closed)
                self.assertFalse(fake_lanes[2].closed)
                self.assertEqual(len(pool._lanes), 1)
                await pool.aclose()
                self.assertTrue(fake_lanes[2].closed)
                self.assertEqual(len(pool._lanes), 0)

        asyncio.run(run())

    def test_workbench_adds_defensive_security_headers(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)
            app = create_task_app(root / 'examples/synthetic/gateway.json', None, p / 'runs', p / 'presets')
            with TestClient(app) as client:
                res = client.get('/')
                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.headers.get('x-content-type-options'), 'nosniff')
                self.assertEqual(res.headers.get('x-frame-options'), 'DENY')
                self.assertEqual(res.headers.get('referrer-policy'), 'no-referrer')
                self.assertIn("default-src 'self'", res.headers.get('content-security-policy', ''))
