import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from data_gateway.service import Gateway


class DiscoveryTests(unittest.TestCase):
    def test_standard_discovery_explains_constructible_statistics_without_topic_names(self):
        gateway = Gateway.from_file(ROOT / 'examples/synthetic/gateway.json')
        found = gateway.find_operation_data(kind='timeseries')['data']
        load = next(d for d in found if d['data_ref'] == 'demo.load')
        energy = next(d for d in found if d['data_ref'] == 'demo.energy')
        caps = load['query_capabilities']['statistics']
        self.assertEqual(caps['tool'], 'get_operation_statistics')
        self.assertEqual(caps['data_ref'], load['data_ref'])
        self.assertIn('max', caps['statistics'])
        self.assertEqual(caps['default_statistics'], ['max', 'min', 'mean', 'count'])
        self.assertNotIn('sum', caps['statistics'])
        self.assertIn('sum', energy['query_capabilities']['statistics']['statistics'])
        self.assertEqual(caps['resolutions'], ['period', 'hour', 'day', 'month'])
        self.assertEqual(caps['threshold']['comparison'], 'strictly_greater')
        self.assertEqual(caps['input_step_minutes'], 15)
        self.assertEqual(caps['time_window'], '[start_time,end_time)')
        self.assertFalse(load['live_data_verified'])
        self.assertTrue(load['business_semantics_ready'])
        self.assertNotIn('迎峰度夏', json.dumps(load['query_capabilities'], ensure_ascii=False))

    def test_unknown_mapping_does_not_advertise_confirmed_business_use_or_energy_sum(self):
        gateway = Gateway.from_file(ROOT / 'config/gateway.example.json')
        found = gateway.find_operation_data(kind='timeseries',include_unmapped=True)['data']
        sample = next(d for d in found if d['data_ref'] == 'epri.sample')
        energy = next(d for d in found if d['data_ref'] == 'grid.consumption_energy')
        self.assertFalse(sample['business_semantics_ready'])
        self.assertEqual(sample['query_capabilities']['statistics']['input_step_minutes'], 1)
        self.assertFalse(energy['business_semantics_ready'])
        self.assertNotIn('sum', energy['query_capabilities']['statistics']['statistics'])
        self.assertIn('sum', energy['query_capabilities']['statistics']['unsupported_statistics'])

    def test_native_source_sampling_is_distinct_from_display_sampling(self):
        sample=next(d for d in Gateway.from_file(ROOT/'config/gateway.epri-test.json').find_operation_data()['data'] if d['data_ref']=='epri.sample')
        self.assertEqual(sample['source_step_minutes'],1)
        self.assertEqual(sample['display_step_minutes'],15)
        self.assertEqual(sample['query_capabilities']['series']['step_minutes'],15)
        self.assertEqual(sample['query_capabilities']['statistics']['input_step_minutes'],1)

    def test_discovery_distinguishes_local_requirements_from_bound_source_data(self):
        gateway=Gateway.from_file(ROOT/'config/gateway.epri-test.json')
        found=gateway.find_operation_data(include_unmapped=True)
        sample=next(d for d in found['data'] if d['data_ref']=='epri.sample')
        load=next(d for d in found['data'] if d['data_ref']=='grid.load')
        self.assertEqual(sample['catalog_origin'],'gateway_configuration')
        self.assertEqual(sample['entry_role'],'source_binding')
        self.assertEqual(load['entry_role'],'unmapped_requirement')
        self.assertFalse(found['calculation']['upstream_catalog_discovered'])
        missing=gateway.get_operation_series('grid.load','2026-06-01T00:00:00+08:00','2026-06-02T00:00:00+08:00')
        self.assertFalse(missing['provenance']['source_request_attempted'])
