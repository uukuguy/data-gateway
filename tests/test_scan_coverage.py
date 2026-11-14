import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/scan_coverage.py'


class CoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = json.loads((ROOT / 'config/coverage/summer.json').read_text())

    def scanner(self):
        self.assertTrue(SCRIPT.is_file(), 'coverage scanner is not implemented')
        spec = importlib.util.spec_from_file_location('scan_coverage', SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_all_questions_and_priority(self):
        result = self.scanner().evaluate(self.catalog, ROOT)
        self.assertEqual(result['counts'], {'candidate': 10, 'partial': 23, 'missing': 11})
        self.assertEqual(result['recommended_ids'][:4], ['Q03', 'Q05', 'Q07', 'Q44'])
        self.assertEqual(len(result['questions']), 44)
        self.assertNotIn('Q09', result['recommended_ids'])

    def test_records_are_application_calculation(self):
        result = self.scanner().evaluate(self.catalog, ROOT)
        for id in ('Q04', 'Q24'):
            question = next(q for q in result['questions'] if q['id'] == id)
            self.assertEqual(question['service_coverage'], 'candidate')
            self.assertIn('历史', question['application_derivation'])

    def test_gateway_mapping_references_real_tools_and_catalog(self):
        scanner = self.scanner()
        result = scanner.evaluate(self.catalog, ROOT)
        self.assertEqual(result['gateway']['status'], 'checked')
        self.assertTrue(all(q['gateway_data_refs'] and q['gateway_tools'] for q in result['questions']))
        for field in ('gateway_tools', 'gateway_data_refs'):
            catalog = copy.deepcopy(self.catalog)
            catalog['questions'][0][field] = ['unknown']
            with self.subTest(field=field), self.assertRaises(ValueError):
                scanner.evaluate(catalog, ROOT)

    def test_deployment_dictionary_mapping_is_not_business_verification(self):
        scanner = self.scanner()
        deployment = json.loads((ROOT / 'config/gateway.epri-test.json').read_text())
        deployment['datasets'].append({'id': 'region.load', 'template_ref': 'grid.load', 'kind': 'timeseries',
                                      'object_name': '测试区域', 'backend': 'measurement', 'semantics_confirmed': True,
                                      'origin': 'source', 'unit': 'MW', 'metadata_source': '测试字典'})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'deployment.json'
            path.write_text(json.dumps(deployment))
            result = scanner.evaluate(self.catalog, ROOT, gateway_config=path)
        inputs = result['gateway']['inputs']['grid.load']
        self.assertEqual(inputs['state'], 'configured_not_verified')
        self.assertIn('region.load', [item['data_ref'] for item in inputs['candidates']])
        self.assertEqual(result['verified_ids'], [])
        self.assertEqual(result['counts'], {'candidate': 10, 'partial': 23, 'missing': 11})
        self.assertIn('region.load', scanner.render_markdown(result))

    def test_synthetic_or_disabled_mapping_is_not_real_source_ready(self):
        scanner = self.scanner()
        deployment = json.loads((ROOT / 'config/gateway.example.json').read_text())
        dataset = next(d for d in deployment['datasets'] if d['id'] == 'grid.load')
        dataset.update(backend='measurement', semantics_confirmed=True, unit='MW')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'deployment.json'
            path.write_text(json.dumps(deployment))
            result = scanner.evaluate(self.catalog, ROOT, gateway_config=path)
            self.assertEqual(result['gateway']['inputs']['grid.load']['state'], 'source_disabled')
            dataset.update(backend='local', origin='synthetic')
            path.write_text(json.dumps(deployment))
            result = scanner.evaluate(self.catalog, ROOT, gateway_config=path)
            self.assertEqual(result['gateway']['inputs']['grid.load']['state'], 'synthetic_only')

    def test_environment_does_not_lower_service_coverage(self):
        scanner = self.scanner()
        catalog = copy.deepcopy(self.catalog)
        catalog['questions'][2]['environment'] = {'status': 'empty', 'evidence': ['研发网空结果'], 'note': '样本缺失'}
        changed = scanner.evaluate(catalog, ROOT)
        self.assertEqual(changed['questions'][2]['service_coverage'], 'candidate')
        self.assertIn('Q03', changed['recommended_ids'])
        self.assertEqual(changed['questions'][2]['environment']['status'], 'empty')

    def test_duplicate_and_unknown_service_rejected(self):
        scanner = self.scanner()
        for edit in ('duplicate', 'service'):
            catalog = copy.deepcopy(self.catalog)
            if edit == 'duplicate':
                catalog['questions'][1]['id'] = catalog['questions'][0]['id']
            else:
                catalog['questions'][0]['services'] = ['unregistered']
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                scanner.evaluate(catalog, ROOT)

    def test_ready_requires_evidence(self):
        scanner = self.scanner()
        catalog = copy.deepcopy(self.catalog)
        catalog['questions'][0]['environment']['status'] = 'verified'
        with self.assertRaises(ValueError):
            scanner.evaluate(catalog, ROOT)

    def test_source_change_and_missing_are_reported(self):
        scanner = self.scanner()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            catalog = copy.deepcopy(self.catalog)
            catalog['sources'] = [{'id': 'R26', 'path': 'changed.pdf', 'reviewed_sha256': '0'*64},
                                  {'id': 'R24', 'path': 'missing.pdf', 'reviewed_sha256': '0'*64}]
            (root / 'changed.pdf').write_bytes(b'new source')
            result = scanner.evaluate(catalog, root)
            self.assertEqual([s['status'] for s in result['sources']], ['changed', 'missing'])
            self.assertTrue(result['needs_review'])

    def test_saved_evidence_is_not_business_verification(self):
        result = self.scanner().evaluate(self.catalog, ROOT)
        self.assertEqual(result['environment_counts'], {'unknown': 44})
        g = next(s for s in result['services'] if s['id'] == 'G')
        evidence = next(e for e in g['observations'] if e['path'].endswith('/query.json'))
        if evidence['status'] != 'missing':
            self.assertEqual(evidence['valid_points'], 5)
            self.assertEqual(evidence['status'], 'data')
        current = next(e for e in g['observations'] if e['path'].endswith('2026-10-21-epri-mcp.json'))
        self.assertEqual(current['valid_points'], 5)
        self.assertEqual(current['statistic_points'], 75)
        self.assertEqual(current['status'], 'partial')
        self.assertEqual(result['verified_ids'], [])

    def test_current_batch_probe_and_failed_probe_are_readable_evidence(self):
        scanner = self.scanner()
        saved = json.loads((ROOT / 'docs/evidence/2026-10-21-epri-mcp.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            saved['statistics'] = {'status': 'partial', 'data': [{'query': {}, 'result': saved['statistics']}],
                                   'calculation': {'operation': 'batch_statistics'}}
            (root / 'probe.json').write_text(json.dumps(saved))
            current = scanner.observe('probe.json', root)
            self.assertEqual(current['valid_points'], 5)
            self.assertEqual(current['statistic_points'], 75)
            saved['series'].update(status='error', data=None, calculation=None)
            saved['statistics']['data'][0]['result'].update(status='error', data=None, calculation=None)
            (root / 'probe.json').write_text(json.dumps(saved))
            failed = scanner.observe('probe.json', root)
            self.assertEqual(failed['status'], 'error')
            self.assertIsNone(failed['valid_points'])

    def test_cli_generate_check_and_detect_stale_output(self):
        self.scanner()
        with tempfile.TemporaryDirectory() as directory:
            command = [sys.executable, str(SCRIPT), '--output-dir', directory]
            run = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(subprocess.run(command + ['--check'], capture_output=True).returncode, 0)
            report = Path(directory) / '迎峰度夏覆盖扫描.md'
            self.assertIn('Q44', report.read_text())
            report.write_text('stale')
            checked = subprocess.run(command + ['--check'], capture_output=True)
            self.assertEqual(checked.returncode, 1)
            self.assertEqual(report.read_text(), 'stale')


if __name__ == '__main__':
    unittest.main()
