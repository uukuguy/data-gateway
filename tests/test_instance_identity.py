import asyncio
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch
from starlette.testclient import TestClient


class InstanceIdentityTests(unittest.TestCase):
    def test_persistent_distinct_and_concurrent(self):
        from data_gateway.instance_identity import instance_identity
        with tempfile.TemporaryDirectory() as d:
            a=Path(d)/'a';b=Path(d)/'b'
            with patch.dict('os.environ',{'DATA_GATEWAY_STATE_DIR':str(a)},clear=True):
                with ThreadPoolExecutor(max_workers=8) as pool:
                    identities=list(pool.map(lambda _:instance_identity(Path(d)/'fallback'),range(16)))
                self.assertEqual(len({i['instance_id'] for i in identities}),1)
                self.assertEqual(instance_identity(Path(d)/'different-fallback'),identities[0])
            with patch.dict('os.environ',{'DATA_GATEWAY_STATE_DIR':str(b)},clear=True):
                self.assertNotEqual(instance_identity(Path(d)/'fallback')['instance_id'],identities[0]['instance_id'])

    def test_handshake_and_discovery_match_and_version_is_application(self):
        from data_gateway.service import Gateway
        from data_gateway.server import create_server
        with tempfile.TemporaryDirectory() as d, patch.dict('os.environ',{'DATA_GATEWAY_STATE_DIR':d},clear=True):
            p=Path(d)/'config.json';p.write_text(json.dumps({'limits':{'cache_path':None}}))
            server=create_server(Gateway.from_file(p),port=18005)
            with TestClient(server.streamable_http_app()) as c:
                response=c.post('/mcp',headers={'Host':'127.0.0.1:18005','Accept':'application/json, text/event-stream'},json={'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-03-26','capabilities':{},'clientInfo':{'name':'test','version':'1'}}})
                self.assertEqual(response.status_code,200)
                init=response.json()['result']
            identity=init['capabilities']['experimental']['data-gateway/identity']
            self.assertEqual(init['serverInfo']['version'],version('data-gateway'))
            self.assertEqual(init['serverInfo']['name'], 'sgai-grid-data-gateway')
            self.assertEqual(init['serverInfo']['title'], '电网运行数据网关 · ' + identity['instance_name'])
            self.assertEqual(identity['schema_version'],1)
            self.assertEqual(identity['data_source'],{'label':'电科院达梦数据库'})
            self.assertIn('data_environment',identity)
            discovery=asyncio.run(server.call_tool('discover_gateway',{}))
            self.assertEqual(discovery.structuredContent['data']['instance'],identity)

    def test_capstone_v1_source_label_follows_configured_backend(self):
        from data_gateway.contracts import Settings
        from data_gateway.instance_identity import data_source_label
        cases = [
            ({'toolset_sources':[],'data_environment':'historical','data_backend':'database',
              'database':{'driver':'sqlite','origin':'source','source_id':'grid','data_path':'unused.sqlite'}},
             'SQLite 数据库后端'),
            ({'toolset_sources':[],'data_environment':'synthetic','data_backend':'database',
              'database':{'driver':'sqlite','origin':'synthetic','source_id':'syn','data_path':'unused.sqlite'}},
             '合成数据源'),
            ({'toolset_sources':[],'data_environment':'historical','data_backend':'database',
              'database':{'driver':'dameng','origin':'source','source_id':'dm','schemas':['SG'],'credentials_file':'unused.json'}},
             '达梦 数据库后端'),
            ({'toolset_sources':[],'data_environment':'historical','data_backend':'service_bus',
              'measurement':{'mode':'dubbo_diagnostic'}},
             '服务总线后端'),
        ]
        for raw, label in cases:
            with self.subTest(label=label):
                self.assertEqual(data_source_label(Settings(**raw)), {'label': label})

    def test_invalid_persisted_identity_does_not_silently_rotate(self):
        from data_gateway.instance_identity import instance_identity
        with tempfile.TemporaryDirectory() as d, patch.dict('os.environ',{'DATA_GATEWAY_STATE_DIR':d},clear=True):
            (Path(d)/'instance-id.json').write_text('{broken')
            with self.assertRaises(ValueError):instance_identity(Path(d)/'fallback')

    def test_readable_name_matches_workbench_and_rename_preserves_id(self):
        from data_gateway.instance_identity import instance_identity
        from data_gateway.service import Gateway
        from data_gateway.server import create_server
        from data_gateway.task_ui import create_task_app
        with tempfile.TemporaryDirectory() as d, patch.dict('os.environ',{
                'DATA_GATEWAY_STATE_DIR':d,'DATA_GATEWAY_ENVIRONMENT':'local_development',
                'DATA_GATEWAY_OFFLINE':'1'},clear=True):
            p=Path(d)/'config.json';p.write_text(json.dumps({'limits':{'cache_path':None}}))
            server=create_server(Gateway.from_file(p),port=18005)
            identity=asyncio.run(server.call_tool('discover_gateway',{})).structuredContent['data']['instance']
            app=create_task_app(p,'http://127.0.0.1:18005/mcp',Path(d)/'runs',Path(d)/'presets')
            with TestClient(app) as client:config=client.get('/api/config').json()
            self.assertEqual(identity['instance_name'],config['environment']['label'])
            self.assertEqual(identity['instance_name'],'合成验证')
            self.assertEqual(identity['environment'],config['environment'])
            with patch.dict('os.environ',{'DATA_GATEWAY_ENVIRONMENT':'local_integration','DATA_GATEWAY_OFFLINE':'0'}):
                changed=instance_identity()
            self.assertEqual(changed['instance_id'],identity['instance_id'])
            self.assertEqual(changed['instance_name'],'本机联调')

    def test_deployment_labels_are_short_and_consistent(self):
        from data_gateway.instance_identity import deployment_environment
        for environment, label in [('local_development','本机研发'),('local_integration','本机联调'),
                                   ('remote_integration','内网联调'),('offline_install','离线验证'),
                                   ('synthetic_validation','合成验证'),('sanqu_development','三区研发'),
                                   ('sanqu_trial','三区试用')]:
            with self.subTest(environment=environment), patch.dict('os.environ',{'DATA_GATEWAY_ENVIRONMENT':environment},clear=True):
                self.assertEqual(deployment_environment(),{'id':environment,'label':label})
                self.assertEqual(len(label),4)


