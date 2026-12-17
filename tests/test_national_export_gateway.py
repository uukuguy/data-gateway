"""Full gateway publication and MCP chain over a synthetic source adapter."""
import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import anyio
from mcp.shared.memory import create_connected_server_and_client_session

from data_gateway.instance_context import InstanceContext
from data_gateway.server import create_server
from epri_national_dispatch_bus.operations import NationalBus


class ExportGatewayTests(unittest.TestCase):
    def test_cross_year_query_exports_through_gateway_without_refetch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            calls = []

            def source(request, timeout):
                calls.append(request)
                if request['method'] == 'getDataListBySQL':
                    table = request['params']['tablenameeng']
                    lookup = {
                        'SG_META_PROPERTY_DIC': [{'TABLE_NAME': 'SG_CON_PLANT_B', 'PROPERTY_NAME': 'PLANT_TYPE',
                                                  'DIC_CODE': 'CODE', 'DIC_NAME': 'NAME'}],
                        'SG_DIC_EXAMPLE': [{'CODE': 'synthetic-code', 'NAME': '测试类型'}],
                        'SG_META_TABLE': [{'TABLE_NAME_ENG': 'SG_CON_PWRGRID_H1_MEA_2020'}],
                        'SG_META_PROPERTY': [{'PROPERTY_NAME_ENG': name} for name in ('ID', 'MEAS_TYPE', 'DATASOURCE_ID', 'CREATE_TIME')],
                        'SG_CON_PWRGRID_H1_MEA_2020': [{'ID': 'fixture-grid', 'MEAS_TYPE': 'metric-fixture',
                            'DATASOURCE_ID': 'source-fixture', 'CREATE_TIME': '2020-12-31 23:00:00'}],
                    }
                    if table == 'SG_CON_PWRGRID_H1_MEA_2020' and request['params']['sql'].startswith('SELECT ID,CREATE_TIME '):
                        lookup[table] = [{'ID': 'fixture-grid', 'CREATE_TIME': '2020-12-31 23:00:00'}]
                    if table in lookup:
                        rows = [{k: {'value': v} for k, v in row.items()} for row in lookup[table]]
                        return {'success': True, 'body': json.dumps({'code': '200', 'data': {'count': len(rows), 'values': rows}})}
                    return {'success': True, 'body': json.dumps({'code': '200', 'data': {
                        'count': 1, 'values': [{'MEAS_ID': {'value': 'metric-fixture'},
                                             'NAME_CHN': {'value': '全口径发受电力'}, 'DESCR': {'value': ''}}]}})}
                params = request['params']
                rows = [{'time': stamp, 'value': -2.5, 'isNull': 7}
                        for stamp in range(params['startTime'], params['endTime'] + 1, params['timeSpace'] * 60000)]
                return {'success': True, 'body': {'code': 200, 'result': {
                    json.dumps({'sgDevId': 'fixture-grid'}): rows}}}

            contracts = Path(__file__).resolve().parents[1] / 'providers/epri-national-dispatch-bus/contracts'
            paths = []
            for filename in ('national_service_discovery.json', 'national_measurement_data.json', 'national_structured_query.json', 'national_file_delivery.json', 'national_delivery_runs.json'):
                document = json.loads((contracts / filename).read_text())
                document['enabled'] = True
                path = root / filename
                path.write_text(json.dumps(document))
                paths.append(str(path))
            connection = {'url': 'http://synthetic.invalid', 'token_file': str(root / 'unused'),
                          'state_path': str(root / 'provider'), 'source_fingerprint': 'synthetic-export'}
            config = root / 'gateway.json'
            config.write_text(json.dumps({'toolset_sources': paths,
                                          'tool_connections': {'epri-national-dispatch-bus': connection}}))
            gateway = InstanceContext.from_file(config)
            class FixtureBus(NationalBus):
                # Synthetic directory boundary; binding lookup and raw fetch use the source adapter.
                def query_model_records(self, *args, **kwargs):
                    return {'rows': [{'ID': 'fixture-grid', 'NAME': 'Fixture grid'}],
                            'codes': [{'ID': 'fixture-grid'}], 'reported_count': 1, 'next_page': None}
                def search_directory(self, *args, **kwargs):
                    return {'rows': [{'MEAS_ID': metric, 'NAME_CHN': name, 'TABLE_NAME_ENG': 'SG_CON_PWRGRID_B'}
                                     for metric, name in [('dispatch-fixture', '电网发受有功'), ('metric-fixture', '全口径发受电力')]],
                            'reported_count': 2, 'next_page': None}
            gateway.resource('epri-national-dispatch-bus', lambda: FixtureBus(connection, call=source))
            with patch.dict(os.environ, {'DATA_GATEWAY_STATE_DIR': str(root / 'state'),
                                        'DATA_GATEWAY_DIAGNOSTICS_PATH': str(root / 'diagnostics.jsonl'),
                                        'DATA_GATEWAY_AGGREGATE_AUTOSTART': '0',
                                        'DATA_GATEWAY_ENABLE_DERIVED_PREVIEW': '1'}):
                server = create_server(gateway)

                async def run():
                    async with create_connected_server_and_client_session(server) as session:
                        names = {tool.name for tool in (await session.list_tools()).tools}
                        self.assertIn('prepare_national_export', names)
                        self.assertIn('prepare_national_measurement_query', names)

                        async def call(name, arguments):
                            reply = await session.call_tool(name, arguments)
                            self.assertFalse(reply.isError, reply)
                            self.assertNotEqual(reply.structuredContent['status'], 'error', reply)
                            if name == 'fetch_national_measurements' and reply.structuredContent['data']['state'] == 'succeeded':
                                suggested = reply.structuredContent['provenance']['next_actions']
                                self.assertIn('prepare_national_export', [action['tool'] for action in suggested])
                            data = reply.structuredContent['data']
                            if name == 'discover_national_measurements':
                                data['next_actions'] = reply.structuredContent['provenance']['next_actions']
                            return data

                        from data_gateway.artifact_contract import ArtifactMetadata, ArtifactChunk
                        descriptor = await call('describe_gateway_contract', {'tool_name': 'read_national_artifact'})
                        declared = descriptor['toolset_metadata']['artifact_contract']
                        self.assertEqual(declared['metadata_schema'], ArtifactMetadata.model_json_schema())
                        self.assertEqual(declared['chunk_schema'], ArtifactChunk.model_json_schema())
                        task_descriptor = await call('describe_gateway_contract', {'tool_name': 'get_national_delivery'})
                        self.assertEqual(task_descriptor['toolset_metadata']['task_contract']['result_path'], 'data.task')
                        discovery = await call('prepare_slice_view', {'query': '负荷',
                            'provider_id': 'epri-national-dispatch-bus', 'object_name': 'Fixture grid',
                            'business_scope': '全口径优先', 'start_time': '2020-12-31T23:59:00+08:00',
                            'end_time': '2021-01-01T00:02:00+08:00'})
                        classified = await call('prepare_slice_view', {'query': '测试类型',
                            'provider_id': 'epri-national-dispatch-bus', 'dictionary': 'SG_DIC_EXAMPLE'})
                        self.assertEqual(classified['next_actions'][0]['arguments']['filters'],
                                         {'PLANT_TYPE': 'synthetic-code'})
                        records = await call('prepare_slice_view', {'query': '记录切片',
                            'provider_id': 'epri-national-dispatch-bus', 'table': 'SG_CON_PWRGRID_H1_MEA_2020',
                            'columns': ['ID', 'CREATE_TIME'], 'time_column': 'CREATE_TIME',
                            'start_time': '2020-12-31T23:00:00+08:00', 'end_time': '2021-01-01T00:00:00+08:00'})
                        record_check = await call(records['validation_action']['tool'], records['validation_action']['arguments'])
                        saved_record = await call(record_check['next_action']['tool'], record_check['next_action']['arguments'])
                        redirected = await call('run_slice_view', {
                            'slice_view_id': saved_record['slice_view_id'],
                            'start_time': '2020-12-31T23:00:00+08:00', 'end_time': '2020-12-31T23:30:00+08:00'})
                        self.assertEqual(redirected['next_action']['arguments']['filters'][-1]['value'],
                                         '2020-12-31 23:30:00')
                        record_job = await call(redirected['next_action']['tool'], redirected['next_action']['arguments'])
                        await call('advance_national_query', {'job_id': record_job['job_id']})
                        page = await call('read_national_result', {'job_id': record_job['job_id']})
                        self.assertEqual(page['rows'][0]['ID'], 'fixture-grid')
                        resolution = discovery['business_resolution']
                        self.assertEqual(resolution['metric']['MEAS_ID'], 'metric-fixture')
                        self.assertEqual(resolution['selected_scope'], '全社会口径')
                        action = resolution['next_actions'][0]
                        binding = await call(action['tool'], action['arguments'])
                        self.assertEqual(binding['binding_status'], 'unique_source_candidate')
                        self.assertFalse(binding['requested_window_coverage_verified'])
                        action = binding['next_actions'][0]
                        args = action['arguments']
                        lookup = discovery['slice_next_actions'][0]
                        drafted = await call(lookup['tool'], lookup['arguments'])
                        sample = drafted['sample_choices'][0]
                        sampled = await call(sample['tool'], {**sample['arguments'], 'windows': [
                            {'start_time': '2020-12-31T23:59:00+08:00', 'end_time': '2021-01-01T00:02:00+08:00'},
                        ]})
                        self.assertEqual(sampled['windows'][0]['result']['point_count'], 3)
                        validate = drafted['validation_actions'][0]
                        checked = await call(validate['tool'], validate['arguments'])
                        self.assertEqual(checked['verification']['sample_count'], 3)
                        save = checked['next_action']
                        view = await call(save['tool'], save['arguments'])
                        replay = await call(view['next_action']['tool'], view['next_action']['arguments'])
                        self.assertEqual(replay['next_action']['arguments'], {
                            k: args[k] for k in ('method', 'object_ids', 'metric_id', 'data_source_id', 'start_time', 'end_time', 'sample_minutes')
                        })
                        self.assertEqual(args['wait_seconds'], 15)
                        self.assertEqual(args['inline_limit'], 20)
                        self.assertTrue(args['background_if_incomplete'])
                        prepared = await call(replay['next_action']['tool'], replay['next_action']['arguments'])
                        fetched = await call('fetch_national_measurements', {'job_id': prepared['job_id']})
                        self.assertEqual(fetched['state'], 'succeeded')
                        self.assertEqual(fetched['point_count'], 3)
                        self.assertEqual(prepared['task']['kind'], 'measurement_query')
                        self.assertEqual(fetched['task']['progress']['completed'], fetched['total_shards'])
                        self.assertTrue(fetched['task']['execution_complete'])
                        count = len(calls)
                        export = await call('prepare_national_export', {'source_job_id': prepared['job_id']})
                        done = await call('advance_national_export', {'job_id': export['job_ref']})
                        self.assertEqual(done['state'], 'succeeded')
                        self.assertEqual(done['rows'], 3)
                        artifact = done['artifacts'][0]
                        downloaded = await call('read_national_artifact', {'artifact_id': artifact['artifact_id']})
                        ArtifactMetadata.model_validate(artifact)
                        ArtifactChunk.model_validate(downloaded)
                        raw = base64.b64decode(downloaded['data_base64'])
                        self.assertEqual(hashlib.sha256(raw).hexdigest(), artifact['sha256'])
                        rows = list(csv.DictReader(io.StringIO(raw.decode())))
                        self.assertEqual([row['value'] for row in rows], ['-2.5'] * 3)
                        self.assertTrue(all(row['quality'] == 'unknown' for row in rows))
                        self.assertTrue(all(row['unit'] == 'unknown' for row in rows))
                        report_file = await call('read_national_artifact', {'artifact_id': done['report']['artifact_id']})
                        report = json.loads(base64.b64decode(report_file['data_base64']))
                        self.assertEqual(report['source']['query']['sample_minutes'], 1)
                        self.assertEqual(report['source']['query']['metric_id'], 'metric-fixture')
                        self.assertEqual(report['source']['query']['data_source_id'], 'source-fixture')
                        self.assertEqual(report['source']['query']['metric_definitions'][0]['NAME_CHN'], '全口径发受电力')
                        self.assertFalse(report['source']['temporal_semantics']['hourly_mean_computed'])
                        self.assertEqual(report['source']['start_time'], '2020-12-31T23:59:00+08:00')
                        self.assertEqual(report['source']['end_time_exclusive'], '2021-01-01T00:02:00+08:00')
                        self.assertIsNone(report['source']['unit'])
                        self.assertTrue(report['source']['gaps'])
                        self.assertEqual(report['partitions'][0]['sha256'], artifact['sha256'])
                        self.assertEqual(len(calls), count)
                        hourly = await call('prepare_national_export', {'source_job_id': prepared['job_id'], 'source_kind': 'hourly_mean'})
                        hourly = await call('advance_national_export', {'job_id': hourly['job_ref']})
                        self.assertEqual(hourly['state'], 'succeeded')
                        self.assertEqual(hourly['rows'], 2)
                        hour_file = await call('read_national_artifact', {'artifact_id': hourly['artifacts'][0]['artifact_id']})
                        hour_rows = list(csv.DictReader(io.StringIO(base64.b64decode(hour_file['data_base64']).decode())))
                        self.assertEqual([r['mean'] for r in hour_rows], ['', ''])  # Unknown-quality samples are not valid means.
                        self.assertEqual([r['unknown_count'] for r in hour_rows], ['1', '2'])
                        self.assertTrue(all(r['window_complete'] == 'False' for r in hour_rows))
                        hour_report = await call('read_national_artifact', {'artifact_id': hourly['report']['artifact_id']})
                        hour_report = json.loads(base64.b64decode(hour_report['data_base64']))
                        self.assertEqual(hour_report['format'], 'hourly-mean-delivery-report/1')
                        self.assertTrue(hour_report['source']['temporal_semantics']['hourly_mean_computed'])
                        self.assertEqual(len(calls), count)
                        second = await call('prepare_national_measurement_query', {
                            'method': 'PwrgridConMeasure', 'object_ids': ['fixture-grid'],
                            'metric_id': 'metric-fixture', 'data_source_id': 'source-fixture',
                            'start_time': '2020-12-31T23:59:00+08:00', 'end_time': '2021-01-01T00:02:00+08:00'})
                        run = await call('prepare_national_delivery', {
                            'source_job_ids': [prepared['job_id'], second['job_id']], 'max_source_calls': 2})
                        run = await call('advance_national_delivery', {'job_id': run['job_ref'], 'background': True})
                        with anyio.fail_after(5):
                            while run['state'] in {'queued', 'running'} or run['background_running']:
                                await anyio.sleep(0.01)
                                run = await call('get_national_delivery', {'job_id': run['job_ref']})
                        self.assertEqual(run['state'], 'succeeded')
                        from data_gateway.task_contract import TaskStatus
                        common = TaskStatus.model_validate(run['task'])
                        self.assertTrue(common.execution_complete)
                        self.assertEqual(common.progress.completed, 2)
                        self.assertEqual(common.completion_scope, 'execution_only_not_business_coverage')
                        for delivered in run['deliveries']:
                            self.assertEqual(TaskStatus.model_validate(delivered['task']).kind, 'export')
                        self.assertEqual(run['completed_tasks'], 2)
                        self.assertEqual(run['rows'], 6)
                        self.assertEqual(run['source_calls'], 2)
                        saved = await call('get_national_delivery', {'job_id': run['job_ref']})
                        self.assertEqual(saved['deliveries'], run['deliveries'])
                        first = await call('get_national_delivery', {'job_id': run['job_ref'], 'delivery_limit': 1})
                        second = await call('get_national_delivery', {'job_id': run['job_ref'],
                            'delivery_offset': first['next_delivery_offset'], 'delivery_limit': 1})
                        self.assertEqual(first['deliveries'] + second['deliveries'], saved['deliveries'])
                        self.assertEqual(first['rows'], 6)
                        files = await call('get_national_export', {'job_id': first['deliveries'][0]['job_ref'], 'artifact_limit': 1})
                        self.assertEqual(files['artifact_count'], 1)
                        self.assertIsNone(files['next_artifact_offset'])

                anyio.run(run)
