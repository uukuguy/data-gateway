import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from data_gateway.default_installation import sources
from data_gateway.instance_context import InstanceContext
from data_gateway.tool_profiles import publication
from grid_database.binding import BindingError, BindingStore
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


class BindingStoreTests(unittest.TestCase):
    def test_switch_persists_generation_and_failed_switch_keeps_the_previous_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / 'state'
            state.mkdir()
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
            store = BindingStore(state, root)
            store.prepare(defaults={'name': 'sqlite'})
            self.assertEqual(store.active()['name'], 'sqlite')
            switched = store.switch('synthetic')
            self.assertEqual(switched['name'], 'synthetic')
            self.assertEqual(switched['generation'], 2)
            self.assertEqual(switched['origin'], 'synthetic')
            reloaded = BindingStore(state, root)
            self.assertEqual(reloaded.active()['name'], 'synthetic')
            with self.assertRaises(BindingError) as raised:
                store.switch('dameng')
            self.assertEqual(raised.exception.reason, 'binding_unavailable')
            self.assertEqual(json.loads((state / 'providers/grid-default/active-binding.json').read_text())['name'], 'synthetic')

    def test_startup_and_switch_do_not_scan_the_suite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / 'state'
            state.mkdir()
            suite = root / 'suite'
            suite.mkdir()
            (suite / 'metadata.sqlite').write_bytes(b'')
            (suite / 'data.sqlite').write_bytes(b'')
            report_dir = root / 'docs/validation/synthetic-research-suite-20261111'
            report_dir.mkdir(parents=True)
            (report_dir / 'report.json').write_text(json.dumps({
                'status': 'passed', 'directory': str(suite), 'origin': 'synthetic',
                'logical_hashes': {'metadata.sqlite': 'stale', 'data.sqlite': 'stale'},
            }))
            with patch('grid_database.binding.logical_sqlite_hash', side_effect=AssertionError('scanned')):
                store = BindingStore(state, root)
                store.prepare(defaults={'name': 'sqlite'})
                switched = store.switch('synthetic')
                self.assertTrue(switched['available'])
                self.assertEqual(store.active()['available'], True)
                captured = store.capture()
                self.assertEqual(captured['name'], 'synthetic')
                self.assertTrue(captured['available'])

    def test_dameng_falls_back_to_active_container_config_when_repo_config_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / 'state'
            state.mkdir()
            secret = root / 'dameng-connection.json'
            secret.write_text(json.dumps({'user': 'u', 'password': 'p', 'server': '127.0.0.1', 'port': 5236}))
            active_cfg = root / 'gateway.dameng.json'
            active_cfg.write_text(json.dumps({
                'data_backend': 'database',
                'database': {
                    'driver': 'dameng',
                    'source_id': 'offline-dameng',
                    'schemas': ['SG_DATACENTER'],
                    'credentials_file': str(secret),
                    'timeout_seconds': 20,
                },
            }))
            store = BindingStore(state, root, dameng_config_path=active_cfg)
            store.prepare(defaults={'name': 'dameng'})
            active = store.active()
            self.assertEqual(active['name'], 'dameng')
            self.assertTrue(active['available'])
            captured = store.capture()
            self.assertTrue(captured['available'])
            self.assertEqual(captured['credentials_file'], str(secret.resolve()))


def host_for(root, database, **extra):
    path = root / 'gateway.json'
    document = {
        'data_backend': 'database', 'database': database,
        'measurement': {'mode': 'disabled'},
        'toolset_sources': [p for p in sources() if not Path(p).stem.startswith('epri_')],
        'limits': {'cache_path': None},
    }
    document.update(extra)
    path.write_text(json.dumps(document))
    return InstanceContext.from_file(path)


