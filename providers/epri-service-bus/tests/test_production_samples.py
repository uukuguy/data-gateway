import json,tempfile,unittest
from pathlib import Path
from data_gateway.analysis_store import Store
from epri_service_bus.model_sources import ModelSources
from epri_service_bus.production_measurements import ProductionMeasurements
from epri_service_bus.measurement import SourceError
from test_production_measurements import CONFIG,ROUTES

class SampleTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.calls=[];self.fail=False
  owner=self
  class Transport:
   def _exchange(self,command,timeout=None):
    owner.calls.append((command,timeout))
    if owner.fail:raise SourceError('source_timeout','fixture')
    return json.dumps({'code':200,'data':{'count':1,'values':[owner.row]}}).encode()+b'\ndubbo>'
  self.row={'ID':'obj','MEAS_TYPE':'metric','DATASOURCE_ID':'agency','CREATE_TIME':'2020-01-01 03:00:00',**{f'V{i:02d}':None for i in range(60)}};self.row['V00']=7.0
  models=ModelSources(CONFIG,Path(self.tmp.name),lambda c:Transport());self.service=ProductionMeasurements(models,ROUTES,Store(Path(self.tmp.name)/'a','test'))
 def test_unknown_object_and_time_can_discover_real_numeric_sample(self):
  found=self.service.discover_samples('grid2020',limit=1)
  self.assertEqual(len(self.calls),1);self.assertLessEqual(self.calls[0][1],5)
  key=found['keys'][0];self.assertEqual(key['prepare_arguments']['start_time'],'2020-01-01T03:00:00+08:00');self.assertEqual(key['numeric_points_observed'],1)
  self.service._validate_key(found['result_ref'],'grid2020','obj','metric','agency')
  self.assertFalse(found['whole_route_coverage_verified']);self.assertNotIn('ORDER BY',self.calls[0][0].decode())
 def test_null_slots_do_not_become_numeric_evidence(self):
  self.row['V00']=None;found=self.service.discover_samples('grid2020');self.assertEqual(found['keys'],[]);self.assertEqual(found['records_observed'],1);self.assertEqual(found['load_state'],'unknown')
 def test_source_failure_not_retried(self):
  self.fail=True
  with self.assertRaises(SourceError):self.service.discover_samples('grid2020')
  self.assertEqual(len(self.calls),1)
 def test_out_of_partition_year_not_prepared(self):
  self.row['CREATE_TIME']='2018-01-01 03:00:00';found=self.service.discover_samples('grid2020');self.assertFalse(found['keys']);self.assertEqual(found['rejected_sample_rows'],1)
 def test_empty_fetch_has_local_scope_not_unloaded_claim(self):
  from unittest.mock import patch
  prepared=self.service.prepare('grid2020','obj','metric','agency','2020-01-01T00:00:00+08:00','2020-01-01T01:00:00+08:00')
  raw=json.dumps({'code':200,'data':{'count':0,'values':[]}}).encode()+b'\ndubbo>'
  with patch.object(self.service.models,'transport_factory') as factory:
   factory.return_value._exchange.return_value=raw
   fetched=self.service.fetch(prepared['query_ref'],page_size=1)
  assessment=fetched['result_assessment'];self.assertFalse(assessment['records_found']);self.assertEqual(assessment['load_state'],'unknown');self.assertTrue(assessment['pagination_complete']);self.assertFalse(assessment['whole_route_coverage_verified'])
