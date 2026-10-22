import csv
import importlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.base = self.root / 'base.json'
        self.base.write_text(json.dumps({'datasets': [{'id': 'grid.load', 'object_name': '待映射', 'indicator': '负荷',
                                                       'value_kind': 'power', 'backend': 'unavailable'}]}))
        self.row = {'data_ref': 'region.load', 'template_ref': 'grid.load', 'object_name': '测试区域', 'indicator': '用电负荷',
                    'definition': '测试区域受端口径负荷', 'station_id': '', 'object_id': '00101', 'measurement_id': '0002', 'source_id': '0003',
                    'unit': 'MW', 'interval_minutes': '1', 'step_minutes': '15', 'data_type': '0',
                    'semantics_confirmed': 'true', 'metadata_source': '合成测试字典，仅测试'}

    def module(self):
        self.assertTrue((ROOT / 'src/data_gateway/metadata.py').exists(), 'dictionary import is not implemented')
        return importlib.import_module('data_gateway.metadata')

    def dictionary(self, rows=None):
        path = self.root / 'dictionary.csv'
        with path.open('w', encoding='utf-8-sig', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=list(self.row))
            writer.writeheader()
            writer.writerows(rows if rows is not None else [self.row])
        return path

    def test_import_preserves_codes_and_exposes_metadata_in_discovery(self):
        module = self.module()
        output = self.root / 'generated.json'
        module.import_dictionary(self.base, self.dictionary(), output)
        from data_gateway.service import Gateway
        gateway = Gateway.from_file(output)
        dataset = gateway.catalog.datasets['region.load']
        self.assertEqual(dataset.object_id, '00101')
        self.assertEqual(dataset.measurement_id, '0002')
        self.assertEqual(dataset.source_id, '0003')
        self.assertEqual(dataset.backend, 'measurement')
        self.assertEqual(dataset.template_ref, 'grid.load')
        found = gateway.find_operation_data('测试区域')['data'][0]
        self.assertEqual(found['metadata_source'], self.row['metadata_source'])
        self.assertTrue(found['semantics_confirmed'])
        self.assertEqual(found['availability'], 'not_connected')  # import must not activate network

    def test_invalid_batch_never_overwrites_existing_output(self):
        module = self.module()
        output = self.root / 'generated.json'
        output.write_text('previous output')
        bad = {**self.row, 'data_ref': 'other.load', 'interval_minutes': '6'}
        with self.assertRaises(ValueError):
            module.import_dictionary(self.base, self.dictionary([self.row, bad]), output)
        self.assertEqual(output.read_text(), 'previous output')

    def test_confirmation_requires_explicit_flag_unit_definition_and_source(self):
        module = self.module()
        for field in ['semantics_confirmed', 'unit', 'definition', 'metadata_source']:
            with self.subTest(field=field):
                bad = {**self.row, field: ''}
                with self.assertRaises(ValueError):
                    module.import_dictionary(self.base, self.dictionary([bad]), self.root / 'out.json')
        tentative = {**self.row, 'unit': '', 'semantics_confirmed': 'false', 'metadata_source': ''}
        module.import_dictionary(self.base, self.dictionary([tentative]), self.root / 'out.json')
        data = json.loads((self.root / 'out.json').read_text())['datasets'][-1]
        self.assertFalse(data['semantics_confirmed'])
        self.assertIsNone(data['unit'])

    def test_duplicate_unknown_template_and_missing_codes_rejected(self):
        module = self.module()
        for rows in [[self.row, self.row], [{**self.row, 'template_ref': 'unknown'}], [{**self.row, 'object_id': ''}]]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                module.import_dictionary(self.base, self.dictionary(rows), self.root / 'out.json')

    def test_export_does_not_promote_tentative_semantics(self):
        module = self.module()
        exported = self.root / 'export.csv'
        module.export_dictionary(self.base, exported)
        with exported.open(encoding='utf-8-sig') as f:
            row = next(csv.DictReader(f))
        self.assertEqual(row['data_ref'], 'grid.load')
        self.assertEqual(row['semantics_confirmed'], 'false')

    def test_different_output_directory_preserves_local_source_paths(self):
        module = self.module()
        base = json.loads(self.base.read_text())
        base['datasets'].append({'id': 'local', 'object_name': '本地', 'indicator': '负荷', 'backend': 'local', 'path': 'points.json'})
        self.base.write_text(json.dumps(base))
        output = self.root / 'deployment' / 'gateway.json'
        module.import_dictionary(self.base, self.dictionary(), output)
        local = next(d for d in json.loads(output.read_text())['datasets'] if d['id'] == 'local')
        self.assertEqual(Path(local['path']).resolve(), (self.root / 'points.json').resolve())

    def test_device_template_preserves_service_and_station(self):
        module = self.module()
        base = json.loads(self.base.read_text())
        base['datasets'].append({'id': 'equipment.generator_power', 'object_name': '待映射发电机', 'indicator': '有功功率',
                                 'service': 'dcloud.bigdata.measure.DevMeasureHis', 'method': 'GeneratorDevMeasure',
                                 'service_group': 'sh.BDP.epria.v2.DevMeasureHis', 'backend': 'unavailable'})
        self.base.write_text(json.dumps(base))
        row = {**self.row, 'data_ref': 'unit.power', 'template_ref': 'equipment.generator_power', 'station_id': '00001'}
        output = self.root / 'out.json'
        module.import_dictionary(self.base, self.dictionary([row]), output)
        dataset = next(d for d in json.loads(output.read_text())['datasets'] if d['id'] == 'unit.power')
        self.assertEqual(dataset['service'], 'dcloud.bigdata.measure.DevMeasureHis')
        self.assertEqual(dataset['method'], 'GeneratorDevMeasure')
        self.assertEqual(dataset['station_id'], '00001')
        self.assertEqual(dataset['service_group'], 'sh.BDP.epria.v2.DevMeasureHis')

    def test_cli_import_reports_summary(self):
        self.module()
        output = self.root / 'out.json'
        completed = subprocess.run([sys.executable, '-m', 'data_gateway.metadata', '--base', str(self.base),
                                    '--csv', str(self.dictionary()), '--output', str(output)], capture_output=True, text=True)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout)['imported'], 1)

    def test_moving_configuration_preserves_source_metadata_location(self):
        module=self.module();raw=json.loads(self.base.read_text());raw['source_metadata']={'directory':'source-exports'};self.base.write_text(json.dumps(raw))
        output=self.root/'deployment'/'nested'/'gateway.json'
        module.import_dictionary(self.base,self.dictionary(),output)
        imported=json.loads(output.read_text())
        self.assertEqual(Path(imported['source_metadata']['directory']),(self.root/'source-exports').resolve())


if __name__ == '__main__':
    unittest.main()