def prepared_capture(root, **extra):
    """Same passed-report fixture as CaptureTests, with separate synthetic sqlite files."""
    root = Path(root)
    first = root / 'first.sqlite'
    suite = root / 'suite'
    suite.mkdir()
    data = suite / 'data.sqlite'
    metadata = suite / 'metadata.sqlite'
    with sqlite3.connect(first) as db:
        db.execute('CREATE TABLE ITEMS(ID TEXT)')
        db.execute('INSERT INTO ITEMS VALUES(?)', ('ONE',))
    with sqlite3.connect(data) as db:
        db.execute('CREATE TABLE ITEMS(ID TEXT)')
        db.execute('INSERT INTO ITEMS VALUES(?)', ('TWO',))
    schema = {'columns': [{'name': 'ID', 'type_name': 'TEXT'}], 'primary_and_unique_keys': []}
    with sqlite3.connect(metadata) as db:
        db.execute('CREATE TABLE ITEMS(ID TEXT)')
        db.execute(
            'CREATE TABLE _dg_tables(source_schema TEXT, source_table TEXT, physical_name TEXT, storage TEXT, '
            'category TEXT, row_count INTEGER, schema_json TEXT, imported INTEGER)')
        db.execute(
            'INSERT INTO _dg_tables VALUES(?,?,?,?,?,?,?,?)',
            ('SG_DATACENTER', 'ITEMS', 'ITEMS', 'data', 'source_records', 1, json.dumps(schema), 1))
    state = root / 'state'
    state.mkdir()
    (state / '.gateway.applied.json').write_text('{}')
    report_dir = root / 'docs/validation/synthetic-research-suite-20261111'
    report_dir.mkdir(parents=True)
    (report_dir / 'report.json').write_text(json.dumps({
        'status': 'passed', 'directory': str(suite), 'origin': 'synthetic',
        'logical_hashes': {'metadata.sqlite': 'abc', 'data.sqlite': 'def'},
    }))
    config_dir = root / 'config'
    config_dir.mkdir()
    database = {
        'driver': 'sqlite', 'origin': 'source', 'source_id': 'local-business-copy',
        'schemas': ['main'], 'data_path': str(first), 'metadata_path': str(first),
    }
    (config_dir / 'gateway.database.sqlite.json').write_text(json.dumps({'database': database}))
    host = host_for(root, database, **extra)
    host.data_sources.attach_binding_store(state, root)
    host.data_sources.binding_store.prepare(defaults={'name': 'sqlite'})
    return host, first, state


