import unittest
from data_gateway.regions import resolve_region_scope, discover_region_scopes

class RegionScopesTests(unittest.TestCase):
    def test_confirmed_groups(self):
        for name, expected in [('北三区', ['东北','华北','西北']),('南三区',['华东','华中','西南']),('三华',['华北','华中','华东'])]:
            result=resolve_region_scope(name)
            self.assertEqual([x['name'] for x in result['members']],expected)
            self.assertIsNone(result['statistical_basis'])

    def test_all_grid_means_state_grid_not_national_root(self):
        for alias in ['全网','经营区','国网']:
            result=resolve_region_scope(alias)
            self.assertEqual(result['scope_id'],'state_grid')
            self.assertEqual(result['source_root_grid_id'],'0101990100')
            self.assertFalse(result['data_coverage_verified'])
        for unknown in ['全国电网','华北经营区电网','华南','北三']:
            with self.assertRaises(ValueError):resolve_region_scope(unknown)

    def test_explicit_codes_and_stable_version(self):
        result=resolve_region_scope('华北电网')
        self.assertEqual(result['members'][0]['source_special_region_code'],'990101')
        self.assertEqual(result['members'][0]['source_grid_id'],'0101990101')
        self.assertEqual(result['definition_version'],discover_region_scopes()['definition_version'])
