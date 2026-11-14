from copy import deepcopy
from types import SimpleNamespace
import unittest
from epri_service_bus.investigation import Investigation
class QueryPolicyDiscoveryTests(unittest.TestCase):
 def test_table_definitions_distinguish_policy_binding_year_and_real_coverage(self):
  service=Investigation.__new__(Investigation)
  service._query_config={'source':{'enabled':True,'allowed_tables':['SG_GRID_H1_MEA_2020'],'max_rows':5000,'timeout_seconds':5}}
  service._model_config={'source':{'enabled':True,'tables':{'SG_GRID_B':{}}}}
  data={'status':'ok','data':{'objects':[{'attributes':{'TABLE_NAME_ENG':name}} for name in ['SG_GRID_H1_MEA_2020','SG_GRID_H1_MEA_2021','SG_GRID_B']]}}
  service._model_operation=lambda *args,**kwargs:deepcopy(data)
  result=service.search_bus_directory('source','tables')['data'];flags=[x['access'] for x in result['objects']]
  self.assertTrue(all(flag['query_configured'] for flag in flags));self.assertFalse(any('table_policy_allowed' in flag for flag in flags))
  self.assertEqual(flags[0]['partition_year'],2020);self.assertTrue(flags[2]['model_binding_configured'])
  self.assertFalse(any(x['data_coverage_verified'] for x in flags));self.assertEqual(result['query_policy']['max_rows'],5000)
  self.assertNotIn('access',data['data']['objects'][0])
