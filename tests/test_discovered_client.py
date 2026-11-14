import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class DiscoveredClientTests(unittest.TestCase):
    def run_client(self, config, query='', arguments=None):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        output = Path(directory.name)
        config_path = ROOT / config
        document = json.loads(config_path.read_text())
        if str(config).endswith('config/gateway.example.json'):
            document['toolset_sources'] = ['python:data_gateway.grid_toolsets:load'] + [str(ROOT / 'src/data_gateway/assets/toolsets/examples' / ('local_' + name + '.json')) for name in ('catalog', 'series', 'snapshot')]
            config_path = output / 'source-gateway.json'
            config_path.write_text(json.dumps(document))
        if document.get('datasets') and all(d.get('origin') == 'synthetic' for d in document['datasets']):
            document['toolset_sources'] = ['python:data_gateway.grid_toolsets:load'] + [str(ROOT / 'src/data_gateway/assets/toolsets/examples' / (name + '.json')) for name in ('catalog', 'series', 'snapshot')]
            if config_path.parent != ROOT / 'examples/synthetic':
                config_path.write_text(json.dumps(document))
        extra = []
        if arguments is not None:
            request_file = output / 'requests.json'
            request_file.write_text(json.dumps(arguments))
            extra = ['--requests-file', str(request_file)]
        run = subprocess.run([sys.executable, str(ROOT / 'scripts/validate_discovered_requests.py'),
            '--gateway-config', str(config_path), '--query', query,
            '--start-time', '2024-07-01T00:00:00+08:00', '--end-time', '2024-07-03T00:00:00+08:00',
            '--output-dir', str(output), *extra], capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        return json.loads((output / 'facts.json').read_text()), json.loads((output / 'evidence.json').read_text())

    def test_client_uses_discovered_refs_and_statistics_without_predefined_analysis_plan(self):
        facts, evidence = self.run_client('examples/synthetic/gateway.json')
        self.assertEqual(facts['construction_status'], 'ready')
        self.assertFalse(facts['real_application_data_ready'])
        self.assertEqual(len(facts['requests']), 2)
        self.assertTrue(all(r['data_support'] == 'synthetic_only' for r in facts['requests']))
        queries = evidence['arguments']['queries']
        load = next(q for q in queries if q['data_ref'] == 'demo.load')
        energy = next(q for q in queries if q['data_ref'] == 'demo.energy')
        self.assertNotIn('sum', load['statistics'])
        self.assertIn('sum', energy['statistics'])
        self.assertNotIn('above_days', load['statistics'])
        self.assertTrue(all(r['checks']['requested_fields_present'] for r in facts['requests']))
        self.assertTrue(all(r['checks']['group_windows_cover_request'] for r in facts['requests']))

    def test_placeholder_and_unknown_source_never_become_application_ready(self):
        facts, evidence = self.run_client('config/gateway.example.json', '用电')
        self.assertEqual(facts['construction_status'], 'insufficient')
        self.assertFalse(facts['real_application_data_ready'])
        self.assertEqual(facts['requests'], [])
        self.assertNotIn('arguments', evidence)

    def test_partial_samples_remain_partial_instead_of_becoming_contract_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'points.json').write_text(json.dumps([{'time': '2024-07-01T00:00:00+08:00', 'value': 5, 'valid': True}]))
            config = root / 'gateway.json'
            config.write_text(json.dumps({'datasets': [{'id': 'partial.load', 'object_name': '测试对象',
                'indicator': '负荷', 'unit': 'MW', 'semantics_confirmed': True, 'origin': 'synthetic',
                'backend': 'local', 'path': 'points.json', 'step_minutes': 15}]}))
            facts, _ = self.run_client(config)
            self.assertEqual(facts['requests'][0]['data_support'], 'partial')
            self.assertEqual(facts['validation_status'], 'passed_with_gaps')
            self.assertFalse(facts['real_application_data_ready'])

    def test_ok_with_no_data_does_not_pass_data_support_check(self):
        sys.path.insert(0, str(ROOT / 'scripts'))
        from validate_discovered_requests import assess
        metadata = {'data_ref': 'test', 'object_name': '测试对象', 'indicator': '负荷', 'unit': 'MW',
                    'origin': 'source', 'business_semantics_ready': True}
        request = {'data_ref': 'test', 'resolution': 'period', 'statistics': ['count']}
        support = assess(request, metadata, {'status': 'ok', 'data': None})
        self.assertEqual(support['data_support'], 'response_mismatch')

    def test_exported_requests_keep_their_statistics_windows_and_cache_mode(self):
        request = {'data_ref': 'demo.energy', 'start_time': '2024-07-02T00:00:00+08:00',
                   'end_time': '2024-07-03T00:00:00+08:00', 'resolution': 'day', 'statistics': ['sum']}
        facts, evidence = self.run_client('examples/synthetic/gateway.json', arguments={'queries': [request], 'cache_mode': 'bypass'})
        self.assertEqual(len(facts['requests']), 1)
        self.assertEqual(facts['requests'][0]['data_support'], 'synthetic_only')
        self.assertEqual(evidence['arguments']['queries'][0]['statistics'], ['sum'])
        self.assertEqual(evidence['arguments']['queries'][0]['start_time'], request['start_time'])
        self.assertEqual(evidence['arguments']['cache_mode'], 'bypass')
        self.assertEqual(evidence['response']['data'][0]['result']['data']['summary']['sum'], 2591)

    def test_unsupported_query_and_unknown_reference_keep_good_requests(self):
        base = {'start_time': '2024-07-01T00:00:00+08:00', 'end_time': '2024-07-03T00:00:00+08:00'}
        arguments = {'queries': [{**base, 'data_ref': 'demo.load', 'statistics': ['sum']},
                                  {**base, 'data_ref': 'not.discovered', 'statistics': ['max']},
                                  {**base, 'data_ref': 'demo.energy', 'statistics': ['sum']}]}
        facts, evidence = self.run_client('examples/synthetic/gateway.json', arguments=arguments)
        self.assertEqual(facts['construction_status'], 'insufficient')
        self.assertEqual(len(facts['requests']), 1)
        self.assertEqual(facts['requests'][0]['request_index'], 2)
        self.assertEqual([g['reason'] for g in facts['construction_gaps']], ['statistics_not_advertised', 'data_ref_not_discovered'])
        self.assertEqual(len(evidence['arguments']['queries']), 1)
        self.assertEqual(evidence['requested_arguments'], arguments)

    def test_omitted_statistics_use_advertised_defaults(self):
        request = {'data_ref': 'demo.load', 'start_time': '2024-07-01T00:00:00+08:00',
                   'end_time': '2024-07-03T00:00:00+08:00'}
        facts, evidence = self.run_client('examples/synthetic/gateway.json', arguments={'queries': [request]})
        self.assertEqual(facts['requests'][0]['data_support'], 'synthetic_only')
        self.assertEqual(evidence['arguments']['queries'][0]['statistics'], ['max', 'min', 'mean', 'count'])

    def test_batch_refusal_is_reported_with_raw_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = json.loads((ROOT / 'examples/synthetic/gateway.json').read_text())
            for dataset in config['datasets']:
                if dataset.get('path'):
                    dataset['path'] = str(ROOT / 'examples/synthetic' / dataset['path'])
            config['limits'] = {'max_output_points': 1, 'cache_path': None}
            path = root / 'gateway.json'
            path.write_text(json.dumps(config))
            args = {'queries': [{'data_ref': 'demo.load', 'start_time': '2024-07-01T00:00:00+08:00',
                                 'end_time': '2024-07-03T00:00:00+08:00', 'resolution': 'day', 'statistics': ['max']}]}
            facts, evidence = self.run_client(path, arguments=args)
            self.assertEqual(facts['requests'][0]['data_support'], 'unavailable')
            self.assertEqual(evidence['response']['gaps'][0]['reason'], 'result_limit_exceeded')
            self.assertEqual(facts['construction_gaps'][0]['reason'], 'batch_rejected')

    def test_partial_max_only_request_preserves_empty_groups(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'points.json').write_text(json.dumps([{'time': '2024-07-01T00:00:00+08:00', 'value': 5, 'valid': True}]))
            config = root / 'gateway.json'
            config.write_text(json.dumps({'datasets': [{'id': 'partial.load', 'object_name': '测试对象',
                'indicator': '负荷', 'unit': 'MW', 'semantics_confirmed': True, 'origin': 'synthetic',
                'backend': 'local', 'path': 'points.json', 'step_minutes': 15}]}))
            request = {'data_ref': 'partial.load', 'start_time': '2024-07-01T00:00:00+08:00',
                       'end_time': '2024-07-03T00:00:00+08:00', 'resolution': 'day', 'statistics': ['max']}
            facts, _ = self.run_client(config, arguments={'queries': [request]})
            self.assertEqual(facts['requests'][0]['data_support'], 'partial')
            self.assertTrue(facts['requests'][0]['checks']['group_fields_present'])
