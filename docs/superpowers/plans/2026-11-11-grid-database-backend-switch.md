# Grid Database Backend Switch Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the research synthetic library usable by provider `grid-default`, then let that provider switch among Dameng, the business SQLite snapshot, and the synthetic library, and browse tables and business objects on `/database-catalog`.

**Architecture:** `DatabaseBackend.provenance()` carries the binding name, driver, `source_id`, result `origin`, and `source_nature` on every database tool result. A `BindingStore` under the instance state directory selects the active binding without rewriting `gateway.json`. Each call keeps the backend object it opened. The catalog page calls the existing MCP tools and the binding API. Workbench tasks do not start until the research acceptance report status is `passed`.

**Tech Stack:** Python 3.12, existing `InstanceContext` / `ToolsetManagement`, SQLite, Starlette `TestClient`, the research suite builder in `scripts/build_synthetic_suite.py`.

## Global Constraints

- Provider remains `grid-default`（电科院达梦数据库）. Bindings are `dameng`, `sqlite`, and `synthetic`. Do not add a fourth provider.
- Synthetic gate command is `.venv/bin/python scripts/build_synthetic_suite.py --output-dir <新的空目录> --profile research` then `.venv/bin/python scripts/validate_synthetic_suite.py --root <同一目录>`. Seed is `20261028`.
- Synthetic identity is `origin=synthetic`, `source_id=synthetic-grid-library-v1`, schema `SG_DATACENTER`, `source_nature=synthetic_research`.
- Gate tools are `search_data_catalog`, `describe_data_table`, `find_business_objects`, `get_business_object`, `query_source_records`, `query_database_series`. Each accepted result includes `origin=synthetic` and these source notes: `2026年夏季窗口`, `SYN_扩展表`, `分钟值由15分钟信号零阶保持`.
- Acceptance report path is `docs/validation/synthetic-research-suite-20261111/report.json`. Do not use `runtime/synthetic-grid-library/suite-v1`, `service-v7`, or candidate fixtures as the gate input.
- Acceptance does not start or modify processes on ports 18001, 18003, or host 66.
- Do not implement binding switch or `/database-catalog` before the report status is `passed`.
- Active binding files are `<state>/.gateway.applied.json`'s sibling directory `providers/grid-default/bindings.json` and `providers/grid-default/active-binding.json`. `active-binding.json` stores the active name and an increasing `generation`. A switch writes only those two fields. Human `gateway.json` stays unchanged.
- Dameng result markers: `origin=production`, `source_id=internal-service-copy`, `source_nature=configured_database`, credentials from `config/gateway.database.dameng.json`.
- SQLite result markers: configured `origin`, or `origin=snapshot` when the config omits `origin`; `source_id=local-business-copy`; `source_nature=sqlite_snapshot`; paths from `config/gateway.database.sqlite.json`.
- `DatabaseConfig.origin` stays `source | recorded_sample | synthetic`. `production` and `snapshot` are binding result markers, not new config enum values.
- A failed switch does not write. An active binding that fails at startup returns that binding unavailable and does not select another binding.
- In-flight calls keep the backend captured at start. Cache keys include binding name, driver cache identity, `source_id`, and result `origin`.
- Readonly SQL stays disabled for Dameng and enabled for SQLite drivers, including the synthetic SQLite binding.
- National and intranet bus providers keep their own channels and `/bus-catalog`.
- Catalog page route is `/database-catalog`. Sidebar label is `数据库目录` (five characters, as approved). Page size is 50. The page only calls `search_data_catalog`, `describe_data_table`, `find_business_objects`, and `get_business_object`. It shows gap text, unknown totals, and empty results as returned. No same-page record query, sync, or maintenance.
- Home “查看目录” goes to `/database-catalog` when the selected provider is `grid-default`, otherwise `/bus-catalog`.

---

## File structure

