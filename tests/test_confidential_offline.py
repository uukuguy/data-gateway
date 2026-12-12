import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('fixture_builder', ROOT / 'scripts/build_agent_fixture.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

class OfflineFixtureTests(unittest.TestCase):
    def test_oracle_and_conflict(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = builder.build(root)
            self.assertIn('oracle', manifest)
            points = json.loads((root / 'national.json').read_text())
            current = [p for p in points if p['time'].startswith('2026')]
            self.assertEqual(manifest['oracle']['count'], len(current))
            self.assertEqual(manifest['oracle']['max'], max(p['value'] for p in current))
            conflict = json.loads((root / 'conflict.json').read_text())
            self.assertEqual(conflict[0]['time'], conflict[-1]['time'])
            self.assertNotEqual(conflict[0]['value'], conflict[-1]['value'])

class OfflineMCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_discovery_statistics_and_cache(self):
        import sys
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        params = StdioServerParameters(command=sys.executable,
            args=[str(ROOT / 'scripts/serve_offline.py'), '--delay-ms', '100'],
            env={'DATA_GATEWAY_CONFIG': '/must-not-open-real-config'})
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                listing = await session.list_tools()
                self.assertIn('get_operation_statistics', {t.name for t in listing.tools})
                found = await session.call_tool('find_operation_data', {'query': '合成'})
                self.assertFalse(found.isError)
                self.assertTrue(found.structuredContent['data'])
                query = {'queries': [{'data_ref': 'sim.national.load',
                    'start_time': '2026-06-01T00:00:00+08:00',
                    'end_time': '2026-09-01T00:00:00+08:00', 'statistics': ['max', 'count']}]}
                import time
                started = time.monotonic()
                first = await session.call_tool('get_operation_statistics', query)
                self.assertGreaterEqual(time.monotonic() - started, .1)
                self.assertFalse(first.isError)
                result = first.structuredContent['data'][0]['result']
                self.assertEqual(result['data']['max']['value'], 11440)
                cached = await session.call_tool('get_operation_statistics', query)
                self.assertTrue(cached.structuredContent['data'][0]['result']['provenance']['served_from_cache'])

class OfflineBoundaryTests(unittest.TestCase):
    def test_connected_loopback_tcp_sendmsg_preserves_datagram_denial(self):
        import subprocess
        import sys
        code = """
import socket, sys
sys.path.insert(0, 'scripts')
from serve_offline import deny_external_connections
if not hasattr(socket.socket, 'sendmsg'):
    raise SystemExit(0)
with socket.socket() as listener, socket.socket() as client, socket.socket(type=socket.SOCK_DGRAM) as udp:
    listener.bind(('127.0.0.1', 0)); listener.listen()
    client.connect(listener.getsockname())
    connection, _ = listener.accept()
    udp.connect(('127.0.0.1', 9))
    deny_external_connections()
    with connection:
        connection.sendmsg([b'synthetic-', b'response'])
        assert client.recv(1024) == b'synthetic-response'
    for action in [lambda: udp.sendmsg([b'denied']),
                   lambda: udp.sendto(b'denied', ('127.0.0.1', 9)),
                   lambda: socket.socket().connect(('127.0.0.1', 9))]:
        try: action()
        except PermissionError: pass
        else: raise AssertionError('offline restriction bypassed')
"""
        result = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_denies_external_dns_and_connect(self):
        import subprocess
        import sys
        code = """
import sys, socket
sys.path.insert(0, 'scripts')
from serve_offline import deny_external_connections
deny_external_connections()
for action in [lambda: socket.getaddrinfo('example.com',443), lambda: socket.socket().connect(('192.0.2.1',443))]:
    try: action()
    except PermissionError: pass
    else: raise AssertionError('external access allowed')
"""
        run = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_pair_preserves_auth_and_disables_analysis(self):
        import os
        import socket
        import subprocess
        import sys
        import time
        import httpx
        with socket.socket() as a, socket.socket() as b:
            a.bind(('127.0.0.1', 0)); b.bind(('127.0.0.1', 0))
            port, ui = a.getsockname()[1], b.getsockname()[1]
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / 'new-state'
            process = subprocess.Popen([sys.executable, str(ROOT / 'scripts/serve_offline.py'),
                '--state', str(state), '--port', str(port), '--workbench-port', str(ui), '--fixture', 'database', '--profile', 'small'],
                env={**os.environ, 'DATA_GATEWAY_TOKEN': 'synthetic-test-token', 'DEEPSEEK_API_KEY': 'must-be-cleared'},
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            try:
                with httpx.Client(trust_env=False, timeout=2) as client:
                    for _ in range(300):
                        try:
                            config = client.get(f'http://127.0.0.1:{ui}/api/config')
                            if config.status_code == 200 and client.get(f'http://127.0.0.1:{port}/health').status_code == 200:
                                break
                        except httpx.HTTPError:
                            pass
                        if process.poll() is not None:
                            self.fail('Offline pair exited: ' + process.stderr.read().decode(errors='replace'))
                        time.sleep(.1)
                    else:
                        logs = [p.read_text(errors='replace') for p in state.glob('*.log')]
                        self.fail('Offline pair did not start: ' + '\n'.join(logs))
                    self.assertFalse(config.json()['configured'])
                    self.assertEqual(config.json()['origin'], 'synthetic')
                    denied = client.post(f'http://127.0.0.1:{ui}/api/runs', json={})
                    self.assertEqual(denied.status_code, 403)
                    self.assertEqual(client.post(f'http://127.0.0.1:{port}/mcp').status_code, 401)
                    connection = json.loads((state / 'connection.json').read_text())
                    self.assertEqual(connection['headers']['Authorization'], 'Bearer synthetic-test-token')
                    discovery = client.post(f'http://127.0.0.1:{ui}/api/mcp/discover', json={})
                    self.assertEqual(discovery.status_code, 200, discovery.text)
            finally:
                process.terminate()
                process.communicate(timeout=20)

class OfflineDatabaseMCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_database_mcp_sql_pagination_and_cache(self):
        import sys
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        params = StdioServerParameters(command=sys.executable, args=[str(ROOT / 'scripts/serve_offline.py'), '--fixture', 'database', '--profile', 'small'])
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                discovered = await session.call_tool('discover_data_capabilities', {})
                self.assertFalse(discovered.isError)
                pages = []
                for offset in (0, 2):
                    page = await session.call_tool('execute_readonly_sql', {'sql': f'SELECT ID FROM o ORDER BY ID LIMIT 2 OFFSET {offset}', 'tables': {'o': 'main.OBJECTS'}})
                    self.assertFalse(page.isError, page.structuredContent)
                    pages.extend(page.structuredContent['data']['rows'])
                self.assertEqual(pages, [['SYN000'], ['SYN001'], ['SYN002']])
                # Database statistics belong to the database provider; the bus
                # provider must not regain a hidden database fallback.
                query = {'mapping': 'synthetic.power', 'object_id': 'SYN000',
                         'measurement_id': 'P', 'source_id': 'synthetic.complete',
                         'start_time': '2026-01-01T00:00:00+08:00',
                         'end_time': '2026-01-03T00:00:00+08:00', 'statistics': ['count']}
                first = await session.call_tool('query_database_series', query)
                self.assertFalse(first.isError, first.structuredContent)
                self.assertEqual(first.structuredContent['data'][0]['result']['data']['count'], 192)
                cached = await session.call_tool('query_database_series', query)
                self.assertTrue(cached.structuredContent['data'][0]['result']['provenance']['served_from_cache'])

class OfflineRegressionTests(unittest.TestCase):
    def test_series_self_asserted_hash_cannot_authorize_changed_values(self):
        import sys
        sys.path.insert(0, str(ROOT / 'scripts'))
        from serve_offline import validate_fixture
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            builder.build(root)
            (root / 'national.json').write_text('[{"value":999}]')
            manifest = json.loads((root / 'manifest.json').read_text())
            import hashlib
            manifest['files']['national.json']['sha256'] = hashlib.sha256((root / 'national.json').read_bytes()).hexdigest()
            (root / 'manifest.json').write_text(json.dumps(manifest))
            with self.assertRaises(ValueError):
                validate_fixture(root)

    def test_standalone_http_generates_auth(self):
        import os
        import socket
        import subprocess
        import sys
        import time
        import httpx
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / 'state'
            env = dict(os.environ)
            env.pop('DATA_GATEWAY_TOKEN', None)
            process = subprocess.Popen([sys.executable, str(ROOT / 'scripts/serve_offline.py'), '--transport', 'streamable-http', '--state', str(state), '--port', str(port)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            try:
                with httpx.Client(trust_env=False, timeout=1) as client:
                    for _ in range(300):
                        try:
                            if client.get(f'http://127.0.0.1:{port}/health').status_code == 200:
                                break
                        except httpx.HTTPError:
                            pass
                        if process.poll() is not None:
                            self.fail('Standalone HTTP exited: ' + process.stderr.read().decode(errors='replace'))
                        time.sleep(.1)
                    else:
                        self.fail('Standalone HTTP startup failed')
                    self.assertEqual(client.post(f'http://127.0.0.1:{port}/mcp').status_code, 401)
                    self.assertTrue(json.loads((state / 'connection.json').read_text())['headers']['Authorization'].startswith('Bearer '))
                    document=json.loads((state / 'connection.json').read_text())
                    self.assertEqual(set(document),{'transport','url','headers'})
                    self.assertEqual(document['transport'],'streamable-http')
                    self.assertEqual((state / 'connection.json').stat().st_mode & 0o777,0o600)
            finally:
                process.terminate()
                process.communicate(timeout=15)

    def test_legacy_launchers_require_explicit_real_source_opt_in(self):
        import subprocess
        import sys
        for script, args in [('serve_network.py', ['--config', '/nonexistent-confidential-test']), ('integration_gateway.py', ['--backend', 'sqlite', '--release', '/nonexistent-confidential-test'])]:
            run = subprocess.run([sys.executable, str(ROOT / 'scripts' / script), *args], capture_output=True, text=True)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn('--allow-real-source', run.stderr)
