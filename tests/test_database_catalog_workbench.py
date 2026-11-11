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

    def test_unselected_object_type_is_not_sent_and_failed_search_clears_rows(self):
        script = r"""
const fs = require('fs');
const vm = require('vm');
const html = fs.readFileSync(process.argv[1], 'utf8');
const js = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const optionValues = [...html.matchAll(/<option value="([^"]*)">/g)].map(match => match[1]);
if (optionValues.filter(Boolean).length !== 18) {
  throw Error('harness: expected 18 object types');
}
const problems = [];
function makeEl(id, dataset) {
  const el = {
    id, dataset: dataset || {}, textContent: '', innerHTML: '', hidden: false, value: '',
    disabled: false, title: '', className: '', onclick: null, onsubmit: null, options: [], small: null,
    setAttribute() {},
    querySelector(selector) { return selector === 'small' ? el.small : null; },
  };
  el.classList = {toggle(name, on) {
    const classes = new Set(el.className.split(/\s+/).filter(Boolean));
    if (on) classes.add(name); else classes.delete(name);
    el.className = [...classes].join(' ');
  }};
  return el;
}
async function flush() {
  for (let i = 0; i < 20; i++) await Promise.resolve();
}
function payload(kind) {
  if (kind === 'tables') {
    return {response: {structuredContent: {gaps: [], data: {total: 1, tables: [
      {table_ref: 'SG_CON_PWRGRID_B', estimated_rows: 3, business_definitions: [{EFFECT_FLAG: 'Y', TABLE_NAME_CHN: '电网'}]},
    ]}}}};
  }
  return {response: {structuredContent: {gaps: [], data: {total: 1, objects: [
    {name: '北京电网', object_type_label: '电网', object_ref: {object_id: '0101', object_type: 'grid'}},
  ]}}}};
}
async function boot() {
  const calls = [];
  let failSearch = false;
  const elements = {};
  for (const id of ['catalog-message','binding-name','binding-facts','binding-notes','catalog-total','record-detail','catalog-columns','catalog-rows','object-type-field','catalog-search','catalog-query','object-type','catalog-prev','catalog-next']) {
    elements[id] = makeEl(id);
  }
  elements['object-type'].options = optionValues.map(value => ({value}));
  const bindings = ['dameng', 'sqlite', 'synthetic'].map(name => {
    const button = makeEl('binding-' + name, {binding: name});
    button.small = {textContent: ''};
    return button;
  });
  const kinds = ['tables', 'objects'].map(name => makeEl('kind-' + name, {kind: name}));
  global.document = {
    getElementById(id) { return elements[id] || null; },
    querySelectorAll(selector) {
      if (selector === '[data-binding]') return bindings;
      if (selector === '[data-kind]') return kinds;
      return [];
    },
  };
  global.fetch = async (path, options) => {
    const body = options && options.body ? JSON.parse(options.body) : null;
    calls.push({path, body});
    if (path === '/api/mcp/call' && failSearch) {
      failSearch = false;
      throw Error('查询被拒绝');
    }
    if (path === '/api/database-bindings' && !(options && options.method === 'POST')) {
      return {ok: true, status: 200, json: async () => ({
        active: {name: 'sqlite', origin: 'source', source_id: 'local', driver: 'sqlite'},
        bindings: [
          {name: 'dameng', available: false, unavailable_reason: 'credentials'},
          {name: 'sqlite', available: true},
          {name: 'synthetic', available: false, unavailable_reason: 'report_missing'},
        ],
      })};
    }
    if (path === '/api/mcp/call' && body && (body.tool === 'search_data_catalog' || body.tool === 'find_business_objects')) {
      if (body.tool === 'find_business_objects' && (!body.arguments || body.arguments.object_type === '')) {
        return {ok: false, status: 400, json: async () => ({message: 'object_type invalid'})};
      }
      return {ok: true, status: 200, json: async () => payload(body.tool === 'search_data_catalog' ? 'tables' : 'objects')};
    }
    return {ok: false, status: 500, json: async () => ({message: 'unexpected ' + path})};
  };
  vm.runInThisContext(js);
  await flush();
  return {calls, elements, kinds, fail() { failSearch = true; }};
}
(async () => {
  const page = await boot();
  const rows = page.elements['catalog-rows'];
  if (!rows.innerHTML.includes('SG_CON_PWRGRID_B')) throw Error('harness: table search did not paint rows ' + JSON.stringify(page.calls));
  const beforeObjects = page.calls.length;
  page.kinds[1].onclick();
  await flush();
  const unselected = page.calls.slice(beforeObjects).filter(call => call.body && call.body.tool === 'find_business_objects');
  for (const call of unselected) {
    problems.push('unselected type sent object_type: ' + JSON.stringify(call.body.arguments && call.body.arguments.object_type));
  }
  if (rows.innerHTML !== '') problems.push('unselected type left #catalog-rows');
  if (page.elements['catalog-message'].textContent !== '请先选择对象类型') {
    problems.push('unselected type message: ' + JSON.stringify(page.elements['catalog-message'].textContent));
  }
  page.elements['object-type'].value = 'nope';
  const beforeNope = page.calls.length;
  page.elements['catalog-search'].onsubmit({preventDefault() {}});
  await flush();
  const outside = page.calls.slice(beforeNope).filter(call => call.body && call.body.tool === 'find_business_objects');
  if (outside.length) problems.push('type outside the 18 options sent object_type: ' + JSON.stringify(outside[0].body.arguments && outside[0].body.arguments.object_type));
  page.elements['object-type'].value = 'grid';
  page.elements['catalog-query'].value = '北京电网';
  const beforeTyped = page.calls.length;
  page.elements['catalog-search'].onsubmit({preventDefault() {}});
  await flush();
  const typed = page.calls.slice(beforeTyped).filter(call => call.body && call.body.tool === 'find_business_objects');
  if (typed.length !== 1) problems.push('typed object search calls: ' + typed.length);
  else {
    const args = typed[0].body.arguments;
    if (args.object_type !== 'grid' || args.name !== '北京电网' || args.limit !== 50 || Object.prototype.hasOwnProperty.call(args, 'query') || !Object.prototype.hasOwnProperty.call(args, 'object_type')) {
      problems.push('typed object search args: ' + JSON.stringify(args));
    }
  }
  const tableCalls = () => page.calls.filter(call => call.body && call.body.tool === 'search_data_catalog').length;
  const tablesBefore = tableCalls();
  page.kinds[0].onclick();
  await flush();
  if (tableCalls() !== tablesBefore + 1) problems.push('setKind(tables) did not search');

  const failed = await boot();
  if (!failed.elements['catalog-rows'].innerHTML) throw Error('harness: failed-search setup painted no rows');
  failed.elements['record-detail'].innerHTML = '<h3>旧记录</h3>';
  const beforeFailure = failed.calls.length;
  failed.fail();
  failed.elements['catalog-search'].onsubmit({preventDefault() {}});
  await flush();
  const rejected = failed.calls.slice(beforeFailure);
  if (!rejected.some(call => call.body && call.body.tool === 'search_data_catalog')) problems.push('failed search was not sent');
  if (failed.elements['catalog-rows'].innerHTML !== '') {
    problems.push('failed search left #catalog-rows: ' + failed.elements['catalog-rows'].innerHTML.slice(0, 180));
  }
  if (failed.elements['catalog-columns'].innerHTML !== '') problems.push('failed search left #catalog-columns');
  if (failed.elements['record-detail'].innerHTML.includes('旧记录')) problems.push('failed search left the detail pane');
  if (failed.elements['catalog-message'].textContent !== '查询被拒绝') {
    problems.push('failed search message: ' + JSON.stringify(failed.elements['catalog-message'].textContent));
  }
  if (problems.length) {
    console.error(problems.join('\n'));
    process.exit(1);
  }
})().catch(error => { console.error(error && error.stack || error); process.exit(1); });
"""
        result = subprocess.run(
            ['node', '-e', script, str(ROOT / 'src/data_gateway/assets/database-catalog.html')],
            text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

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
