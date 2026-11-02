import unittest
from data_gateway.result_assessment import assess
class AssessmentTests(unittest.TestCase):
 def test_quality_findings_do_not_imply_execution_failure(self):
  r={'status':'partial','data':{},'gaps':[{'reason':'path_members_missing','message':'id'}]}
  assess('get_transfer_route_paths',r)
  self.assertEqual(r['provenance']['result_assessment']['execution_status'],'succeeded')
  self.assertEqual(r['status'],'partial');self.assertEqual(len(r['gaps']),1)
 def test_unknown_or_execution_failure_is_not_promoted(self):
  for status,reason in [('partial','source_timeout'),('error','path_members_missing')]:
   r={'status':status,'data':{},'gaps':[{'reason':reason}]};assess('get_transfer_route_paths',r)
   self.assertEqual(r['provenance']['result_assessment']['execution_status'],'not_confirmed')

 def test_section_without_optional_relation_is_still_executed(self):
  r={'status':'partial','data':{},'gaps':[{'reason':reason} for reason in ['relation_not_provided','section_members_not_resolved','section_calculation_not_verified']]}
  assess('get_section_definition',r)
  self.assertEqual(r['provenance']['result_assessment']['execution_status'],'succeeded')
  r['gaps'].append({'reason':'relation_incomplete'})
  assess('get_section_definition',r)
  self.assertEqual(r['provenance']['result_assessment']['execution_status'],'not_confirmed')
