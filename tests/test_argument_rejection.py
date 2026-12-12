import asyncio
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from data_gateway.contracts import ArgumentRejection, gap, result, subquery_gaps, unique_near_name, unique_table_ref
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver, Table
from data_gateway.semantic_catalog import SemanticCatalog
from data_gateway.default_toolsets.operation.implementation import query_database_series
from data_gateway.default_toolsets.table_access.implementation import describe_source_table, query_source_records
from data_gateway.default_toolsets.table_access.operations import Operations
from data_gateway.toolset_registry import ExecutionBinding, ToolDefinition
from data_gateway.toolset_runtime import RegisteredTool, ToolsetRuntime


ASSETS = Path(__file__).resolve().parents[1] / 'src/data_gateway/assets/toolsets/defaults'


class NameSuggestionTests(unittest.TestCase):
    def test_only_one_spelling_is_suggested(self):
        self.assertEqual(unique_near_name('ab', ['AB']), 'AB')
        self.assertIsNone(unique_near_name('bb', ['AB', 'CB']))
        self.assertIsNone(unique_near_name('AB', ['AB']))
        self.assertEqual(unique_table_ref('OBJECS', [('main.OBJECTS', 'OBJECTS')]), 'main.OBJECTS')
        self.assertEqual(unique_table_ref('OTHER.OBJECTS', [('main.OBJECTS', 'OBJECTS')]), 'main.OBJECTS')
        self.assertIsNone(unique_table_ref('OTHER.OBJECTS', [('a.OBJECTS', 'OBJECTS'), ('b.OBJECTS', 'OBJECTS')]))
        self.assertEqual(unique_table_ref('SG_CON_PWRGRID_S_WIND', [
            ('SG_DATACENTER.SG_CON_PWRGRID_S_DWIND', 'SG_CON_PWRGRID_S_DWIND'),
            ('SG_DATACENTER.SG_CON_PWRGRID_S_DSOLAR', 'SG_CON_PWRGRID_S_DSOLAR'),
        ]), 'SG_DATACENTER.SG_CON_PWRGRID_S_DWIND')

    def test_published_tool_text_states_the_rejection_rules(self):
        source = json.loads((ASSETS / 'source_records.json').read_text())
        tables = json.loads((ASSETS / 'table_access.json').read_text())
        query = next(item for item in source['tools'] if item['name'] == 'query_source_records')
        described = next(item for item in tables['tools'] if item['name'] == 'describe_source_table')
        series = json.loads((ASSETS / 'source_measurement.json').read_text())
        measured = next(item for item in series['tools'] if item['name'] == 'query_database_series')
        self.assertEqual(query['description'], query_source_records.__doc__)
        self.assertEqual(query['contract']['description'], query_source_records.__doc__)
        self.assertEqual(described['description'], describe_source_table.__doc__)
        self.assertEqual(described['contract']['description'], describe_source_table.__doc__)
        self.assertEqual(measured['description'], query_database_series.__doc__)
        self.assertEqual(measured['contract']['description'], query_database_series.__doc__)
        self.assertIn('不接受前导“-”', query_source_records.__doc__)
        self.assertIn('不会被改写后执行', query_source_records.__doc__)
        self.assertIn('未声明的顶层参数名在执行前拒绝', query_source_records.__doc__)
        self.assertIn('ambiguous_data_source', query_database_series.__doc__)
        self.assertIn('describe_data_table', describe_source_table.__doc__)
        self.assertIn('readable 为 true', describe_source_table.__doc__)


class RecordRejectionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'data.sqlite'
        with sqlite3.connect(self.path) as connection:
            connection.execute('CREATE TABLE OBJECTS (ID TEXT PRIMARY KEY, NAME TEXT, VALUE TEXT)')
            connection.executemany('INSERT INTO OBJECTS VALUES (?,?,?)', [('001', '北京', '1'), ('002', '河北', '2'), ('003', '天津', '3')])
            connection.execute('CREATE TABLE AB (ID TEXT)')
            connection.execute('CREATE TABLE CB (ID TEXT)')
            connection.execute('CREATE TABLE SG_CON_PWRGRID_S_DWIND (ID TEXT)')
            connection.execute("INSERT INTO SG_CON_PWRGRID_S_DWIND VALUES ('wind-row')")
            connection.execute('CREATE TABLE SG_CON_PWRGRID_S_DSOLAR (ID TEXT)')
        self.backend = DatabaseBackend(SQLiteDriver(self.path), schemas=['main'])

    def _reject(self, *args, **kwargs):
        with self.assertRaises(ArgumentRejection) as caught:
            self.backend.query_records(*args, **kwargs)
        self.assertFalse(caught.exception.scope['executed'])
        return caught.exception

    def test_descending_marker_is_rejected_without_reading(self):
        self.backend.query_records('OBJECTS', limit=1)
        seen = []
        original = self.backend.driver.session

        def watching():
            base = original()

            class Proxy:
                def __enter__(self):
                    self.base = base.__enter__()
                    return self

                def __exit__(self, exc_type, exc, tb):
                    return base.__exit__(exc_type, exc, tb)

                def read(self, sql, parameters=(), max_rows=1000):
                    seen.append(sql)
                    return self.base.read(sql, parameters, max_rows)

            return Proxy()

        self.backend.driver.session = watching
        try:
            rejected = self._reject('OBJECTS', order_by=['-ID', 'NAME'])
        finally:
            self.backend.driver.session = original
        self.assertEqual(seen, [])
        self.assertEqual(rejected.scope['path'], '/order_by/0')
        self.assertEqual(rejected.scope['value'], '-ID')
        self.assertEqual(rejected.scope['example'], ['ID', 'NAME'])
        self.assertTrue(rejected.scope['correctable'])
        self.assertIn('不接受前导', str(rejected))
        self.assertEqual([row['ID'] for row in self.backend.query_records('OBJECTS', order_by=['ID'])['rows']], ['001', '002', '003'])

    def test_unknown_field_reports_its_path_and_one_suggestion(self):
        rejected = self._reject('OBJECTS', filters={'NOPE': 'x'})
        self.assertEqual(rejected.scope['path'], '/filters/NOPE')
        self.assertEqual(rejected.scope['value'], 'NOPE')
        self.assertFalse(rejected.scope['correctable'])
        column = self._reject('OBJECTS', columns=['VALU'])
        self.assertEqual(column.scope['path'], '/columns/0')
        self.assertEqual(column.scope['suggestion'], 'VALUE')
        self.assertNotIn('001', str(column))

    def test_near_table_is_named_and_not_queried(self):
        rejected = self._reject('SG_CON_PWRGRID_S_WIND')
        self.assertEqual(rejected.scope['path'], '/table')
        self.assertEqual(rejected.scope['suggestion'], 'main.SG_CON_PWRGRID_S_DWIND')
        self.assertTrue(rejected.scope['correctable'])
        self.assertNotIn('wind-row', str(rejected))
        ambiguous = self._reject('BB')
        self.assertIsNone(ambiguous.scope.get('suggestion'))
        self.assertFalse(ambiguous.scope['correctable'])
        self.assertIn('没有唯一的表名改法', str(ambiguous))
        catalog = SemanticCatalog(self.backend)
        with self.assertRaises(ArgumentRejection) as described:
            catalog.describe('SG_CON_PWRGRID_S_WIND')
        self.assertEqual(described.exception.scope['suggestion'], 'main.SG_CON_PWRGRID_S_DWIND')
        self.assertFalse(described.exception.scope['executed'])
        self.assertNotIn('wind-row', str(described.exception))

    def test_unique_case_still_reads_the_catalog_spelling(self):
        result = self.backend.query_records('objects', order_by=['id'], limit=1)
        self.assertEqual(result['table'], 'main.OBJECTS')
        self.assertEqual(result['rows'][0]['ID'], '001')

    def test_ambiguous_physical_name_lists_matches(self):
        self.backend._tables = [Table('SG_DATACENTER', 'OBJECTS', '"data"."A"'), Table('SG_OTHER', 'OBJECTS', '"data"."B"')]
        self.backend._catalog_identity = (self.backend.binding, self.backend.origin, self.backend.source_id, self.backend.driver.cache_identity())
        with self.assertRaises(ArgumentRejection) as caught:
            self.backend.require_physical_table('OBJECTS')
        self.assertEqual(caught.exception.scope['example'], ['SG_DATACENTER.OBJECTS', 'SG_OTHER.OBJECTS'])
        self.assertFalse(caught.exception.scope['correctable'])
        self.assertFalse(caught.exception.scope['executed'])


