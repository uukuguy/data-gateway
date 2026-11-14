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


class AnnualDeliveryTests(unittest.TestCase):
    def test_full_year_two_objects_hourly_delivery(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            calls = []

            def source(request, timeout):
                calls.append(request)
                if request['method'] == 'getDataListBySQL':
                    return {'success': True, 'body': json.dumps({'code': '200', 'data': {
                        'count': 1, 'values': [{'MEAS_ID': {'value': 'metric-fixture'},
                                             'NAME_CHN': {'value': 'Synthetic metric'}, 'DESCR': {'value': ''}}]}})}
                params = request['params']
                rows = [{'time': stamp, 'value': -2.5, 'isNull': 7}
                        for stamp in range(params['startTime'], params['endTime'] + 1, params['timeSpace'] * 60000)]
                return {'success': True, 'body': {'code': 200, 'result': {
                    json.dumps({'sgDevId': obj}): rows for obj in ('fixture-a', 'fixture-b')}}}

            contracts = Path(__file__).resolve().parents[1] / 'providers/epri-national-dispatch-bus/contracts'
            paths = []
            for filename in ('national_measurement_data.json', 'national_file_delivery.json', 'national_delivery_runs.json'):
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
            gateway.resource('epri-national-dispatch-bus', lambda: NationalBus(connection, call=source))
            with patch.dict(os.environ, {'DATA_GATEWAY_STATE_DIR': str(root / 'state'),
                                        'DATA_GATEWAY_DIAGNOSTICS_PATH': str(root / 'diagnostics.jsonl'),
                                        'DATA_GATEWAY_AGGREGATE_AUTOSTART': '0'}):
                server = create_server(gateway)

                async def run():
                    async with create_connected_server_and_client_session(server) as session:
                        async def call(name, arguments):
                            reply = await session.call_tool(name, arguments)
                            self.assertFalse(reply.isError, reply)
                            self.assertNotEqual(reply.structuredContent['status'], 'error', reply)
                            return reply.structuredContent['data']
                        query = await call('prepare_national_measurement_query', {
                            'method': 'PwrgridConMeasure', 'object_ids': ['fixture-a', 'fixture-b'],
                            'metric_id': 'metric-fixture', 'data_source_id': 'source-fixture',
                            'start_time': '2023-01-01T00:00:00+08:00', 'end_time': '2024-01-01T00:00:00+08:00',
                            'sample_minutes': 60, 'max_source_calls': 1460})
                        run = await call('prepare_national_delivery', {
                            'source_job_ids': [query['job_id']], 'max_source_calls': 1460,
                            'max_rows': 17520, 'max_bytes': 16000000})
                        started = await call('advance_national_delivery', {'job_id': run['job_ref'], 'background': True})
                        # Poll the confirmed worker, never restart on an observation timeout.
                        try:
                            with anyio.fail_after(180):
                                while started['state'] in {'queued', 'running'} or started['background_running']:
                                    await anyio.sleep(0.2)
                                    started = await call('get_national_delivery', {'job_id': run['job_ref']})
                        finally:
                            if started['state'] not in {'succeeded', 'interrupted', 'cancelled'}:
                                await call('cancel_national_delivery', {'job_id': run['job_ref']})
                                bus = gateway.resource('epri-national-dispatch-bus', lambda: None)
                                worker = bus.deliveries().workers.get(run['job_ref'])
                                if worker: await anyio.to_thread.run_sync(lambda: worker.join(timeout=35))
                        self.assertEqual(started['state'], 'succeeded', started)
                        self.assertEqual(started['rows'], 17520)
                        self.assertEqual(started['source_calls'], 1460)
                        self.assertEqual(len(calls), 1461)  # One metric-definition query plus raw fetches.
                        delivery = started['deliveries'][0]
                        self.assertTrue(delivery['gaps'])  # Fixture quality is deliberately unknown.
                        self.assertEqual(len(delivery['artifacts']), 18)
                        observations = {'fixture-a': {}, 'fixture-b': {}}
                        async def download(artifact):
                            data = bytearray(); offset = 0
                            while True:
                                part = await call('read_national_artifact', {
                                    'artifact_id': artifact['artifact_id'], 'offset': offset, 'limit': 262144})
                                data.extend(base64.b64decode(part['data_base64']))
                                offset = part['next_offset']
                                if offset is None: break
                            self.assertEqual(len(data), artifact['size_bytes'])
                            self.assertEqual(hashlib.sha256(data).hexdigest(), artifact['sha256'])
                            return data
                        for artifact in delivery['artifacts']:
                            for row in csv.DictReader(io.StringIO((await download(artifact)).decode())):
                                obj = json.loads(row['series'])['object_id']
                                self.assertNotIn(row['time'], observations[obj])
                                observations[obj][row['time']] = row['value']
                                self.assertEqual(row['quality'], 'unknown')
                                self.assertEqual(row['unit'], 'unknown')
                        from datetime import datetime, timedelta
                        first = datetime.fromisoformat('2023-01-01T00:00:00+08:00')
                        expected = {first + timedelta(hours=i) for i in range(8760)}
                        for observed in observations.values():
                            self.assertEqual({datetime.fromisoformat(stamp) for stamp in observed}, expected)
                            self.assertEqual(set(observed.values()), {'-2.5'})
                        report = json.loads(await download(delivery['report']))
                        self.assertEqual(report['source']['query']['sample_minutes'], 60)
                        self.assertEqual(report['source']['temporal_semantics']['aggregation'], 'none')
                        self.assertFalse(report['source']['temporal_semantics']['hourly_mean_computed'])
                        self.assertEqual(report['source']['expected_point_count'], 17520)
                        self.assertEqual(report['source']['business_quality'], 'unknown')
                        self.assertEqual(report['source']['gaps'], delivery['gaps'])
                        self.assertEqual(len(calls), 1461)  # Downloads do not fetch the source.
                anyio.run(run)