- Create `providers/grid-database/src/grid_database/binding.py` — binding descriptors, state files, switch, startup verification.
- Modify `providers/grid-database/src/grid_database/database/backend.py` — provenance fields and catalog cache identity.
- Modify `providers/grid-database/src/grid_database/database/factory.py` — pass origin and binding into `DatabaseBackend`.
- Modify `providers/grid-database/src/grid_database/database/access.py` — include binding and result origin in the series cache identity and labels.
- Modify `src/data_gateway/instance_data_sources.py` — open the active binding per call and keep a captured backend stable.
- Modify `src/data_gateway/default_toolsets/availability.py` — no behavior change expected; add a test that Dameng disables readonly SQL and SQLite enables it.
- Create `scripts/accept_synthetic_research_suite.py` — build, validate, call six tools, write the report.
- Create `docs/validation/synthetic-research-suite-20261111/report.json` — produced by the script.
- Create `src/data_gateway/assets/database-catalog.html` — catalog page.
- Modify `src/data_gateway/task_ui.py` — route `/database-catalog` and `/api/database-bindings`.
- Modify `src/data_gateway/assets/workbench.html` — nav item and provider-scoped directory link.
- Test `tests/test_database_binding.py` — provenance, switch, cache identity, in-flight capture.
- Test `tests/test_synthetic_research_acceptance.py` — report status is `passed`.
- Test `tests/test_database_catalog_workbench.py` — page, switch API, nav label, home link.
- Modify `tests/test_bus_catalog_workbench.py` — expected nav labels include `数据库目录`.

### Task 1: Put binding markers on database tool results

**Files:**
- Modify: `providers/grid-database/src/grid_database/database/backend.py`
- Modify: `providers/grid-database/src/grid_database/database/factory.py`
- Test: `tests/test_database_binding.py`

**Interfaces:**
- Consumes: `DatabaseConfig.origin`, `DatabaseConfig.source_id`, `DatabaseBackend.driver`
- Produces: `DatabaseBackend(driver, source_id, schemas, snapshot_id, max_rows, origin, binding, source_nature, source_notes)` and `provenance()` keys `binding`, `origin`, `source_nature`, `source_notes`, `database_driver`, `source_instance`

- [ ] **Step 1: Write the failing test**

```python
import unittest
from grid_database.database.backend import DatabaseBackend

NOTES = ['2026年夏季窗口', 'SYN_扩展表', '分钟值由15分钟信号零阶保持']

class FakeDriver:
    name = 'sqlite'
    def cache_identity(self):
        return 'fake-identity'

class ProvenanceTests(unittest.TestCase):
    def test_synthetic_provenance_carries_origin_binding_and_notes(self):
        backend = DatabaseBackend(FakeDriver(), source_id='synthetic-grid-library-v1', origin='synthetic')
        provenance = backend.provenance()
        self.assertEqual(provenance['origin'], 'synthetic')
        self.assertEqual(provenance['binding'], 'synthetic')
        self.assertEqual(provenance['source_nature'], 'synthetic_research')
        self.assertEqual(provenance['source_instance'], 'synthetic-grid-library-v1')
        self.assertEqual(provenance['database_driver'], 'sqlite')
        self.assertEqual(provenance['source_notes'], NOTES)
```

- [ ] **Step 2: Run the test and confirm it fails**

Run: `.venv/bin/python -m unittest tests.test_database_binding.ProvenanceTests.test_synthetic_catalog_result_carries_origin_and_notes -v`

Expected: FAIL because `provenance` has no `origin` key.

- [ ] **Step 3: Add the fields**

In `DatabaseBackend.__init__`, add arguments `origin='source'`, `binding=None`, `source_nature=None`, `source_notes=None` and store them. Replace `provenance()` with:

```python
def provenance(self):
    nature = self.source_nature or ('sqlite_snapshot' if self.driver.name == 'sqlite' else 'configured_database')
    binding = self.binding or ('synthetic' if self.origin == 'synthetic' else self.driver.name)
    notes = list(self.source_notes or [])
    if self.origin == 'synthetic' and not notes:
        notes = ['2026年夏季窗口', 'SYN_扩展表', '分钟值由15分钟信号零阶保持']
    return {
        'data_backend': 'database',
        'database_driver': self.driver.name,
        'source_instance': self.source_id,
        'metadata_snapshot': self.snapshot_id or getattr(self.driver, '_loaded_snapshot_id', None),
        'source_nature': 'synthetic_research' if self.origin == 'synthetic' else nature,
        'origin': self.origin,
        'binding': binding,
        'source_notes': notes,
        'measurement_availability_verified': False,
    }
```

