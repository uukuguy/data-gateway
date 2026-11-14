import unittest
from epri_service_bus.response_guidance import attach

class TaskScopedGuidanceTests(unittest.TestCase):
 def guidance(self,name,args,data):return attach(name,args,{'status':'ok','data':data})['provenance']
 def test_object_names_are_not_reused_as_metric_keywords(self):
  for keyword in ['攀煤','12#机组','负荷']:
   p=self.guidance('search_bus_catalog',{'source':'prod','query':keyword},{'objects':[],'total':0})
   self.assertFalse(any(a['tool']=='search_bus_directory' for a in p['next_actions']))
 def test_model_discovery_does_not_expand_all_directories(self):
  p=self.guidance('discover_bus_models',{}, {'sources':{'prod':{}}})
  self.assertFalse(any(a['tool'] in {'search_bus_catalog','search_bus_directory'} for a in p['next_actions']))
 def test_route_discovery_does_not_emit_default_samples_or_full_catalogs(self):
  p=self.guidance('discover_production_measurements',{}, {'routes':{'r':{'source_id':'prod','year':2020}}})
  self.assertFalse(p['next_actions'])
  notes=' '.join(p['exploration_guidance']['notes']);self.assertIn('已知对象',notes);self.assertIn('未知对象',notes)
 def test_missing_cache_is_not_a_mandatory_refresh(self):
  p=self.guidance('search_bus_directory',{'source':'prod','kind':'metrics','query':'有功'}, {'objects':[],'tables':[{'complete':False}],'read_from':'source'})
  self.assertFalse(any(a['tool']=='refresh_bus_directory' for a in p['next_actions']))
  self.assertFalse(any(not a['arguments'].get('query') and a['tool']=='search_bus_directory' for a in p['next_actions']))
 def test_metric_alternatives_declare_conditions_and_missing_evidence(self):
  p=self.guidance('search_bus_directory',{'source':'prod','kind':'metrics','query':'有功'}, {'objects':[{'attributes':{'MEAS_ID':'M','TABLE_NAME_ENG':'SG_DEV_GENERATOR_B'}}]})
  self.assertEqual(p['next_actions'][0]['tool'],'discover_production_measurements')
  for a in p['next_actions']:
   self.assertTrue(a['applicable_when']);self.assertTrue(a['addresses_missing_inputs']);self.assertTrue(a['alternative_group'])
 def test_exact_key_chain_still_uses_issued_gateway_reference(self):
  p=self.guidance('discover_production_measurement_keys',{}, {'result_ref':'key-ref','keys':[{'prepare_arguments':{'route_id':'r','object_id':'o','metric_id':'m','data_source_id':'d','start_time':'start','end_time':'end'}}]})
  self.assertEqual(p['next_actions'][0]['arguments']['key_ref'],'key-ref')
