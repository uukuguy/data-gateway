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
        self.assertIn('query_source_records', text)
        self.assertNotIn('id="query-current-table"', text)
        self.assertIn('query-workspace', text)
        self.assertNotIn('不在此页查询记录', text)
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
        self.assertNotIn('未选择', text)
        self.assertIn('ensureObjectType', text)
        self.assertNotIn('name:query||null', text)
        self.assertIn('limit: 50', text)
        self.assertIn("origin==='synthetic'", text)
        self.assertIn('SYN_扩展表', text)
        self.assertIn('分钟值由15分钟信号零阶保持', text)

    def test_page_script_parses(self):
        text = (ROOT / 'src/data_gateway/assets/database-catalog.html').read_text()
        js = re.search(r'<script>(.*?)</script>', text, re.S)[1]
        result = subprocess.run(['node', '--check', '-'], input=js, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_object_catalog_lists_grid_and_failed_search_clears_rows(self):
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
    disabled: false, title: '', className: '', onclick: null, onsubmit: null, oninput: null, options: [], small: null,
    attributes: {}, children: [], parentNode: null, checked: false, type: '',
    setAttribute(name, value) { el.attributes[name] = value; },
    appendChild(child) { child.parentNode = el; el.children.push(child); return child; },
    append(...nodes) { for (const node of nodes) el.appendChild(node); },
    removeChild(child) { el.children.splice(el.children.indexOf(child), 1); return child; },
    remove() { if (el.parentNode) el.parentNode.removeChild(el); },
    querySelector(selector) {
      if (selector === 'small') return el.small;
      const name = /^\[([^\]=]+)\]$/.exec(selector);
      if (!name) return null;
      return [el, ...walk(el)].find(node => node.attributes && Object.prototype.hasOwnProperty.call(node.attributes, name[1])) || null;
    },
    querySelectorAll(selector) {
      const nodes = walk(el);
      if (selector === 'input' || selector === 'input:checked') {
        return nodes.filter(node => node.type === 'checkbox' && (selector === 'input' || node.checked));
      }
      return [];
    },
  };
  Object.defineProperty(el, 'firstChild', {get() { return el.children[0] || null; }});
  function walk(node, out = []) {
    for (const child of node.children || []) { out.push(child); walk(child, out); }
    return out;
  }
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
  return {response: {structuredContent: {gaps: [], data: {total: 1, next_offset: 50, objects: [
    {name: '北京电网', object_type_label: '电网', object_ref: {object_id: '0101', object_type: 'grid'}},
  ]}}}};
}
async function boot() {
  const calls = [];
  let failSearch = false;
  const elements = {};
  for (const id of ['catalog-message','binding-name','binding-facts','binding-notes','catalog-total','record-detail','catalog-columns','catalog-rows','object-type-field','catalog-search','catalog-query','object-type','catalog-prev','catalog-next','table-query','table-query-title','query-table-name','query-close','query-state','query-form','query-fields','query-field-search','query-fields-all','query-fields-none','query-conditions','query-add-condition','query-order','query-limit','query-run','query-result','query-prev','query-next']) {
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
    createElement() { return makeEl('node'); },
    createTextNode(text) { const node = makeEl('text'); node.textContent = text; return node; },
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
    if (path === '/api/mcp/call' && body && body.tool === 'describe_data_table') {
      return {ok: true, status: 200, json: async () => ({response: {structuredContent: {gaps: [], data: {
        table_ref: body.arguments.table, estimated_rows: 3,
        business_definitions: [{EFFECT_FLAG: 'Y', TABLE_NAME_CHN: '电网'}],
        columns: [
          {name: 'PARENT_ID', business_definitions: []},
          {name: 'ID', business_definitions: [{PROPERTY_NAME_CHN: '编码'}]},
          {name: 'NAME', business_definitions: [{PROPERTY_NAME_CHN: '名称'}]},
        ],
      }}}})};
    }
    if (path === '/api/mcp/call' && body && body.tool === 'get_business_object') {
      return {ok: true, status: 200, json: async () => ({response: {structuredContent: {gaps: [], data: {object: {
        name: '北京电网', object_type_label: '电网',
        object_ref: {object_id: '0101', object_type: 'grid'},
        source_evidence: {table: 'SG_DATACENTER.SG_CON_PWRGRID_B'},
      }}}}})};
    }
    if (path === '/api/mcp/call' && body && body.tool === 'query_source_records') {
      return {ok: true, status: 200, json: async () => ({response: {structuredContent: {gaps: [], data: {
        rows: [{ID: '0101', NAME: '北京电网'}], next_offset: null,
      }}}})};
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
  const opened = page.calls.slice(beforeObjects).filter(call => call.body && call.body.tool === 'find_business_objects');
  if (opened.length !== 1) problems.push('opening objects calls: ' + opened.length);
  else {
    const args = opened[0].body.arguments;
    if (args.object_type !== 'grid' || args.limit !== 50 || args.offset !== 0 || Object.prototype.hasOwnProperty.call(args, 'name') || Object.prototype.hasOwnProperty.call(args, 'query')) {
      problems.push('opening objects args: ' + JSON.stringify(args));
    }
  }
  if (page.elements['object-type'].value !== 'grid') problems.push('opening objects left type ' + JSON.stringify(page.elements['object-type'].value));
  if (!rows.innerHTML.includes('北京电网')) problems.push('opening objects did not paint rows');
  if (page.elements['catalog-message'].textContent !== '') problems.push('opening objects message: ' + JSON.stringify(page.elements['catalog-message'].textContent));
  page.elements['catalog-next'].onclick();
  await flush();
  const paged = page.calls.slice(beforeObjects).filter(call => call.body && call.body.tool === 'find_business_objects');
  if (paged.length !== 2 || paged[1].body.arguments.offset !== 50) problems.push('object next page: ' + JSON.stringify(paged.map(call => call.body.arguments)));
  page.elements['object-type'].value = 'plant';
  const beforePlant = page.calls.length;
  page.elements['object-type'].onchange();
  await flush();
  const planted = page.calls.slice(beforePlant).filter(call => call.body && call.body.tool === 'find_business_objects');
  if (planted.length !== 1) problems.push('type change calls: ' + planted.length);
  else {
    const args = planted[0].body.arguments;
    if (args.object_type !== 'plant' || args.offset !== 0 || Object.prototype.hasOwnProperty.call(args, 'name') || Object.prototype.hasOwnProperty.call(args, 'query')) {
      problems.push('type change args: ' + JSON.stringify(args));
    }
  }
  page.elements['object-type'].value = 'nope';
  const beforeNope = page.calls.length;
  page.elements['catalog-search'].onsubmit({preventDefault() {}});
  await flush();
  const outside = page.calls.slice(beforeNope).filter(call => call.body && call.body.tool === 'find_business_objects');
  if (outside.length) problems.push('type outside the 18 options sent object_type: ' + JSON.stringify(outside[0].body.arguments && outside[0].body.arguments.object_type));
  if (rows.innerHTML !== '') problems.push('invalid type left #catalog-rows');
  if (page.elements['catalog-message'].textContent !== '请先选择对象类型') {
    problems.push('invalid type message: ' + JSON.stringify(page.elements['catalog-message'].textContent));
  }
  page.elements['object-type'].value = 'grid';
  page.elements['catalog-query'].value = '北京电网';
  const beforeTyped = page.calls.length;
  page.elements['catalog-search'].onsubmit({preventDefault() {}});
  await flush();
  const typed = page.calls.slice(beforeTyped).filter(call => call.body && call.body.tool === 'find_business_objects');
  if (typed.length !== 1) problems.push('typed object search calls: ' + typed.length);
  else {
    const args = typed[0].body.arguments;
    if (args.object_type !== 'grid' || args.query !== '北京电网' || args.limit !== 50 || args.offset !== 0 || Object.prototype.hasOwnProperty.call(args, 'name')) {
      problems.push('typed object search args: ' + JSON.stringify(args));
    }
  }
  const tableCalls = () => page.calls.filter(call => call.body && call.body.tool === 'search_data_catalog').length;
  const tablesBefore = tableCalls();
  page.kinds[0].onclick();
  await flush();
  if (tableCalls() !== tablesBefore + 1) problems.push('setKind(tables) did not search');
  const rowClick = {target: {closest(selector) { return selector === '[data-index]' ? {dataset: {index: '0'}} : null; }}};
  const queryClick = {target: {closest(selector) { return selector === '#query-current-table' ? {id: 'query-current-table'} : null; }}};
  const beforeTableQuery = page.calls.length;
  page.elements['catalog-rows'].onclick(rowClick);
  await flush();
  if (page.elements['table-query'].hidden) problems.push('selecting table did not open query settings');
  await flush();
  page.elements['query-run'].onclick();
  await flush();
  const tableQuery = page.calls.slice(beforeTableQuery).filter(call => call.body && call.body.tool === 'query_source_records');
  if (tableQuery.length !== 1) problems.push('table record query calls: ' + tableQuery.length);
  else {
    const args = tableQuery[0].body.arguments;
    if (args.table !== 'SG_CON_PWRGRID_B' || args.limit !== 50 || args.offset !== 0 || args.filters || args.order_by || JSON.stringify(args.columns) !== JSON.stringify(['NAME', 'ID', 'PARENT_ID'])) {
      problems.push('table record query args: ' + JSON.stringify(args));
    }
  }
  if (!page.elements['query-result'].innerHTML.includes('北京电网')) problems.push('table query did not paint rows');
  page.kinds[1].onclick();
  await flush();
  if (!page.elements['table-query'].hidden) problems.push('changing directory left the table query open');
  const beforeObjectQuery = page.calls.length;
  page.elements['catalog-rows'].onclick(rowClick);
  await flush();
  if (page.elements['table-query'].hidden) problems.push('selecting object did not open query settings');
  await flush();
  page.elements['query-run'].onclick();
  await flush();
  const objectQuery = page.calls.slice(beforeObjectQuery).filter(call => call.body && call.body.tool === 'query_source_records');
  if (objectQuery.length !== 1) problems.push('object record query calls: ' + objectQuery.length);
  else {
    const args = objectQuery[0].body.arguments;
    if (args.table !== 'SG_DATACENTER.SG_CON_PWRGRID_B' || args.filters.ID !== '0101' || args.limit !== 50 || args.offset !== 0) {
      problems.push('object record query args: ' + JSON.stringify(args));
    }
  }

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
