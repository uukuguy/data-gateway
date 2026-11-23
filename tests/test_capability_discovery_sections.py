from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from data_gateway.registered_contracts import RegisteredContracts

ROOT=Path(__file__).resolve().parents[1]
def fixture(contract=None):
    item=next(t for t in json.loads((ROOT/'src/data_gateway/assets/toolsets/defaults/epri_measurement_data.json').read_text())['tools'] if t['name']=='fetch_production_measurements')
    name='bus__fetch';definition=SimpleNamespace(name=name,tool_id='fetch_production_measurements',toolset_id='data',description=item['description'],input_schema=item['input_schema'],output_schema=item['output_schema'],execution=SimpleNamespace(kind='local',target=item['execution']['target'],environment_id='production'))
    tool=SimpleNamespace(definition=definition,contract=deepcopy(item['contract'] if contract is None else contract),metadata={},operation={},provider_metadata={'provider_id':'bus'},selection={'level':'business'},provider='Bus',registration_id='test.data')
    runtime=SimpleNamespace(catalog=lambda:{'toolsets':[]},tools={name:tool},schemas={},concepts={},published={name},groups={'data':SimpleNamespace(metadata={})})
    return RegisteredContracts(runtime,[]),tool

class CapabilitySectionsTests(unittest.TestCase):
    def test_grid_weather_publishes_exclusions_and_requires_a_grid_reference(self):
        from jsonschema import Draft202012Validator
        manifest = json.loads((ROOT/'src/data_gateway/assets/toolsets/defaults/weather.json').read_text())
        item = next(tool for tool in manifest['tools'] if tool['name'] == 'query_grid_weather')
        constraints = item['contract']['capability_summary']['out_of_scope']
        self.assertTrue(any('城市天气预报' in rule for rule in constraints))
        self.assertIn('电网对象', item['description'][:140])
        self.assertNotIn('城市天气预报', item['description'])
        self.assertEqual(item['input_schema'], item['contract']['input_schema'])
        validator = Draft202012Validator(item['input_schema'])
        ref = {'source_instance':'test', 'object_type':'grid', 'object_id':'g'}
        self.assertTrue(validator.is_valid({'object_ref': ref}))
        self.assertFalse(validator.is_valid({'object_ref': {**ref, 'object_type':'city'}}))
        self.assertFalse(validator.is_valid({'object_ref': {'object_type':'grid'}}))

    def test_usage_section_is_small_and_retains_stable_identity(self):
        service,tool=fixture();full=service.describe(tool_name='bus__fetch')
        usage=service.describe(tool_name='bus__fetch',section='usage',expected_revision=service.revision)
        for key in ['id','name','registration_id','toolset_id','contract_revision']:self.assertEqual(full[key],usage[key])
        self.assertEqual(full['usage'],usage['usage']);self.assertNotIn('input_schema',usage);self.assertNotIn('output_schema',usage)
        self.assertLess(len(json.dumps(usage)),len(json.dumps(full)))
        self.assertEqual(full,service.describe(tool_name='bus__fetch',section='complete'))
    def test_schema_sections_are_exact_and_revision_guarded(self):
        service,tool=fixture()
        for section in ['input_schema','output_schema']:
            data=service.describe(tool_name='bus__fetch',section=section)
            self.assertEqual(data[section],getattr(tool.definition,section));self.assertNotIn('usage',data)
            with self.assertRaisesRegex(ValueError,'revision'):service.describe(tool_name='bus__fetch',section=section,expected_revision='old')
        with self.assertRaises(ValueError):service.describe(concept='unknown',section='usage')
    def test_discovery_summary_has_semantics_without_full_schemas(self):
        service,tool=fixture();d=service.discover();t=d['tools'][0]
        self.assertIn('capability',t);self.assertEqual(t['capability']['contract_revision'],d['contract_revision'])
        self.assertNotIn('out_of_scope',t['capability']['semantics'])
        self.assertEqual(t['capability']['semantics']['pagination']['source_unit'],'hour_record')
        self.assertEqual(t['capability']['semantics']['pagination']['output_sampling_seconds'],60)
        self.assertNotIn('input_schema',json.dumps(t['capability']))
        self.assertEqual(t['usage_contract']['arguments']['section'],'usage')
    def test_missing_metadata_stays_unknown_and_long_summary_is_explicitly_truncated(self):
        service,tool=fixture({});unknown=service.discover()['tools'][0]['capability']
        self.assertIsNone(unknown['semantics']['prerequisites']);self.assertIn('prerequisites',unknown['unknown_fields'])
        service,tool=fixture({'capability_summary':{'purpose':'x'*20000,'prerequisites':['y'*20000]*1000}})
        summary=service.discover()['tools'][0]['capability']
        self.assertTrue(summary['truncated_fields']);self.assertLess(len(json.dumps(summary)),12000)
        self.assertEqual(len(tool.contract['capability_summary']['purpose']),20000)
    def test_tools_list_metadata_contains_summary_without_changing_exact_schema(self):
        from data_gateway.server import RegisteredToolManager
        service,tool=fixture();tool.annotations=None
        manager=RegisteredToolManager(SimpleNamespace(list_tools=lambda:[]),service.runtime)
        before=deepcopy(tool.definition.input_schema);listed=manager.list_tools()[0]
        self.assertEqual(listed.parameters,before)
        meta=listed.meta['data-gateway/capability']
        self.assertEqual(meta['semantics']['pagination']['source_unit'],'hour_record')
        self.assertEqual(meta['id'],tool.definition.tool_id);self.assertIn('summary_revision',meta)
        service.runtime.published=set();self.assertEqual(manager.list_tools(),[])
    def test_provider_distinguishes_mappings_business_and_advance_calls(self):
        from epri_service_bus.tool_guidance import capability_for
        mapping=capability_for('epri_service_discovery','discover_production_measurements')
        fetch=capability_for('epri_measurement_data','fetch_production_measurements')
        advance=capability_for('epri_measurement_data','advance_measurement_analysis')
        self.assertFalse(mapping['data_access']['business_records']);self.assertTrue(fetch['data_access']['business_records'])
        self.assertEqual(advance['data_access']['source_access'],'depends_on_prepared_plan')
    def test_production_discovery_explains_scope_and_query_alternatives(self):
        from epri_service_bus.production_measurements import ProductionMeasurements
        from epri_service_bus.tool_guidance import capability_for
        data=ProductionMeasurements(None,{},None).discover()
        self.assertEqual(data['discovery_scope'],'configured_timeseries_adapters')
        self.assertEqual(data['verification_scope'],'not_checked_by_this_discovery')
        self.assertFalse(data['source_accessed'])
        self.assertIn('不是指标白名单',data['interpretation'])
        summary=capability_for('epri_service_discovery','discover_production_measurements')
        self.assertIn('不是全部生产数据',summary['purpose'])
        self.assertIn('prepare_bus_query',summary['purpose'])

    def test_usage_does_not_promote_unpublished_binding_candidates(self):
        service,tool=fixture({'input_bindings':{'dataset_ref':{'candidates':[{'tool':'hidden','path':'data.ref'},{'tool':'bus__fetch','path':'data.ref'}]}}})
        section=service.describe(tool_name='bus__fetch',section='usage')
        candidates=section['input_bindings']['dataset_ref']['candidates']
        self.assertEqual([c['tool'] for c in candidates],['bus__fetch'])
    def test_platform_schema_changes_change_contract_revision(self):
        service,tool=fixture();platform=SimpleNamespace(name='describe_gateway_contract',inputSchema={'type':'object'},outputSchema={'type':'object'},description='lookup')
        before=RegisteredContracts(service.runtime,[platform]).revision
        platform.inputSchema={'type':'object','properties':{'section':{'type':'string'}}}
        after=RegisteredContracts(service.runtime,[platform]).revision
        self.assertNotEqual(before,after)

    def test_exploration_entrypoints_use_only_published_actual_names(self):
        declaration={'capability_summary':{'exploration':{'role':'definition_lookup','question':'查定义','scope':'不是数值覆盖'}}}
        service,tool=fixture(declaration)
        discovered=service.discover()
        self.assertEqual(discovered['exploration_entrypoints'][0]['tool'],'bus__fetch')
        self.assertEqual(discovered['exploration_entrypoints'][0]['role'],'definition_lookup')
        service.runtime.published=set()
        self.assertEqual(service.discover()['exploration_entrypoints'],[])