class CaptureTests(unittest.TestCase):
    def test_open_primary_keeps_the_backend_captured_before_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / 'first.sqlite'
            suite = root / 'suite'
            suite.mkdir()
            data = suite / 'data.sqlite'
            metadata = suite / 'metadata.sqlite'
            with sqlite3.connect(first) as db:
                db.execute('CREATE TABLE ITEMS(ID TEXT)')
                db.execute('INSERT INTO ITEMS VALUES(?)', ('ONE',))
            with sqlite3.connect(data) as db:
                db.execute('CREATE TABLE ITEMS(ID TEXT)')
                db.execute('INSERT INTO ITEMS VALUES(?)', ('TWO',))
            with sqlite3.connect(metadata) as db:
                db.execute('CREATE TABLE ITEMS(ID TEXT)')
            state = root / 'state'
            state.mkdir()
            (state / '.gateway.applied.json').write_text('{}')
            report_dir = root / 'docs/validation/synthetic-research-suite-20261111'
            report_dir.mkdir(parents=True)
            (report_dir / 'report.json').write_text(json.dumps({
                'status': 'passed', 'directory': str(suite), 'origin': 'synthetic',
                'logical_hashes': {'metadata.sqlite': 'abc', 'data.sqlite': 'def'},
            }))
            config_dir = root / 'config'
            config_dir.mkdir()
            (config_dir / 'gateway.database.sqlite.json').write_text(json.dumps({
                'database': {
                    'driver': 'sqlite', 'origin': 'source', 'source_id': 'local-business-copy',
                    'schemas': ['main'], 'data_path': str(first), 'metadata_path': str(first),
                },
            }))
            host = host_for(root, {
                'driver': 'sqlite', 'origin': 'source', 'source_id': 'local-business-copy',
                'schemas': ['main'], 'data_path': str(first), 'metadata_path': str(first),
            })
            host.data_sources.attach_binding_store(state, root)
            host.data_sources.binding_store.prepare(defaults={'name': 'sqlite'})
            captured = host.data_sources.open_primary()
            self.assertEqual(captured.provenance()['binding'], 'sqlite')
            host.data_sources.binding_store.switch('synthetic')
            current = host.data_sources.open_primary()
            self.assertEqual(captured.provenance()['binding'], 'sqlite')
            self.assertEqual(current.provenance()['binding'], 'synthetic')
            self.assertNotEqual(captured.driver.cache_identity(), current.driver.cache_identity())

    def test_dameng_publication_disables_readonly_sql(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sqlite_file = root / 'data.sqlite'
            with sqlite3.connect(sqlite_file) as db:
                db.execute('CREATE TABLE ITEMS(ID TEXT)')
            dameng = host_for(root, {
                'driver': 'dameng', 'origin': 'source', 'source_id': 'internal-service-copy',
                'schemas': ['SG_DATACENTER'], 'credentials_file': 'missing-credentials.json',
            })
            with patch('grid_database.database.drivers.DamengDriver.session', side_effect=AssertionError('live connection')):
                published = publication(dameng)['published_tools']
            self.assertNotIn('prepare_readonly_sql', published)
            sqlite_host = host_for(root, {
                'driver': 'sqlite', 'origin': 'source', 'source_id': 'local-business-copy',
                'schemas': ['main'], 'data_path': str(sqlite_file), 'metadata_path': str(sqlite_file),
            })
            self.assertIn('prepare_readonly_sql', publication(sqlite_host)['published_tools'])

    def test_readonly_sql_follows_the_active_database_binding(self):
        import asyncio
        from data_gateway.default_toolsets.readonly_sql.implementation import execute_readonly_sql, prepare_readonly_sql
        from data_gateway.default_toolsets.shared import DefaultToolContext, bind_implementations
        from data_gateway.default_toolsets.table_access.implementation import search_data_catalog
        from grid_database.context import DatabaseContext

        def enable_dameng(root):
            credentials = root / 'dameng-credentials.json'
            credentials.write_text(json.dumps({
                'server': '127.0.0.1', 'port': 1, 'user': 'unused', 'password': 'unused',
            }))
            (root / 'config' / 'gateway.database.dameng.json').write_text(json.dumps({'database': {
                'driver': 'dameng', 'origin': 'source', 'source_id': 'internal-service-copy',
                'schemas': ['SG_DATACENTER'], 'credentials_file': str(credentials),
            }}))

        def context_for(host):
            context = DatabaseContext.from_host(host)
            tool_context = DefaultToolContext(context)
            bind_implementations(context, [prepare_readonly_sql, execute_readonly_sql, search_data_catalog], context=tool_context)
            return tool_context

        async def call(tool_context, name, sql, tables):
            response = await tool_context.execute(name, sql=sql, tables=tables)
            return response.structuredContent

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            host, _first, state = prepared_capture(root)
            enable_dameng(root)
            bindings = state / 'providers/grid-default/bindings.json'
            bindings.unlink()
            host.data_sources.binding_store.prepare(defaults={'name': 'sqlite'})
            with patch('grid_database.database.drivers.DamengDriver.session', side_effect=AssertionError('live connection')):
                started = context_for(host)
                self.assertIn('prepare_readonly_sql', started.tool_profile['published_tools'])
                self.assertIn('search_data_catalog', started.tool_profile['published_tools'])
                self.assertIn('discover_data_inventory', started.tool_profile['published_tools'])
                host.data_sources.binding_store.switch('dameng')
                denied = asyncio.run(call(started, 'execute_readonly_sql', 'SELECT ID FROM t', {'t': 'main.ITEMS'}))
                self.assertEqual(started.tool_profile['tool_availability']['execute_readonly_sql']['status'], 'not_configured')
                self.assertEqual(started.tool_profile['tool_availability']['prepare_readonly_sql']['status'], 'not_configured')
                self.assertEqual(denied['status'], 'unavailable')
                self.assertEqual(denied['gaps'][0]['reason'], 'source_capability_not_configured')
                self.assertNotEqual(denied['gaps'][0]['reason'], 'internal_error')
                self.assertEqual(denied['provenance']['source_access']['status'], 'not_attempted')
                self.assertEqual(denied['gaps'][0]['scope']['requirement'], 'readonly_sql')
                self.assertNotIn('prepare_readonly_sql', started.tool_profile['published_tools'])
                self.assertNotIn('execute_readonly_sql', started.tool_profile['published_tools'])
                self.assertIn('search_data_catalog', started.tool_profile['published_tools'])
                self.assertIn('discover_data_inventory', started.tool_profile['published_tools'])
                host.data_sources.binding_store.switch('sqlite')
                opened = asyncio.run(call(started, 'prepare_readonly_sql', 'SELECT ID FROM t', {'t': 'main.ITEMS'}))
                self.assertNotEqual(started.tool_profile['tool_availability']['prepare_readonly_sql']['status'], 'not_configured')
                self.assertNotEqual(started.tool_profile['tool_availability']['execute_readonly_sql']['status'], 'not_configured')
                self.assertIn('prepare_readonly_sql', started.tool_profile['published_tools'])
                self.assertIn('execute_readonly_sql', started.tool_profile['published_tools'])
                self.assertIn('search_data_catalog', started.tool_profile['published_tools'])
                self.assertEqual(opened['status'], 'ok')
                self.assertEqual(opened['data']['table_bindings'][0]['table_ref'], 'main.ITEMS')
                host.data_sources.binding_store.switch('synthetic')
                synthetic = asyncio.run(call(started, 'execute_readonly_sql', 'SELECT ID FROM t', {'t': 'SG_DATACENTER.ITEMS'}))
                self.assertNotEqual(started.tool_profile['tool_availability']['execute_readonly_sql']['status'], 'not_configured')
                self.assertIn('execute_readonly_sql', started.tool_profile['published_tools'])
                self.assertEqual(synthetic['status'], 'ok')
                self.assertEqual(synthetic['data']['rows'], [['TWO']])
                excluded_gateway = DatabaseContext.from_host(host)
                narrowed = DefaultToolContext(excluded_gateway, published_names={'search_data_catalog'})
                bind_implementations(excluded_gateway, [prepare_readonly_sql, execute_readonly_sql, search_data_catalog], context=narrowed)
                host.data_sources.binding_store.switch('sqlite')
                asyncio.run(call(narrowed, 'prepare_readonly_sql', 'SELECT ID FROM t', {'t': 'main.ITEMS'}))
                self.assertEqual(narrowed.tool_profile['published_tools'], ['search_data_catalog'])
                self.assertNotEqual(narrowed.tool_profile['tool_availability']['prepare_readonly_sql']['status'], 'not_configured')
                targets = {tool.meta['data-gateway/target']: name for name, tool in started.declared_tools.items() if name == 'search_data_catalog'}
                started.set_publication(targets)
                self.assertEqual(started.tool_profile['published_tools'], ['search_data_catalog'])
                host.data_sources.binding_store.switch('synthetic')
                restored = asyncio.run(call(started, 'execute_readonly_sql', 'SELECT ID FROM t', {'t': 'SG_DATACENTER.ITEMS'}))
                self.assertEqual(restored['status'], 'ok')
                self.assertEqual(set(started.tool_profile['published_tools']), {'search_data_catalog', 'prepare_readonly_sql', 'execute_readonly_sql'})
                self.assertNotIn('discover_data_inventory', started.tool_profile['published_tools'])

    def test_unavailable_binding_stays_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            host, first, state = prepared_capture(tmp)
            first.unlink()
            self.assertFalse(host.data_sources.binding_store.capture()['available'])
            from grid_database.context import DatabaseContext
            context = DatabaseContext.from_host(host)
            response = context.search_data_catalog()
            self.assertEqual(response['status'], 'unavailable')
            self.assertEqual(response['gaps'][0]['reason'], 'binding_unavailable')
            self.assertEqual(response['gaps'][0]['message'], 'sqlite 绑定不可用')
            saved = json.loads((state / 'providers/grid-default/active-binding.json').read_text())
            self.assertEqual(saved['name'], 'sqlite')

    def test_query_source_records_provider_matches_the_opened_backend(self):
        with tempfile.TemporaryDirectory() as tmp:
            host, _first, _state = prepared_capture(tmp)
            from grid_database.context import DatabaseContext
            context = DatabaseContext.from_host(host)
            opened = context.database
            first = context.query_source_records('main.ITEMS')
            sqlite_identity = {
                'origin': opened.origin,
                'source_id': opened.source_id,
                'driver': opened.driver.name,
            }
            self.assertEqual({key: first['provenance']['provider'][key] for key in sqlite_identity}, sqlite_identity)
            host.data_sources.binding_store.switch('synthetic')
            second = context.query_source_records('SG_DATACENTER.ITEMS')
            current = host.data_sources.open_primary()
            self.assertEqual(opened.provenance()['binding'], 'sqlite')
            synthetic_identity = {
                'origin': current.origin,
                'source_id': current.source_id,
                'driver': current.driver.name,
            }
            self.assertEqual(current.provenance()['binding'], 'synthetic')
            self.assertEqual({key: second['provenance']['provider'][key] for key in synthetic_identity}, synthetic_identity)
            self.assertEqual({key: first['provenance']['provider'][key] for key in sqlite_identity}, sqlite_identity)

    def test_query_source_records_stays_on_the_binding_opened_at_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            host, _first, _state = prepared_capture(tmp)
            from grid_database.context import DatabaseContext
            context = DatabaseContext.from_host(host)
            original = context.providers.execute

            def switch_then_execute(*args, **kwargs):
                host.data_sources.binding_store.switch('synthetic')
                return original(*args, **kwargs)

            context.providers.execute = switch_then_execute
            response = context.query_source_records('main.ITEMS')
            self.assertEqual(response['status'], 'ok', response)
            self.assertEqual(response['data']['rows'][0]['ID'], 'ONE')
            self.assertEqual(response['provenance']['provider']['origin'], 'source')
            self.assertEqual(response['provenance']['provider']['source_id'], 'local-business-copy')

    def test_discovery_describes_the_active_binding_not_startup_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            host, _first, _state = prepared_capture(tmp)
            from grid_database.context import DatabaseContext
            host.data_sources.binding_store.switch('synthetic')
            context = DatabaseContext.from_host(host)
            described = context.discover_data_capabilities()
            primary = next(item for item in described['data']['providers'] if item['provider_id'] == 'database.primary')
            self.assertEqual(primary['origin'], 'synthetic')
            self.assertEqual(primary['source_id'], 'synthetic-grid-library-v1')
            self.assertNotEqual(primary['source_id'], 'local-business-copy')

    def test_network_models_follow_the_binding_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            host, _first, _state = prepared_capture(tmp, network_models={
                'cache_path': 'model-cache',
                'rules_path': 'model-rules.json',
            })
            from data_gateway.service import Gateway
            from grid_database.context import DatabaseContext
            context = DatabaseContext.from_host(host)
            gateway = Gateway(context.catalog, data_sources=host.data_sources)
            before = context.network_models
            gateway_before = gateway.network_models
            self.addCleanup(before.close)
            self.addCleanup(gateway_before.close)
            again = context.network_models
            self.assertIs(again, before)
            self.assertIs(gateway.network_models, gateway_before)
            host.data_sources.binding_store.switch('synthetic')
            after = context.network_models
            gateway_after = gateway.network_models
            self.addCleanup(after.close)
            self.addCleanup(gateway_after.close)
            self.assertIsNot(before, after)
            self.assertIsNot(gateway_before, gateway_after)
            self.assertEqual(before.root, context.catalog.root / 'model-cache' / 'sqlite')
            self.assertEqual(after.root, context.catalog.root / 'model-cache' / 'synthetic')
            self.assertEqual(gateway_before.root, before.root)
            self.assertEqual(gateway_after.root, after.root)
            self.assertNotEqual(before.root, after.root)
            self.assertTrue(before.executor._shutdown)
            self.assertTrue(gateway_before.executor._shutdown)
            self.assertFalse(after.executor._shutdown)
            self.assertFalse(gateway_after.executor._shutdown)
            self.assertEqual(before.backend.provenance()['binding'], 'sqlite')
            self.assertEqual(gateway_before.backend.provenance()['binding'], 'sqlite')
            self.assertEqual(after.backend.provenance()['binding'], 'synthetic')
            self.assertEqual(gateway_after.backend.provenance()['binding'], 'synthetic')
            self.assertIs(after.backend, host.data_sources.open_primary())

    def test_network_models_without_a_binding_store_keep_one_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / 'data.sqlite'
            with sqlite3.connect(database) as db:
                db.execute('CREATE TABLE ITEMS(ID TEXT)')
            host = host_for(root, {
                'driver': 'sqlite', 'origin': 'source', 'source_id': 'local-business-copy',
                'schemas': ['main'], 'data_path': str(database), 'metadata_path': str(database),
            }, network_models={'cache_path': 'model-cache', 'rules_path': 'model-rules.json'})
            from grid_database.context import DatabaseContext
            context = DatabaseContext.from_host(host)
            self.assertIsNone(host.data_sources.binding_store)
            first = context.network_models
            self.addCleanup(first.close)
            second = context.network_models
            self.assertIs(first, second)
            self.assertEqual(first.root, context.catalog.root / 'model-cache' / 'sqlite')
            self.assertEqual(second.root, first.root)

    def test_service_bus_host_keeps_gateway_and_measurement_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            host = host_for(Path(tmp), None, data_backend='service_bus', measurement={
                'mode': 'dubbo_diagnostic', 'host': 'must-not-connect.invalid',
            })
            from data_gateway.default_toolsets.facade import provider_context
            from data_gateway.service import Gateway
            with patch('data_gateway.measurement.MeasurementHistoryService.__init__', side_effect=AssertionError('live bus')):
                facade = provider_context(host)
            self.assertIsInstance(facade, Gateway)
            self.assertTrue(hasattr(facade, 'query_measurement_history'))
            self.assertIs(facade.catalog, host.catalog)
            self.assertEqual(facade.catalog.settings.measurement.mode, 'dubbo_diagnostic')
            self.assertNotEqual(facade.catalog.settings.measurement.mode, 'disabled')

    def test_unavailable_binding_publication_does_not_raise(self):
        with tempfile.TemporaryDirectory() as tmp:
            host, first, state = prepared_capture(tmp)
            first.unlink()
            from grid_database.context import DatabaseContext
            from data_gateway.default_toolsets.shared import DefaultToolContext
            context = DatabaseContext.from_host(host)
            from data_gateway.service import Gateway
            Gateway(context.catalog, data_sources=context.data_sources)
            profile = publication(context)
            DefaultToolContext(context)
            self.assertNotEqual(profile['tool_availability']['search_data_catalog']['status'], 'not_configured')
            self.assertNotIn('prepare_readonly_sql', profile['published_tools'])
            response = context.search_data_catalog()
            self.assertEqual(response['status'], 'unavailable')
            self.assertEqual(response['gaps'][0]['reason'], 'binding_unavailable')
            self.assertEqual(response['gaps'][0]['message'], 'sqlite 绑定不可用')
            saved = json.loads((state / 'providers/grid-default/active-binding.json').read_text())
            self.assertEqual(saved['name'], 'sqlite')

    def test_describe_source_table_keeps_the_backend_captured_at_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            host, _first, _state = prepared_capture(tmp)
            from grid_database.context import DatabaseContext
            context = DatabaseContext.from_host(host)
            calls = []
            original = host.data_sources.open_primary
            def open_primary():
                backend = original()
                calls.append(backend.provenance()['binding'])
                if len(calls) == 1:
                    host.data_sources.binding_store.switch('synthetic')
                return backend
            host.data_sources.open_primary = open_primary
            response = context.describe_source_table('ITEMS')
            self.assertEqual(response['status'], 'ok')
            self.assertEqual(calls[0], 'sqlite')
            self.assertEqual(response['provenance']['binding'], 'sqlite')
            if len(calls) > 1:
                self.assertEqual(calls[1], 'synthetic')
                self.assertNotEqual(response['provenance']['binding'], calls[1])
            self.assertEqual(host.data_sources.binding_store.active()['name'], 'synthetic')

    def test_open_primary_stays_on_the_captured_binding_until_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            host, _first, _state = prepared_capture(tmp)
            from grid_database.context import DatabaseContext
            from data_gateway.instance_data_sources import captured_backends
            context = DatabaseContext.from_host(host)
            before = context.data_sources.open_primary()
            generation = context.data_sources._binding_generation
            self.assertEqual(before.provenance()['binding'], 'sqlite')
            with captured_backends(context):
                host.data_sources.binding_store.switch('synthetic')
                self.assertEqual(context.database.provenance()['binding'], 'sqlite')
                opened = context.data_sources.open_primary()
                self.assertEqual(opened.provenance()['binding'], 'sqlite')
                self.assertIs(opened, before)
                self.assertEqual(context.data_sources._binding_generation, generation)
                self.assertIs(context.data_sources._primary, before)
            self.assertEqual(context.data_sources.open_primary().provenance()['binding'], 'synthetic')
            self.assertEqual(before.provenance()['binding'], 'sqlite')

    def test_business_records_domain_call_keeps_the_entry_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            host, _first, _state = prepared_capture(tmp)
            from grid_database.context import DatabaseContext
            context = DatabaseContext.from_host(host)
            seen = {}

            class StubWeather:
                def __init__(self, backend):
                    seen['entry'] = backend.provenance()['binding']

                def align(self, **_kwargs):
                    host.data_sources.binding_store.switch('synthetic')
                    seen['during'] = context.data_sources.open_primary().provenance()['binding']
                    return {}

            with patch('grid_database.domain.weather_services.WeatherServices', StubWeather):
                context._business_records('weather', 'align')
            self.assertEqual(seen['entry'], 'sqlite')
            self.assertEqual(seen['during'], 'sqlite')
            self.assertEqual(context.data_sources.open_primary().provenance()['binding'], 'synthetic')
            self.assertEqual(context.database.provenance()['binding'], 'synthetic')

    def test_gateway_business_records_unavailable_binding_does_not_raise(self):
        with tempfile.TemporaryDirectory() as tmp:
            host, first, state = prepared_capture(tmp)
            first.unlink()
            from data_gateway.service import Gateway
            gateway = Gateway(host.catalog, data_sources=host.data_sources)
            response = gateway._business_records('weather', 'find')
            self.assertEqual(response['status'], 'unavailable')
            self.assertEqual(response['gaps'][0]['reason'], 'binding_unavailable')
            self.assertEqual(response['gaps'][0]['message'], 'sqlite 绑定不可用')
            saved = json.loads((state / 'providers/grid-default/active-binding.json').read_text())
            self.assertEqual(saved['name'], 'sqlite')


def startup_files(root):
    """Separate gateway.json sqlite from the sqlite binding files. Repo root is temporary."""
    root = Path(root)
    gateway_db = root / 'gateway.sqlite'
    binding_db = root / 'binding.sqlite'
    with sqlite3.connect(gateway_db) as db:
        db.execute('CREATE TABLE MARKER(ID TEXT)')
        db.execute('INSERT INTO MARKER VALUES(?)', ('GATEWAY',))
    with sqlite3.connect(binding_db) as db:
        db.execute('CREATE TABLE ITEMS(ID TEXT)')
        db.execute('INSERT INTO ITEMS VALUES(?)', ('ONE',))
    suite = root / 'suite'
    suite.mkdir()
    data = suite / 'data.sqlite'
    metadata = suite / 'metadata.sqlite'
    with sqlite3.connect(data) as db:
        db.execute('CREATE TABLE ITEMS(ID TEXT)')
        db.execute('INSERT INTO ITEMS VALUES(?)', ('TWO',))
    with sqlite3.connect(metadata) as db:
        db.execute('CREATE TABLE ITEMS(ID TEXT)')
    from grid_database.binding import logical_sqlite_hash
    report_dir = root / 'docs/validation/synthetic-research-suite-20261111'
    report_dir.mkdir(parents=True)
    (report_dir / 'report.json').write_text(json.dumps({
        'status': 'passed', 'directory': str(suite), 'origin': 'synthetic',
        'logical_hashes': {
            'metadata.sqlite': logical_sqlite_hash(metadata),
            'data.sqlite': logical_sqlite_hash(data),
        },
    }))
    config_dir = root / 'config'
    config_dir.mkdir()
    (config_dir / 'gateway.database.sqlite.json').write_text(json.dumps({'database': {
        'driver': 'sqlite', 'origin': 'source', 'source_id': 'local-business-copy',
        'schemas': ['main'], 'data_path': str(binding_db), 'metadata_path': str(binding_db),
    }}))
    state = root / 'state'
    state.mkdir()
    host = host_for(root, {
        'driver': 'sqlite', 'origin': 'source', 'source_id': 'gateway-json',
        'schemas': ['main'], 'data_path': str(gateway_db), 'metadata_path': str(gateway_db),
    })
    return host, state, binding_db, gateway_db


class StartupBindingTests(unittest.TestCase):
    def test_startup_prepares_the_default_binding_and_keeps_the_opened_object(self):
        import inspect
        from data_gateway.server import attach_startup_binding, create_server
        source = inspect.getsource(create_server)
        self.assertLess(source.index('attach_startup_binding('), source.index('ToolsetManagement('))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            host, state, binding_db, gateway_db = startup_files(root)
            store = attach_startup_binding(host, state)
            self.assertIs(host.data_sources.binding_store, store)
            active_path = state / 'providers/grid-default/active-binding.json'
            self.assertEqual(json.loads(active_path.read_text()), {'name': 'sqlite', 'generation': 1})
            opened = host.data_sources.open_primary()
            self.assertEqual(opened.provenance()['binding'], 'sqlite')
            self.assertEqual(opened.source_id, 'local-business-copy')
            self.assertEqual(opened.driver.data_path, binding_db.resolve())
            self.assertNotEqual(opened.driver.data_path, gateway_db.resolve())
            store.switch('synthetic')
            current = host.data_sources.open_primary()
            self.assertEqual(current.provenance()['binding'], 'synthetic')
            self.assertEqual(opened.provenance()['binding'], 'sqlite')
            self.assertIsNot(opened, current)
            dameng_root = root / 'dameng'
            dameng_root.mkdir()
            dameng_state = dameng_root / 'state'
            dameng_state.mkdir()
            dameng = host_for(dameng_root, {
                'driver': 'dameng', 'origin': 'source', 'source_id': 'internal-service-copy',
                'schemas': ['SG_DATACENTER'], 'credentials_file': 'missing-credentials.json',
            })
            self.assertIs(attach_startup_binding(dameng, dameng_state), dameng.data_sources.binding_store)
            self.assertEqual(
                json.loads((dameng_state / 'providers/grid-default/active-binding.json').read_text()),
                {'name': 'dameng', 'generation': 1})
            bus_root = root / 'bus'
            bus_root.mkdir()
            bus = host_for(bus_root, None, data_backend='service_bus')
            self.assertIsNone(attach_startup_binding(bus, bus_root / 'state'))
            self.assertIsNone(bus.data_sources.binding_store)

    def test_startup_keeps_an_unavailable_sqlite_binding(self):
        from data_gateway.server import attach_startup_binding
        from data_gateway.source_errors import SourceError
        with tempfile.TemporaryDirectory() as tmp:
            host, state, binding_db, gateway_db = startup_files(tmp)
            active_path = state / 'providers/grid-default/active-binding.json'
            active_path.parent.mkdir(parents=True)
            active_path.write_text(json.dumps({'name': 'sqlite', 'generation': 4}) + '\n')
            binding_db.unlink()
            before = active_path.read_bytes()
            attach_startup_binding(host, state)
            self.assertEqual(active_path.read_bytes(), before)
            self.assertTrue(gateway_db.is_file())
            try:
                backend = host.data_sources.open_primary()
            except SourceError as error:
                self.assertEqual(error.reason, 'binding_unavailable')
                self.assertEqual(str(error), 'sqlite 绑定不可用')
            else:
                self.fail(f'gateway database returned: {backend.driver.data_path}')

    def test_startup_resolves_the_repository_root_when_the_gateway_file_is_in_config(self):
        from data_gateway.server import attach_startup_binding
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_dir = root / 'config'
            config_dir.mkdir()
            binding_db = root / 'binding.sqlite'
            gateway_db = root / 'gateway.sqlite'
            with sqlite3.connect(binding_db) as db:
                db.execute('CREATE TABLE ITEMS(ID TEXT)')
                db.execute('INSERT INTO ITEMS VALUES(?)', ('ONE',))
            with sqlite3.connect(gateway_db) as db:
                db.execute('CREATE TABLE MARKER(ID TEXT)')
                db.execute('INSERT INTO MARKER VALUES(?)', ('GATEWAY',))
            (config_dir / 'gateway.database.sqlite.json').write_text(json.dumps({'database': {
                'driver': 'sqlite', 'origin': 'source', 'source_id': 'local-business-copy',
                'schemas': ['main'], 'data_path': str(binding_db), 'metadata_path': str(binding_db),
            }}))
            gateway_path = config_dir / 'gateway.json'
            gateway_path.write_text(json.dumps({
                'data_backend': 'database',
                'database': {
                    'driver': 'sqlite', 'origin': 'source', 'source_id': 'gateway-json',
                    'schemas': ['main'], 'data_path': str(gateway_db), 'metadata_path': str(gateway_db),
                },
                'measurement': {'mode': 'disabled'},
                'toolset_sources': [p for p in sources() if not Path(p).stem.startswith('epri_')],
                'limits': {'cache_path': None},
            }))
            host = InstanceContext.from_file(gateway_path)
            self.assertEqual(host.catalog.root.name, 'config')
            state = root / 'state'
            state.mkdir()
            store = attach_startup_binding(host, state)
            self.assertEqual(store.repo_root.resolve(), root.resolve())
            self.assertNotEqual(store.repo_root.resolve(), host.catalog.root.resolve())
            opened = host.data_sources.open_primary()
            self.assertEqual(opened.provenance()['binding'], 'sqlite')
            self.assertTrue(store.active()['available'])
            self.assertEqual(opened.source_id, 'local-business-copy')
            self.assertEqual(opened.driver.data_path, binding_db.resolve())
            self.assertNotEqual(opened.driver.data_path, gateway_db.resolve())

    def test_missing_or_malformed_active_file_is_binding_unavailable(self):
        from data_gateway.source_errors import SourceError
        with tempfile.TemporaryDirectory() as tmp:
            host, state, _binding_db, gateway_db = startup_files(tmp)
            host.data_sources.attach_binding_store(state, Path(tmp))
            host.data_sources.binding_store.prepare(defaults={'name': 'sqlite'})
            active_path = state / 'providers/grid-default/active-binding.json'
            active_path.write_text('{', encoding='utf-8')
            with self.assertRaises(SourceError) as raised:
                host.data_sources.open_primary()
            self.assertEqual(raised.exception.reason, 'binding_unavailable')
            self.assertEqual(str(raised.exception), '未保存活动绑定')
            self.assertEqual(active_path.read_text(encoding='utf-8'), '{')
            self.assertTrue(gateway_db.is_file())
            active_path.unlink()
            with self.assertRaises(SourceError) as raised:
                host.data_sources.open_primary()
            self.assertEqual(raised.exception.reason, 'binding_unavailable')
            self.assertEqual(str(raised.exception), '未保存活动绑定')
