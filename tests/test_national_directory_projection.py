import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'providers/epri-national-dispatch-bus/src'))

from epri_national_dispatch_bus.directory_projection import (
    CORE_TABLES,
    SCHEMA,
    baseline_directory_facts,
    project_directory_facts,
)
from epri_national_dispatch_bus.implementation import load
from epri_national_dispatch_bus.operations import NationalBus


class DirectoryProjectionUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.bus = NationalBus(
            {'url': 'http://fixture', 'source_fingerprint': 'nat-fp-1', 'state_path': self.tmp.name},
            call=lambda req, timeout: {'success': True, 'body': json.dumps({'code': '200', 'data': {'count': 0, 'values': []}})},
        )

    def test_discover_national_bus_emits_core_types_and_relations(self):
        data = self.bus.discover()
        facts = project_directory_facts('discover_national_bus', {}, data, bus=self.bus)
        self.assertIsNotNone(facts)
        self.assertEqual(facts['schema'], SCHEMA)
        self.assertEqual(facts['source_instance'], 'nat-fp-1')
        by_code = {t['object_type']: t for t in facts['object_types']}
        self.assertEqual(len(by_code), len(CORE_TABLES))
        self.assertEqual(by_code['0101']['source_table'], 'SG_CON_PWRGRID_B')
        self.assertEqual(
            by_code['0101']['relations'],
            [{'relation': 'parent_grid', 'source_field': 'PARENT_ID', 'target_object_types': ['0101']}],
        )
        self.assertEqual(by_code['1101']['label'], '发电机')
        self.assertEqual(by_code['1101']['relations'][0]['target_object_types'], ['0111'])

    def test_discover_national_bus_with_business_resolution_emits_object_and_metric(self):
        data = {
            'source_fingerprint': 'nat-fp-1',
            'business_resolution': {
                'object_table': 'SG_CON_PWRGRID_B',
                'object': {'id': '113715892751499265', 'name': '华北电网', 'table': 'SG_CON_PWRGRID_B'},
                'metric': {'MEAS_ID': '20102', 'NAME_CHN': '电网发受有功', 'DESCR': '调度口径', 'TABLE_NAME_ENG': 'SG_CON_PWRGRID_B'},
            },
        }
        facts = project_directory_facts('discover_national_bus', {'business_goal': '负荷'}, data, bus=self.bus)
        self.assertEqual(len(facts['objects']), 1)
        obj = facts['objects'][0]
        self.assertEqual(obj['object_ref'], {'source_instance': 'nat-fp-1', 'object_type': '0101', 'object_id': '113715892751499265'})
        self.assertFalse(obj['candidate'])
        self.assertEqual(facts['metrics'][0]['measurement_id'], '20102')
        self.assertEqual(facts['metrics'][0]['measurement_object_type'], '0101')

    def test_discover_national_measurements_maps_tables_to_canonical_codes(self):
        data = self.bus.measurements().discover()
        facts = project_directory_facts('discover_national_measurements', {}, data, bus=self.bus)
        by_table = {t['source_table']: t for t in facts['object_types']}
        self.assertEqual(by_table['SG_CON_PWRGRID_B']['object_type'], '0101')
        self.assertEqual(by_table['SG_DEV_GENERATOR_B']['object_type'], '1101')

    def test_search_national_directory_tables_types_and_metrics(self):
        tables_facts = project_directory_facts(
            'search_national_directory',
            {'kind': 'tables'},
            {
                'rows': [
                    {'TABLE_NAME_ENG': 'SG_CON_PWRGRID_B', 'TABLE_NAME_CHN': '电网基本信息表', 'OBJECT_CODE': '0101'},
                    {'TABLE_NAME_ENG': 'SG_CON_PWRGRID_H', 'TABLE_NAME_CHN': '电网历史表', 'OBJECT_CODE': '0101'},
                    {'TABLE_NAME_ENG': 'SG_DEV_BREAKER_B', 'TABLE_NAME_CHN': '断路器基本信息', 'OBJECT_CODE': '1205'},
                ],
                'codes': [{}, {}, {'OBJECT_CODE': '1205'}],
            },
            bus=self.bus,
        )
        codes = {t['object_type']: t for t in tables_facts['object_types']}
        self.assertIn('0101', codes)
        self.assertIn('1205', codes)
        self.assertEqual(codes['1205']['label'], '断路器')

        types_facts = project_directory_facts(
            'search_national_directory',
            {'kind': 'types'},
            {
                'rows': [{'CODE': '0101', 'NAME_CHN': '电网', 'NAME_ENG': 'PWRGRID', 'CATEGORY': 'CON'}],
                'codes': [{'CODE': '0101'}],
            },
            bus=self.bus,
        )
        t0 = types_facts['object_types'][0]
        self.assertEqual(t0['source_table'], 'SG_CON_PWRGRID_B')
        self.assertIn('电网与厂站对象', t0['description'])

        metrics_facts = project_directory_facts(
            'search_national_directory',
            {'kind': 'metrics'},
            {
                'rows': [{'MEAS_ID': '20102', 'OBJ_ID': '0101', 'NAME_CHN': '电网发受有功', 'DESCR': '实时值', 'TABLE_NAME_ENG': 'SG_CON_PWRGRID_B', 'TABLE_NAME_CHN': '电网基本信息'}],
                'codes': [{'MEAS_ID': '20102', 'OBJ_ID': '0101'}],
            },
            bus=self.bus,
        )
        self.assertEqual(metrics_facts['metrics'][0]['measurement_id'], '20102')
        self.assertEqual(metrics_facts['metrics'][0]['measurement_object_type'], '0101')
        self.assertEqual(metrics_facts['object_types'][0]['object_type'], '0101')

    def test_query_national_model_records_uses_codes_and_emits_relations(self):
        facts = project_directory_facts(
            'query_national_model_records',
            {'domain': 'generation', 'table': 'SG_DEV_GENERATOR_B', 'page_index': 1},
            {
                'rows': [{'ID': '#1', 'NAME': '大唐1号机', 'ST_ID': '大唐电厂'}],
                'codes': [{'ID': 'gen-1', 'ST_ID': 'plant-9'}],
                'next_page': None,
            },
            bus=self.bus,
        )
        self.assertEqual(facts['object_types'][0]['object_type'], '1101')
        obj = facts['objects'][0]
        self.assertEqual(obj['object_ref'], {'source_instance': 'nat-fp-1', 'object_type': '1101', 'object_id': 'gen-1'})
        self.assertFalse(obj['candidate'])
        self.assertEqual(
            obj['relations'],
            [{'relation': 'station', 'field': 'ST_ID', 'target_object_types': ['0111'], 'target_object_id': 'plant-9', 'table': 'SG_DEV_GENERATOR_B'}],
        )

        # Page > 1 should not emit bounded object discovery facts; page 1 > 25 rows samples up to MAX_OBJECT_ROWS
        self.assertIsNone(
            project_directory_facts(
                'query_national_model_records',
                {'domain': 'generation', 'table': 'SG_DEV_GENERATOR_B', 'page_index': 2},
                {'rows': [{'ID': 'gen-2', 'NAME': '2号机'}], 'codes': [{'ID': 'gen-2'}], 'next_page': None},
                bus=self.bus,
            )
        )
        many_rows = [{'ID': f'g-{i}', 'NAME': f'G{i}'} for i in range(40)]
        sampled = project_directory_facts(
            'query_national_model_records',
            {'domain': 'generation', 'table': 'SG_DEV_GENERATOR_B', 'page_index': 1},
            {'rows': many_rows, 'codes': many_rows, 'next_page': 2},
            bus=self.bus,
        )
        self.assertIsNotNone(sampled)
        self.assertEqual(sampled['object_types'][0]['object_type'], '1101')
        self.assertEqual(len(sampled['objects']), 25)
        self.assertTrue(all(o['candidate'] is True for o in sampled['objects']))

    def test_section_declares_and_projects_grid_relation(self):
        facts = baseline_directory_facts(bus=self.bus)
        by_code = {t['object_type']: t for t in facts['object_types']}
        self.assertEqual(
            by_code['0401']['relations'],
            [{'relation': 'grid', 'source_field': 'GRID_ID', 'target_object_types': ['0101']}],
        )
        projected = project_directory_facts(
            'query_national_model_records',
            {'domain': 'container', 'table': 'SG_CON_SECTION_B', 'page_index': 1},
            {
                'rows': [{'ID': '04011400000001', 'NAME': '长久三回', 'GRID_ID': '山西电网'}],
                'codes': [{'ID': '04011400000001', 'GRID_ID': '0101140000'}],
                'next_page': 2,
            },
            bus=self.bus,
        )
        self.assertIsNotNone(projected)
        self.assertEqual(projected['object_types'][0]['object_type'], '0401')
        obj = projected['objects'][0]
        self.assertEqual(
            obj['relations'],
            [{'relation': 'grid', 'field': 'GRID_ID', 'target_object_types': ['0101'], 'target_object_id': '0101140000', 'table': 'SG_CON_SECTION_B'}],
        )

    def test_read_national_result_first_cursor_projects_objects_only_for_non_aggregate_base_table(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            def call(req, timeout):
                sql = req.get('params', {}).get('sql', '')
                if 'SG_META_PROPERTY' in sql:
                    vals = [{'PROPERTY_NAME_ENG': {'value': c}, 'DATA_TYPE': {'value': 'VARCHAR'}} for c in ('ID', 'NAME', 'PARENT_ID')]
                    return {'success': True, 'body': json.dumps({'code': '200', 'data': {'count': len(vals), 'values': vals}})}
                return {'success': True, 'body': json.dumps({'code': '200', 'data': {'count': 0, 'values': []}})}
            bus = NationalBus({'url': 'http://fixture', 'source_fingerprint': 'nat-fp-read', 'state_path': tmpdir}, call=call)
            plan = bus.prepare_records('SG_CON_PWRGRID_B', ['ID', 'NAME', 'PARENT_ID'], domain='container')
            job_id = plan['job_id']
            res = project_directory_facts(
                'read_national_result',
                {'job_id': job_id, 'limit': 20},
                {
                    'job_id': job_id,
                    'rows': [{'ID': '#row1', 'NAME': '华北电网', 'PARENT_ID': '国网'}],
                    'source_codes': [{'ID': 'grid-hb', 'PARENT_ID': 'grid-sg'}],
                    'next_cursor': None,
                },
                bus=bus,
            )
            self.assertEqual(res['object_types'][0]['object_type'], '0101')
            self.assertEqual(res['objects'][0]['object_ref']['object_id'], 'grid-hb')
            self.assertEqual(res['objects'][0]['relations'][0]['target_object_id'], 'grid-sg')
            self.assertIsNone(
                project_directory_facts(
                    'read_national_result',
                    {'job_id': job_id, 'cursor': 'abc', 'limit': 20},
                    {'job_id': job_id, 'rows': [{'ID': 'grid-hb', 'NAME': '华北电网'}], 'source_codes': [{'ID': 'grid-hb'}]},
                    bus=bus,
                )
            )

    def test_implementation_handler_attaches_provenance_without_mutating_data(self):
        settings = SimpleNamespace(tool_connections={
            'epri-national-dispatch-bus': {
                'url': 'http://fixture',
                'token_file': __file__,
                'source_fingerprint': 'nat-fp-impl',
                'state_path': self.tmp.name,
            }
        })
        gateway = SimpleNamespace(catalog=SimpleNamespace(settings=settings))
        contract_path = Path(__file__).resolve().parents[1] / 'providers/epri-national-dispatch-bus/contracts/national_service_discovery.json'
        contract = json.loads(contract_path.read_text())
        bindings = load(gateway, contract)
        discover_tool = next(t for t in bindings.values() if t.name == 'discover_national_bus')
        res = asyncio.run(discover_tool.fn())
        self.assertEqual(res['status'], 'ok')
        self.assertEqual(res['provenance']['directory_facts']['schema'], SCHEMA)
        self.assertEqual(res['provenance']['directory_facts']['source_instance'], 'nat-fp-impl')
        self.assertNotIn('directory_facts', res['data'])

    def test_baseline_directory_facts_does_not_contact_source(self):
        calls = []
        bus = NationalBus(
            {'url': 'http://fixture', 'source_fingerprint': 'nat-fp-base', 'state_path': self.tmp.name},
            call=lambda req, timeout: calls.append(req) or {},
        )
        facts = baseline_directory_facts(bus=bus)
        self.assertEqual(calls, [])
        self.assertEqual(facts['schema'], SCHEMA)
        self.assertEqual(facts['source_instance'], 'nat-fp-base')
        self.assertEqual(len(facts['object_types']), len(CORE_TABLES))
        by_code = {t['object_type']: t for t in facts['object_types']}
        self.assertEqual(by_code['0101']['source_table'], 'SG_CON_PWRGRID_B')
        self.assertEqual(by_code['0101']['relations'][0]['source_field'], 'PARENT_ID')

    def test_server_exposes_gateway_directory_facts_resource(self):
        from data_gateway.server import create_server
        from data_gateway.service import Gateway
        cfg_path = Path(self.tmp.name) / 'gw.json'
        state_dir = Path(self.tmp.name) / 'nat-state'
        contracts_dir = Path(__file__).resolve().parents[1] / 'providers/epri-national-dispatch-bus/contracts'
        cfg_path.write_text(json.dumps({
            'limits': {'cache_path': None},
            'toolset_sources': [str(contracts_dir / 'national_service_discovery.json')],
            'tool_connections': {
                'epri-national-dispatch-bus': {
                    'url': 'http://fixture',
                    'token_file': __file__,
                    'source_fingerprint': 'nat-fp-server-res',
                    'state_path': str(state_dir),
                },
            },
        }))
        server = create_server(Gateway.from_file(cfg_path))

        async def run():
            resources = await server.list_resources()
            self.assertIn('gateway://directory-facts/v1', {str(r.uri) for r in resources})
            rules = list(await server.read_resource('gateway://source-access/v1'))
            policy = json.loads(rules[0].content)
            self.assertEqual(policy['schema'], 'gateway-source-access/1')
            self.assertIn('discover_national_bus', policy['protected_tools'])
            self.assertNotIn('fetch_national_measurements', policy['protected_tools'])
            contents = list(await server.read_resource('gateway://directory-facts/v1'))
            payload = json.loads(contents[0].content)
            self.assertEqual(payload['schema'], SCHEMA)
            self.assertEqual(payload['source_instance'], 'nat-fp-server-res')
            self.assertEqual(len(payload['object_types']), len(CORE_TABLES))

        asyncio.run(run())


if __name__ == '__main__':
    unittest.main()


def test_metric_projection_uses_object_code_without_losing_source_table():
    for table in ('SG_DEV_GENERATOR_B', ''):
        facts = project_directory_facts(
            'search_national_directory', {'kind': 'metrics'},
            {'rows': [{'NAME_CHN': '含低压分布式口径发受电有功功率', 'OBJ_ID': '电网',
                       'MEAS_ID': '51032001', 'TABLE_NAME_ENG': table}],
             'codes': [{'OBJ_ID': '0101'}]},
        )
        metric = facts['metrics'][0]
        assert metric['measurement_object_type_label'] == '电网'
        assert (metric.get('source_table') or '') == table
        grid = facts['object_types'][0]
        assert (grid['object_type'], grid['label'], grid['source_table']) == ('0101', '电网', 'SG_CON_PWRGRID_B')
        assert {r['source_field'] for r in grid['relations']} == {'PARENT_ID'}


def test_measurement_routes_match_object_directory():
    from epri_national_dispatch_bus.measurements import METHOD_OBJECT_CODE, ROUTES
    from epri_national_dispatch_bus.directory_projection import CORE_TABLES
    assert METHOD_OBJECT_CODE['ConverterConMeasure'] == '0154'
    assert METHOD_OBJECT_CODE['TransformerWindDevMeasure'] == '1312'
    assert METHOD_OBJECT_CODE == {m: CORE_TABLES[t]['object_type'] for m, (_, t) in ROUTES.items()}


def test_batch_discovery_projects_only_resolved_metrics():
    facts = project_directory_facts('discover_national_bus', {}, {
        'business_resolutions': [
            {'object_table': 'SG_CON_PWRGRID_B', 'metric': {'MEAS_ID': '51032001', 'NAME_CHN': '发受电有功功率'}},
            {'object_table': 'SG_CON_PWRGRID_B', 'metric_candidates': [{'MEAS_ID': 'other', 'NAME_CHN': '候选'}]},
        ]})
    assert [m['measurement_id'] for m in facts['metrics']] == ['51032001']