In `create_backend`, pass `origin=getattr(config, 'origin', 'source')` into `DatabaseBackend`. `DatabaseSourceAccess.response` already merges `backend.provenance()`, so catalog, object, and record tools pick this up. `query_series` already merges `gateway.database.provenance()`.

- [ ] **Step 4: Re-run the test**

Run: `.venv/bin/python -m unittest tests.test_database_binding.ProvenanceTests -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add providers/grid-database/src/grid_database/database/backend.py providers/grid-database/src/grid_database/database/factory.py tests/test_database_binding.py
git commit -m "feat: mark synthetic database results with origin and source notes"
```

### Task 2: Accept the research synthetic suite

**Files:**
- Create: `scripts/accept_synthetic_research_suite.py`
- Create: `docs/validation/synthetic-research-suite-20261111/report.json`
- Test: `tests/test_synthetic_research_acceptance.py`

**Interfaces:**
- Consumes: Task 1 provenance, `scripts/build_synthetic_suite.py`, `scripts/validate_synthetic_suite.py`
- Produces: report JSON with `status=passed`, `directory`, `profile=research`, `seed=20261028`, `parameters`, `logical_hashes`, `tools`, `source_notes`

- [ ] **Step 1: Write the failing report test**

```python
import json, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / 'docs/validation/synthetic-research-suite-20261111/report.json'
NOTES = ['2026年夏季窗口', 'SYN_扩展表', '分钟值由15分钟信号零阶保持']
TOOLS = ['search_data_catalog', 'describe_data_table', 'find_business_objects', 'get_business_object', 'query_source_records', 'query_database_series']

class ResearchAcceptanceTests(unittest.TestCase):
    def test_report_passed_for_research_profile(self):
        report = json.loads(REPORT.read_text())
        self.assertEqual(report['status'], 'passed')
        self.assertEqual(report['profile'], 'research')
        self.assertEqual(report['seed'], 20261028)
        self.assertEqual(report['source_notes'], NOTES)
        self.assertEqual(report['origin'], 'synthetic')
        self.assertEqual(report['source_id'], 'synthetic-grid-library-v1')
        self.assertEqual([item['tool'] for item in report['tools']], TOOLS)
        for item in report['tools']:
            self.assertIn(item['status'], {'ok', 'partial'})
            self.assertEqual(item['origin'], 'synthetic')
            self.assertGreater(item['row_count'], 0)
        self.assertIn('metadata.sqlite', report['logical_hashes'])
        self.assertIn('data.sqlite', report['logical_hashes'])
```

- [ ] **Step 2: Run it and confirm failure**

Run: `.venv/bin/python -m unittest tests.test_synthetic_research_acceptance -v`

Expected: FAIL with `FileNotFoundError` for the report.

- [ ] **Step 3: Write the acceptance script**

`scripts/accept_synthetic_research_suite.py` does the following and nothing else:

1. Output directory defaults to `runtime/synthetic-grid-library/research-20261111`. Refuse the path when it exists and is not empty, unless `--reuse-validated` is set.
2. Call `build_synthetic_suite.build(directory, profile='research', seed=20261028)` and `build_synthetic_suite.validate(directory)`.
3. Write a temporary gateway config beside a temporary state directory. Point `data_path` and `metadata_path` at the suite files. Set `origin=synthetic`, `source_id=synthetic-grid-library-v1`, `schemas=['SG_DATACENTER']`, `driver=sqlite`, `data_backend=database`, `measurement.mode=disabled`, `limits.cache_path=null`, and the non-`epri_` default toolset sources. Copy `database_series` from the suite `gateway.json` after the build replaces `main.` with `SG_DATACENTER.`.
4. Open `InstanceContext.from_file` and `ToolsetManagement`. Do not call `serve_network` and do not bind 18001, 18003, or 66.
5. Call the six tools in order. Take the first table from `search_data_catalog` for `describe_data_table` and `query_source_records`. Take the first object from `find_business_objects` with `object_type='0101'` for `get_business_object`. Call `query_database_series` with the suite's first `database_series` id, that object's id, measurement id `21032001` when the tool requires one, `start_time='2026-06-01T00:00:00+08:00'`, and `end_time='2026-06-02T00:00:00+08:00'`. If that measurement id returns a gap, use the measurement id named by the gap or by `discover_metric_sources` for the same object, and record the id actually used.
6. A tool passes only when status is `ok` or `partial`, `provenance.origin` is `synthetic`, `provenance.source_notes` equals the three notes, and the data contains at least one table, object, record, or series point.
7. Compute `logical_sqlite` for both database files. Write the report with `status=passed` only after all six calls pass. On any failure write `status=failed` and exit non-zero.

