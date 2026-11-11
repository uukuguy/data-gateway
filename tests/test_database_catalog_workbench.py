import json
import os
import re
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.testclient import TestClient

from data_gateway.task_ui import create_task_app

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY_LINK = "current.id==='grid-default'?'/database-catalog':'/bus-catalog?provider='+encodeURIComponent(current.id)"


class DatabaseCatalogPageTests(unittest.TestCase):
    def test_page_lists_bindings_and_catalog_tools(self):
        text = (ROOT / 'src/data_gateway/assets/database-catalog.html').read_text()
        self.assertIn('数据库目录', text)
        self.assertIn('数据表目录', text)
        self.assertIn('业务对象名录', text)
        self.assertIn('search_data_catalog', text)
        self.assertIn('describe_data_table', text)
        self.assertIn('find_business_objects', text)
        self.assertIn('get_business_object', text)
        self.assertNotIn('query_source_records', text)
        self.assertNotIn('目录维护', text)
        self.assertIn('2026年夏季窗口', text)
        nav = (ROOT / 'src/data_gateway/assets/workbench.html').read_text().split('</aside>')[0]
        self.assertIn('数据库目录', nav)
        self.assertLess(nav.index('服务总线目录'), nav.index('数据库目录'))
        self.assertIn('data-binding="dameng"', text)
        self.assertIn('data-binding="sqlite"', text)
        self.assertIn('data-binding="synthetic"', text)
        self.assertIn('data-kind="tables"', text)
        self.assertIn('data-kind="objects"', text)
        self.assertIn('id="record-detail"', text)
        self.assertIn('id="binding-summary"', text)
        self.assertIn('id="catalog-message"', text)
        self.assertIn('总数未知', text)
        self.assertIn('没有匹配记录', text)
        self.assertIn('limit: 50', text)
        self.assertIn("origin==='synthetic'", text)
        self.assertIn('SYN_扩展表', text)
        self.assertIn('分钟值由15分钟信号零阶保持', text)

    def test_page_script_parses(self):
        text = (ROOT / 'src/data_gateway/assets/database-catalog.html').read_text()
        js = re.search(r'<script>(.*?)</script>', text, re.S)[1]
        result = subprocess.run(['node', '--check', '-'], input=js, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_catalog_route_bindings_and_home_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / 'state'
            with patch.dict(os.environ, {'DATA_GATEWAY_STATE_DIR': str(state)}):
                app = create_task_app(ROOT / 'examples/synthetic/gateway.json', None, root / 'runs', root / 'presets')
                with TestClient(app) as client:
                    page = client.get('/database-catalog')
                    self.assertEqual(page.status_code, 200)
                    self.assertIn('aria-current="page" href="/database-catalog"', page.text)
                    home = client.get('/').text
                    self.assertIn('summary-directory-link', home)
                    self.assertIn(DIRECTORY_LINK, home)
                    listed = client.get('/api/database-bindings')
                    self.assertEqual(listed.status_code, 200)
                    body = listed.json()
                    self.assertEqual(body['active']['name'], 'sqlite')
                    self.assertEqual([item['name'] for item in body['bindings']], ['dameng', 'sqlite', 'synthetic'])
                    self.assertFalse(body['bindings'][2]['available'])
                    self.assertEqual(body['bindings'][2]['unavailable_reason'], 'report_missing')
                    denied = client.post('/api/database-bindings', json={'name': 'synthetic'})
                    self.assertEqual(denied.status_code, 409)
                    self.assertEqual(set(denied.json()), {'reason', 'message', 'active'})
                    self.assertEqual(denied.json()['reason'], 'binding_unavailable')
                    self.assertEqual(denied.json()['active']['name'], 'sqlite')
                    self.assertEqual(client.get('/api/database-bindings').json()['active']['name'], 'sqlite')
                    saved = json.loads((state / 'providers/grid-default/active-binding.json').read_text())
                    self.assertEqual(saved, {'name': 'sqlite', 'generation': 1})

    def test_database_gateway_defaults_to_its_driver_never_synthetic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dameng = root / 'dameng.json'
            dameng.write_text(json.dumps({
                'limits': {'cache_path': None},
                'data_backend': 'database',
                'data_environment': 'historical',
                'measurement': {'mode': 'disabled'},
                'toolset_sources': [],
                'database': {
                    'driver': 'dameng',
                    'source_id': 'internal-service-copy',
                    'schemas': ['SG_DATACENTER'],
                    'credentials_file': 'missing-credentials.json',
                },
            }))
            sqlite_gateway = root / 'sqlite.json'
            sqlite_gateway.write_text(json.dumps({
                'limits': {'cache_path': None},
                'data_backend': 'database',
                'data_environment': 'historical',
                'measurement': {'mode': 'disabled'},
                'toolset_sources': [],
                'database': {
                    'driver': 'sqlite',
                    'source_id': 'local-business-copy',
                    'schemas': ['main'],
                    'data_path': 'missing.sqlite',
                    'metadata_path': 'missing-metadata.sqlite',
                },
            }))
            with patch.dict(os.environ, {'DATA_GATEWAY_STATE_DIR': str(root / 'dameng-state')}):
                app = create_task_app(dameng, None, root / 'dameng-runs', root / 'dameng-presets')
                with TestClient(app) as client:
                    body = client.get('/api/database-bindings')
                    self.assertEqual(body.status_code, 200)
                    payload = body.json()
                    self.assertEqual(payload['active']['name'], 'dameng')
                    self.assertNotEqual(payload['active']['name'], 'synthetic')
                    self.assertEqual(payload['bindings'][2]['unavailable_reason'], 'report_missing')
            data = root / 'data.sqlite'
            metadata = root / 'metadata.sqlite'
            for path in (data, metadata):
                with sqlite3.connect(path) as db:
                    db.execute('CREATE TABLE MARKER(ID TEXT)')
            config_dir = root / 'config'
            config_dir.mkdir()
            (config_dir / 'gateway.database.sqlite.json').write_text(json.dumps({'database': {
                'driver': 'sqlite', 'origin': 'source', 'source_id': 'local-business-copy',
                'schemas': ['main'], 'data_path': str(data), 'metadata_path': str(metadata),
            }}))
            with patch.dict(os.environ, {'DATA_GATEWAY_STATE_DIR': str(root / 'sqlite-state')}):
                app = create_task_app(sqlite_gateway, None, root / 'sqlite-runs', root / 'sqlite-presets')
                with TestClient(app) as client:
                    payload = client.get('/api/database-bindings').json()
                    self.assertEqual(payload['active']['name'], 'sqlite')
                    self.assertNotEqual(payload['active']['name'], 'synthetic')
                    self.assertTrue(payload['bindings'][1]['available'])
                    self.assertEqual(payload['bindings'][2]['unavailable_reason'], 'report_missing')
                    switched = client.post('/api/database-bindings', json={'name': 'sqlite'})
                    self.assertEqual(switched.status_code, 200)
                    self.assertEqual(switched.json()['name'], 'sqlite')
                    self.assertEqual(switched.json()['generation'], 2)
                    self.assertEqual(client.get('/api/database-bindings').json()['active']['generation'], 2)
