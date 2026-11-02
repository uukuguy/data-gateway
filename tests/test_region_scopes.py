import json
import unittest
from pathlib import Path
import jsonschema
from mcp.server.fastmcp.tools import Tool
from data_gateway.default_toolsets.objects.implementation import resolve_region_scope as resolve_tool
from data_gateway.regions import ALIASES, GROUPS, REGIONS, accepted_scope_values, resolve_region_scope, discover_region_scopes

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

    def test_accepted_values_are_only_the_registered_dictionary(self):
        values=accepted_scope_values()
        self.assertEqual(set(values), set(REGIONS)|set(GROUPS)|set(ALIASES))
        self.assertNotIn('北京', values)
        self.assertNotIn('全国电网', values)
        for value in values:
            self.assertIn(resolve_region_scope(value)['scope_id'], set(REGIONS)|set(GROUPS))

    def test_published_scope_argument_is_that_enum(self):
        document=json.loads(Path('src/data_gateway/assets/toolsets/defaults/object_catalog.json').read_text())
        item=next(tool for tool in document['tools'] if tool['name']=='resolve_region_scope')
        published=Tool.from_function(resolve_tool).parameters
        self.assertEqual(item['input_schema'], published)
        self.assertEqual(item['contract']['input_schema'], published)
        scope=item['input_schema']['properties']['scope']
        self.assertEqual(scope['enum'], list(accepted_scope_values()))
        self.assertIn('调用 discover_region_scopes 获得可输入值', scope['description'])
        self.assertIn('调用 find_business_objects 获得 object_ref', scope['description'])
        self.assertEqual(item['description'], resolve_tool.__doc__)
        self.assertIn('调用 discover_region_scopes 获得可输入的 scope_id 和别名', item['description'])
        self.assertIn('调用 find_business_objects', item['description'])
        bindings=item['contract']['input_bindings']['scope']
        self.assertEqual({candidate['tool'] for candidate in bindings['candidates']}, {'discover_region_scopes'})
        self.assertIn('data.aliases', [candidate['output_path'] for candidate in bindings['candidates']])
        self.assertIn('调用 discover_region_scopes 获得本参数可输入值', bindings['selection'])
        discovered=next(tool for tool in document['tools'] if tool['name']=='discover_region_scopes')
        objects=json.loads(Path('src/data_gateway/assets/toolsets/defaults/objects.json').read_text())
        finder=next(tool for tool in objects['tools'] if tool['name']=='find_business_objects')
        self.assertIn('调用本工具获得 resolve_region_scope 的可输入值', discovered['description'])
        self.assertEqual(discovered['contract']['description'], discovered['description'])
        self.assertIn('调用本工具获得 object_ref', finder['description'])
        self.assertEqual(finder['contract']['description'], finder['description'])
        jsonschema.validate({'scope':'南三区'}, item['input_schema'])
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate({'scope':'北京'}, item['input_schema'])