def test_running_release_identity_is_frozen_until_server_restarts(tmp_path, monkeypatch):
    from data_gateway import instance_identity
    from data_gateway.service import Gateway
    from data_gateway.server import create_server

    prefix = tmp_path / '.venv'
    monkeypatch.setattr(instance_identity, '__file__', str(prefix / 'site-packages/data_gateway/instance_identity.py'))
    monkeypatch.setattr(instance_identity.sys, 'prefix', str(prefix))
    monkeypatch.setenv('DATA_GATEWAY_STATE_DIR', str(tmp_path / 'state'))
    config = tmp_path / 'config.json'
    config.write_text('{}')
    manifest = tmp_path / 'release.json'

    def start():
        return create_server(Gateway.from_file(config))

    def initialize(client):
        response = client.post('/mcp', headers={'Host': 'localhost:8000', 'Accept': 'application/json, text/event-stream'},
            json={'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
                'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'release-test', 'version': '1'}}})
        result = response.json()['result']
        capabilities = result['capabilities']['experimental']
        return (result['serverInfo']['version'], capabilities['data-gateway/identity'],
                capabilities['data-gateway/progressive-discovery']['publication_revision'])

    def fresh_handshake():
        with TestClient(start().streamable_http_app()) as client:
            return initialize(client)

    manifest.write_text(json.dumps({'source_sha256': 'a' * 64}))
    with TestClient(start().streamable_http_app()) as client:
        version_a, identity_a, catalog_a = initialize(client)
        assert identity_a['source_sha256'] == 'a' * 64
        manifest.write_text(json.dumps({'source_sha256': 'b' * 64}))
        assert initialize(client)[1]['source_sha256'] == 'a' * 64
    version_b, identity_b, catalog_b = fresh_handshake()
    assert version_a == version_b
    assert catalog_a == catalog_b
    assert identity_a['instance_id'] == identity_b['instance_id']
    assert identity_b['source_sha256'] == 'b' * 64
    manifest.write_text(json.dumps({'source_sha256': 'A' * 64}))
    assert 'source_sha256' not in fresh_handshake()[1]
    manifest.unlink()
    assert 'source_sha256' not in fresh_handshake()[1]