- [ ] **Step 4: Run the acceptance and the test**

Run: `.venv/bin/python scripts/accept_synthetic_research_suite.py`

Expected: one JSON object on stdout with `"status": "passed"` and six tool names. The research build can take longer than the normal unit-test budget. Do not switch the profile to `quick`. Do not point the script at an existing `suite-v1` or `service-v7` directory.

Then run: `.venv/bin/python -m unittest tests.test_synthetic_research_acceptance -v`

Expected: PASS

- [ ] **Step 5: Commit the script and report, not the SQLite files**

`runtime/` is gitignored. Commit only the script, the test, and the report.

```bash
git add scripts/accept_synthetic_research_suite.py tests/test_synthetic_research_acceptance.py docs/validation/synthetic-research-suite-20261111/report.json
git commit -m "test: accept the research synthetic suite for the database provider"
```

Stop here if the report status is not `passed`. Tasks 3 through 5 stay unstarted.

### Task 3: Persist the active binding

**Files:**
- Create: `providers/grid-database/src/grid_database/binding.py`
- Test: `tests/test_database_binding.py`

**Interfaces:**
- Consumes: Task 2 report, `config/gateway.database.dameng.json`, `config/gateway.database.sqlite.json`
- Produces:
  - `BindingStore(state_dir, repo_root)`
  - `BindingStore.prepare()` writes `bindings.json` when missing
  - `BindingStore.active()` returns `{'name', 'generation', 'origin', 'source_id', 'source_nature', 'driver', 'source_notes', 'available'}`
  - `BindingStore.switch(name)` returns the same shape or raises `BindingError(reason, message)` without writing
  - `BindingStore.capture()` returns the backend config dict for the current generation

- [ ] **Step 1: Write the failing tests**

Add `BindingStoreTests` to `tests/test_database_binding.py`:

```python
from grid_database.binding import BindingError, BindingStore

class BindingStoreTests(unittest.TestCase):
    def test_switch_persists_generation_and_failed_switch_keeps_the_previous_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / 'state'
            (state / '.gateway.applied.json').write_text('{}')
            report_dir = root / 'docs/validation/synthetic-research-suite-20261111'
            report_dir.mkdir(parents=True)
            suite = root / 'suite'
            suite.mkdir()
            (suite / 'metadata.sqlite').write_bytes(b'')
            (suite / 'data.sqlite').write_bytes(b'')
            (report_dir / 'report.json').write_text(json.dumps({
                'status': 'passed', 'directory': str(suite), 'origin': 'synthetic',
                'logical_hashes': {'metadata.sqlite': 'abc', 'data.sqlite': 'def'},
            }))
            store = BindingStore(state, root, hashes=lambda path: 'abc' if path.name.startswith('metadata') else 'def')
            store.prepare(defaults={'name': 'sqlite'})
            self.assertEqual(store.active()['name'], 'sqlite')
            switched = store.switch('synthetic')
            self.assertEqual(switched['name'], 'synthetic')
            self.assertEqual(switched['generation'], 2)
            self.assertEqual(switched['origin'], 'synthetic')
            reloaded = BindingStore(state, root, hashes=store.hashes)
            self.assertEqual(reloaded.active()['name'], 'synthetic')
            with self.assertRaises(BindingError) as raised:
                store.switch('dameng')
            self.assertEqual(raised.exception.reason, 'binding_unavailable')
            self.assertEqual(json.loads((state / 'providers/grid-default/active-binding.json').read_text())['name'], 'synthetic')
```

