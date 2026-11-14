import unittest
from jsonschema import Draft202012Validator, ValidationError
from epri_service_bus import implementation as impl

class ClientContractTests(unittest.TestCase):
    def schema(self,name):return impl.make_tool(getattr(impl,name),name).parameters
    def test_event_options_reject_unknown_and_require_rule_threshold(self):
        validator=Draft202012Validator(self.schema('detect_measurement_events'))
        for options in ({'type':'threshold'},{'type':'change','threshold':1,'typo':True},{'type':'invented','threshold':1}):
            with self.subTest(options=options),self.assertRaises(ValidationError):validator.validate({'dataset_ref':'a','options':options})
        validator.validate({'dataset_ref':'a','options':{'type':'missing','min_points':2}})
    def test_step_contract_names_operations_and_options(self):
        v=Draft202012Validator(self.schema('prepare_measurement_analysis'))
        for step in ({'id':'x','operation':'unknown','inputs':['a']},{'id':'x','operation':'detect_events','inputs':['a'],'options':{'type':'change'}}, {'id':'x','operation':'summarize','inputs':['a'],'options':{'typo':True}}):
            with self.subTest(step=step),self.assertRaises(ValidationError):v.validate({'steps':[step]})
    def test_all_output_data_is_an_explicit_object_and_core_references_are_typed(self):
        for name in impl.INVESTIGATION_NAMES:
            tool=impl.make_tool(getattr(impl,name),name)
            schema=tool.fn_metadata.output_schema
            self.assertTrue(schema['properties']['data'],name)
            data_ref=schema['properties']['data']['anyOf'][0]['$ref'].split('/')[-1]
            properties=schema['$defs'][data_ref]['properties']
            if name=='search_bus_catalog':
                self.assertIn('objects',properties)
                self.assertIn('next_offset',properties)
                self.assertNotIn('result_ref',properties)  # Direct lookup is not an artifact.
            else:
                self.assertEqual(properties['result_ref']['anyOf'][0]['type'],'string')
    def test_production_exploration_is_explicit_and_fetch_accepts_linked_budget(self):
        self.assertTrue(hasattr(impl,'plan_production_measurement_exploration'))
        self.assertTrue(hasattr(impl,'read_production_measurement_coverage'))
        schema=self.schema('fetch_production_measurements')
        self.assertIn('exploration_ref',schema['properties'])
        v=Draft202012Validator(self.schema('plan_production_measurement_exploration'))
        with self.assertRaises(ValidationError):v.validate({'query_refs':['a'],'budget':{'max_source_attempts':0}})

    def test_long_range_guidance_uses_query_list_instead_of_single_fetch(self):
        from epri_service_bus.response_guidance import attach
        response=attach('prepare_production_measurement_query',{}, {'status':'ok','data':{'query_refs':['a','b']}})
        actions=response['provenance']['next_actions']
        self.assertEqual(actions[0]['tool'],'plan_production_measurement_exploration')
        self.assertEqual(actions[0]['arguments'],{'query_refs':['a','b']})