class DeclaredTableTests(unittest.TestCase):
    def test_physical_tool_rejects_a_declaration_without_reading_it(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / 'db.sqlite'
        with sqlite3.connect(path) as connection:
            connection.executescript('''
                CREATE TABLE GRID (ID TEXT PRIMARY KEY);
                INSERT INTO GRID VALUES ('g1');
                CREATE TABLE SG_META_TABLE (TABLE_NAME_ENG TEXT, TABLE_NAME_CHN TEXT, OBJECT_CODE TEXT, EFFECT_FLAG TEXT, NOTES TEXT);
                INSERT INTO SG_META_TABLE VALUES ('PARAMS', '线路电气参数', '1200', 'Y', '尚未导入');
                CREATE TABLE SG_META_PROPERTY (TABLE_NAME_ENG TEXT, PROPERTY_NAME_ENG TEXT, PROPERTY_NAME_CHN TEXT, EFFECT_FLAG TEXT, NOTES TEXT);
                INSERT INTO SG_META_PROPERTY VALUES ('PARAMS', 'X', '短路阻抗', 'Y', '单位：欧姆');
            ''')
        backend = DatabaseBackend(SQLiteDriver(path), schemas=['main'])

        class Host(Operations):
            def __init__(self):
                from types import SimpleNamespace
                self.catalog = SimpleNamespace(settings=SimpleNamespace(metadata_database=None))
                self.database = self.metadata_database = backend
                self.source_access = None

        with self.assertRaises(ArgumentRejection) as caught:
            Host().describe_source_table('main.PARAMS')
        scope = caught.exception.scope
        self.assertEqual(scope['path'], '/table')
        self.assertFalse(scope['executed'])
        self.assertFalse(scope['correctable'])
        self.assertEqual(scope['next_action'], {'tool': 'describe_data_table', 'arguments': {'table': 'main.PARAMS'}})
        self.assertIn('没有可读物理表', str(caught.exception))
        self.assertEqual(backend.query_records('GRID')['rows'], [{'ID': 'g1'}])


class ToolCallRejectionTests(unittest.TestCase):
    def test_unknown_tool_and_parameter_do_not_call_the_handler(self):
        from mcp.server.fastmcp.exceptions import ToolError

        called = []
        output = {'type': 'object'}
        binding = ExecutionBinding('local', 'data_gateway.local:missing')

        def definition(name, schema):
            return ToolDefinition(name, name, 'records', 'read', schema, output, binding)

        query_schema = {
            'type': 'object', 'additionalProperties': False, 'required': ['table'],
            'properties': {'table': {'type': 'string'}, 'order_by': {'type': 'array'}, 'columns': {'type': 'array'}},
        }
        probe_schema = {
            'type': 'object', 'additionalProperties': False,
            'properties': {'ab': {'type': 'string'}, 'cb': {'type': 'string'}},
        }
        runtime = ToolsetRuntime.__new__(ToolsetRuntime)
        runtime.max_seconds = 5
        runtime.tools = {
            'query_source_records': RegisteredTool(definition('query_source_records', query_schema), lambda **kwargs: called.append(kwargs)),
            'describe_source_table': RegisteredTool(definition('describe_source_table', query_schema), lambda **kwargs: called.append(kwargs)),
            'ab': RegisteredTool(definition('ab', probe_schema), lambda **kwargs: called.append(kwargs)),
            'cb': RegisteredTool(definition('cb', probe_schema), lambda **kwargs: called.append(kwargs)),
            'probe': RegisteredTool(definition('probe', probe_schema), lambda **kwargs: called.append(kwargs)),
        }
        runtime.published = set(runtime.tools)

        async def exercise():
            with self.assertRaises(ToolError) as unknown:
                await runtime.call('query_source_record', {'table': 'T'})
            with self.assertRaises(ToolError) as folded:
                await runtime.call('Query_Source_Records', {'table': 'T'})
            with self.assertRaises(ToolError) as parameter:
                await runtime.call('query_source_records', {'table': 'T', 'orderBy': ['DATE']})
            with self.assertRaises(ToolError) as several:
                await runtime.call('probe', {'bb': 'x'})
            with self.assertRaises(ToolError) as tools:
                await runtime.call('bb', {})
            return unknown, folded, parameter, several, tools

        unknown, folded, parameter, several, tools = asyncio.run(exercise())
        self.assertEqual(called, [])
        self.assertEqual(unknown.exception.reason, 'tool_not_available')
        self.assertIn('Unknown tool: query_source_record', str(unknown.exception))
        self.assertIn('query_source_records', str(unknown.exception))
        self.assertIn('未改写请求', str(unknown.exception))
        self.assertIn('query_source_records', str(folded.exception))
        self.assertIn('Arguments do not match registered input contract', str(parameter.exception))
        self.assertIn('path=/orderBy', str(parameter.exception))
        self.assertIn('order_by', str(parameter.exception))
        self.assertIn('没有唯一的参数名改法', str(several.exception))
        self.assertIn('没有唯一的工具名改法', str(tools.exception))
        self.assertNotIn('唯一接近的已发布工具是', str(tools.exception))

    def test_omitted_additional_properties_reject_before_the_handler(self):
        from mcp.server.fastmcp.exceptions import ToolError

        called = []
        output = {'type': 'object'}
        binding = ExecutionBinding('local', 'data_gateway.local:missing')
        source = json.loads((ASSETS / 'source_records.json').read_text())
        published = next(item for item in source['tools'] if item['name'] == 'query_source_records')['input_schema']
        self.assertNotIn('additionalProperties', published)
        open_schema = {'type': 'object', 'additionalProperties': True, 'properties': {'table': {'type': 'string'}}}
        ambiguous_schema = {'type': 'object', 'properties': {'ab': {'type': 'string'}, 'cb': {'type': 'string'}}}

        def definition(name, schema):
            return ToolDefinition(name, name, 'records', 'read', schema, output, binding)

        runtime = ToolsetRuntime.__new__(ToolsetRuntime)
        runtime.max_seconds = 5
        def accept(bucket):
            def handler(**kwargs):
                called.append((bucket, kwargs) if bucket else kwargs)
                return {}
            return handler

        runtime.tools = {
            'query_source_records': RegisteredTool(definition('query_source_records', published), accept(None)),
            'open_tool': RegisteredTool(definition('open_tool', open_schema), accept('open')),
            'probe': RegisteredTool(definition('probe', ambiguous_schema), accept('probe')),
        }
        runtime.published = set(runtime.tools)

        async def exercise():
            with self.assertRaises(ToolError) as parameter:
                await runtime.call('query_source_records', {'table': 'T', 'orderBy': ['DATE']})
            with self.assertRaises(ToolError) as folded:
                await runtime.call('query_source_records', {'table': 'T', 'Order_By': ['DATE']})
            with self.assertRaises(ToolError) as several:
                await runtime.call('query_source_records', {'table': 'T', 'orderBy': ['DATE'], 'limt': 1})
            with self.assertRaises(ToolError) as near:
                await runtime.call('probe', {'bb': 'x'})
            nested = await runtime.call('query_source_records', {'table': 'T', 'filters': {'ID': '1', 'extra': True}})
            opened = await runtime.call('open_tool', {'table': 'T', 'orderBy': ['DATE']})
            return parameter, folded, several, near, nested, opened

        parameter, folded, several, near, nested, opened = asyncio.run(exercise())
        self.assertEqual(called, [
            {'table': 'T', 'filters': {'ID': '1', 'extra': True}},
            ('open', {'table': 'T', 'orderBy': ['DATE']}),
        ])
        text = str(parameter.exception)
        self.assertIn('Arguments do not match registered input contract', text)
        self.assertIn('path=/orderBy', text)
        self.assertIn('orderBy', text)
        self.assertIn('本调用未执行', text)
        self.assertIn('input_schema.properties', text)
        self.assertIn('唯一接近的参数名是 order_by', text)
        self.assertIn('未改写请求', text)
        self.assertIn('唯一接近的参数名是 order_by', str(folded.exception))
        several_text = str(several.exception)
        self.assertIn('path=/', several_text)
        self.assertIn('没有唯一的参数名改法', several_text)
        self.assertNotIn('唯一接近的参数名是', several_text)
        self.assertIn('没有唯一的参数名改法', str(near.exception))
        self.assertIn('接近的参数名有 ab、cb', str(near.exception))
        self.assertNotIn('唯一接近的参数名是', str(near.exception))
        self.assertIsNotNone(nested)
        self.assertIsNotNone(opened)


class SubqueryGapTests(unittest.TestCase):
    def test_error_and_unavailable_children_replace_the_wrapper(self):
        failed = result('error', gaps=[gap('ambiguous_data_source', 'Multiple data sources match; select source_id explicitly', 'database.ref')])
        outer = subquery_gaps(failed, 'database.ref', 0)
        self.assertEqual(outer[0]['reason'], 'ambiguous_data_source')
        self.assertIn('select source_id explicitly', outer[0]['message'])
        self.assertEqual(outer[0]['data_ref'], 'database.ref')
        self.assertEqual(outer[0]['scope']['query_index'], 0)
        self.assertNotIn('query_error', [item['reason'] for item in outer])

        empty = subquery_gaps(result('error'), 'database.ref', 0)
        self.assertEqual(empty[0]['reason'], 'query_error')
        self.assertEqual(empty[0]['message'], 'See this subquery result for details')

        missing = subquery_gaps(result('unavailable', gaps=[gap('no_records', 'No valid samples in requested interval', 'database.ref')]), 'database.ref', 2)
        self.assertEqual(missing[0]['reason'], 'no_records')
        self.assertEqual(missing[0]['scope']['query_index'], 2)

    def test_partial_keeps_the_summary_gap(self):
        child = result('partial', gaps=[gap('metadata_unconfirmed', 'Object/indicator meaning or unit has not been confirmed', 'ref')])
        outer = subquery_gaps(child, 'ref', 1)
        self.assertEqual(outer, [gap('query_partial', 'See this subquery result for details', 'ref', query_index=1)])
        self.assertEqual(subquery_gaps(result('ok', {'points': []}), 'ref', 0), [])