The Dameng switch fails in this fixture because no credentials file exists. SQLite is the prepared default.

- [ ] **Step 2: Run the test and confirm failure**

Run: `.venv/bin/python -m unittest tests.test_database_binding.BindingStoreTests -v`

Expected: FAIL with `ModuleNotFoundError` or `ImportError` for `grid_database.binding`.

- [ ] **Step 3: Implement `BindingStore`**

`prepare()` reads the two config files when they exist and the acceptance report. Each binding record stores `name`, `driver`, `source_id`, `result_origin`, `source_nature`, `source_notes`, and connection fields. Missing files set `available=false` and `unavailable_reason`.

Result markers:

- `dameng`: driver `dameng`, `source_id=internal-service-copy`, `result_origin=production`, `source_nature=configured_database`, credentials path from the Dameng config. Available only when that credentials file exists.
- `sqlite`: driver `sqlite`, `source_id=local-business-copy`, `source_nature=sqlite_snapshot`. `result_origin` is the raw JSON `database.origin` when present, otherwise `snapshot`. Available only when both SQLite files exist.
- `synthetic`: available only when the report status is `passed`, both files exist, and `hashes(path)` equals `logical_hashes` in the report. `result_origin=synthetic`, `source_nature=synthetic_research`, notes are the three approved sentences.

`switch(name)` checks availability. On failure raise `BindingError('binding_unavailable', message)` and leave `active-binding.json` unchanged. On success write `{"name": name, "generation": previous+1}`. The first `prepare()` writes generation `1` for the default name. `active()` rechecks availability. When the saved binding is unavailable, return `available=false` and the saved name. Do not substitute another name.

- [ ] **Step 4: Re-run the binding tests**

Run: `.venv/bin/python -m unittest tests.test_database_binding -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add providers/grid-database/src/grid_database/binding.py tests/test_database_binding.py
git commit -m "feat: store the active grid-default database binding"
```

### Task 4: Use the captured binding for calls and caches

**Files:**
- Modify: `src/data_gateway/instance_data_sources.py`
- Modify: `providers/grid-database/src/grid_database/database/backend.py`
- Modify: `providers/grid-database/src/grid_database/database/access.py`
- Test: `tests/test_database_binding.py`

**Interfaces:**
- Consumes: `BindingStore.capture()`, `DatabaseBackend.provenance()`
- Produces: `InstanceDataSources.open_primary()` returns the current backend object. A previously returned object keeps its binding after a later switch. `DatabaseBackend._catalog_identity` and the series identity hash include binding, driver cache identity, `source_id`, and result origin.

- [ ] **Step 1: Write the failing tests**

```python
import json, sqlite3, tempfile
from pathlib import Path
from data_gateway.default_installation import sources
from data_gateway.instance_context import InstanceContext

def host_for(root, database):
    path = root / 'gateway.json'
    path.write_text(json.dumps({
        'data_backend': 'database', 'database': database,
        'measurement': {'mode': 'disabled'},
        'toolset_sources': [p for p in sources() if not Path(p).stem.startswith('epri_')],
        'limits': {'cache_path': None},
    }))
    return InstanceContext.from_file(path)

class CaptureTests(unittest.TestCase):
    def test_open_primary_keeps_the_backend_captured_before_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / 'first.sqlite'
            second = root / 'second.sqlite'
            for path, value in ((first, 'ONE'), (second, 'TWO')):
                with sqlite3.connect(path) as db:
                    db.execute('CREATE TABLE ITEMS(ID TEXT)')
                    db.execute('INSERT INTO ITEMS VALUES(?)', (value,))
            state = root / 'state'
            (state / '.gateway.applied.json').write_text('{}')
            host = host_for(root, {
                'driver': 'sqlite', 'origin': 'source', 'source_id': 'local-business-copy',
                'schemas': ['main'], 'data_path': str(first), 'metadata_path': str(first),
            })
            host.data_sources.attach_binding_store(state, root)
            captured = host.data_sources.open_primary()
            self.assertEqual(captured.provenance()['binding'], 'sqlite')
            host.data_sources.binding_store.switch('synthetic')
            current = host.data_sources.open_primary()
            self.assertEqual(captured.provenance()['binding'], 'sqlite')
            self.assertEqual(current.provenance()['binding'], 'synthetic')
            self.assertNotEqual(captured.driver.cache_identity(), current.driver.cache_identity())
```

Before `attach_binding_store`, write the same passed synthetic report used in `BindingStoreTests`, with `logical_hashes` produced by the test hash stub and `directory` pointing at `second.sqlite`'s parent. `prepare(defaults={'name':'sqlite'})` must run before `open_primary()`. The synthetic binding's sqlite paths are `second.sqlite` for both data and metadata. The assertion that matters is that `captured.provenance()['binding']` stays `sqlite` after `switch('synthetic')`.

Add a second test, `test_dameng_publication_disables_readonly_sql`, by constructing a gateway with `driver=dameng` and a fake credentials path patched so publication runs without a live connection. Assert `prepare_readonly_sql` is absent from `published_tools`. Assert the same tool is present when `driver=sqlite`.

- [ ] **Step 2: Run the tests and confirm failure**

Run: `.venv/bin/python -m unittest tests.test_database_binding.CaptureTests -v`

Expected: FAIL because `attach_binding_store` does not exist.

- [ ] **Step 3: Capture the backend per call**

`InstanceDataSources.open_primary()` reads the active binding, builds a backend when the generation differs from the cached generation, and returns that object. Callers store the returned object for the duration of one tool call. `primary()` delegates to `open_primary()` for new calls.

`DatabaseContext.database` remains the property used by tools. Change it to return `self.data_sources.open_primary()` when a binding store is attached. `metadata_database` returns that same object when `settings.metadata_database` is absent, so table search and business objects read one binding. Do not replace a backend already passed into an in-flight `DatabaseSourceAccess`.

Extend the catalog cache identity:

```python
def _catalog(self, refresh=False):
    identity = (self.binding, self.origin, self.source_id, self.driver.cache_identity())
    if refresh or self._tables is None or identity != self._catalog_identity:
        self._tables = self.driver.tables(self.schemas)
        self._descriptions.clear()
        self._catalog_identity = identity
    return self._tables
```

In `query_series`, add `binding` and `origin` from `gateway.database.provenance()` to the `identity` dict before hashing. Set `labels['origin']` from that same provenance origin.

When `open_primary()` finds `available=false`, raise `SourceError('binding_unavailable', '<saved name> 绑定不可用')`. Tool wrappers that already catch `SourceError` return `unavailable`. They must not open the other bindings.

- [ ] **Step 4: Re-run the tests**

Run: `.venv/bin/python -m unittest tests.test_database_binding tests.test_database_context -v`

Expected: PASS. `tests.test_database_context` stays green because a host without a binding store still uses `settings.database`.

- [ ] **Step 5: Commit**

```bash
git add src/data_gateway/instance_data_sources.py providers/grid-database/src/grid_database/database/backend.py providers/grid-database/src/grid_database/database/access.py providers/grid-database/src/grid_database/context.py tests/test_database_binding.py
git commit -m "feat: keep each database call on the binding it opened"
```

### Task 5: Add the database catalog page

**Files:**
- Create: `src/data_gateway/assets/database-catalog.html`
- Modify: `src/data_gateway/task_ui.py`
- Modify: `src/data_gateway/assets/workbench.html`
- Modify: `tests/test_bus_catalog_workbench.py`
- Test: `tests/test_database_catalog_workbench.py`

**Interfaces:**
- Consumes: `BindingStore`, `POST /api/mcp/call`
- Produces: `GET/POST /api/database-bindings`, `GET /database-catalog`

- [ ] **Step 1: Write the failing page test**

```python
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
```

Add an HTTP test with `create_task_app` and `TestClient`:

- `GET /database-catalog` returns 200 and contains `aria-current="page" href="/database-catalog"`.
- `GET /api/database-bindings` returns the active binding name.
- `POST /api/database-bindings` with an unavailable name returns 409 and the previous active name.
- Home HTML contains `summary-directory-link`. Its script sets the href to `/database-catalog` when the provider id is `grid-default`, and to `/bus-catalog` otherwise.

Update `test_navigation_labels_have_consistent_six_character_length` so the expected labels are the old six plus `数据库目录`, in nav order. Replace the length assertion with `self.assertEqual({len(x) for x in labels if x != '数据库目录'}, {6})` and `self.assertEqual(len('数据库目录'), 5)`.

- [ ] **Step 2: Run the test and confirm failure**

Run: `.venv/bin/python -m unittest tests.test_database_catalog_workbench tests.test_bus_catalog_workbench.CatalogWorkbenchTests.test_navigation_labels_have_consistent_six_character_length -v`

Expected: FAIL because the page file and nav item are absent.

- [ ] **Step 3: Add the route, API, and page**

In `task_ui.py`, add `Route('/database-catalog', database_catalog_page)` and `Route('/api/database-bindings', database_bindings, methods=['GET', 'POST'])`. Render `database-catalog.html` through `render_page(..., '数据库目录', '/database-catalog')`.

`GET` returns `BindingStore.active()` plus the three binding records. `POST` reads JSON `{"name": "dameng"|"sqlite"|"synthetic"}`. Success returns the new active record. `BindingError` returns HTTP 409 with `{"reason","message","active"}` and does not change the store.

`database-catalog.html` uses the workbench shell. The left column has three buttons, `data-binding="dameng|sqlite|synthetic"`. The center has tabs `data-kind="tables"` and `data-kind="objects"`, a search input, and prev/next controls. The right column is `#record-detail`. The top strip is `#binding-summary`. Synthetic notes render only when `origin` is `synthetic`.

The page script calls `POST /api/mcp/call` with `limit: 50`. Table search sends `search_data_catalog`. Selecting a table sends `describe_data_table`. Object search sends `find_business_objects` with the typed name and `object_type` left empty when the user did not choose one. Selecting an object sends `get_business_object`. A response with `gaps` writes `gaps[].message` into `#catalog-message`. `total == null` displays `总数未知`. An empty list displays `没有匹配记录`.

In `workbench.html`, insert `<a class="nav-item" href="/database-catalog"><span aria-hidden="true">▦</span>数据库目录</a>` immediately after the bus catalog link. Change the home directory anchor script so `grid-default` sets `summary-directory-link` to `/database-catalog` and every other provider sets `/bus-catalog`.

- [ ] **Step 4: Re-run the page tests and the node syntax check**

Run: `.venv/bin/python -m unittest tests.test_database_catalog_workbench tests.test_bus_catalog_workbench -v`

Expected: PASS

Extract the new page script and run `node --check` on it. Expected: exit 0.

- [ ] **Step 5: Commit**

```bash
git add src/data_gateway/assets/database-catalog.html src/data_gateway/assets/workbench.html src/data_gateway/task_ui.py tests/test_database_catalog_workbench.py tests/test_bus_catalog_workbench.py
git commit -m "feat: browse database tables and objects for the active binding"
```

## Spec coverage

- Research build, validation, six tools, and source notes: Tasks 1 and 2.
- Report path, seed, profile, and isolation from old fixtures and live ports: Task 2.
- Three bindings, state files, generation, failed switch, startup unavailable, and result markers: Tasks 3 and 4.
- Human `gateway.json` unchanged: Task 3 writes only the provider state files.
- In-flight capture and cache identity: Task 4.
- Readonly SQL rule: Task 4 test.
- Catalog page, 50-row pages, four tools, gaps, synthetic notes, and home link: Task 5.
- Gate before workbench work: Task 2 step 5 stops the plan when the report is not `passed`.

## Self-review notes

`DatabaseConfig.origin` cannot store `production` or `snapshot`. Those strings exist only on binding result markers and provenance. The raw SQLite config is inspected before model defaults turn a missing origin into `source`. `query_database_series` may need one discovered measurement id; the acceptance script records the id it used and still requires a non-empty series payload.
