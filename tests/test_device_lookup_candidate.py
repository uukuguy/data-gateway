import tempfile,unittest,json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from jsonschema import Draft202012Validator
from epri_service_bus import implementation
from epri_service_bus.model_sources import ModelSources
from epri_service_bus.investigation import Investigation

class DeviceLookupTests(unittest.TestCase):
 def test_public_catalog_exposes_filters_and_numeric_bounds(self):
  schema=implementation.make_tool(implementation.search_bus_catalog,'search_bus_catalog').parameters
  self.assertIn('filters',schema['properties']);self.assertEqual(schema['properties']['limit']['maximum'],100)
  self.assertTrue(list(Draft202012Validator(schema).iter_errors({'source':'prod','limit':101})))
 def test_parent_and_exact_name_select_one_from_duplicate_names(self):
  with tempfile.TemporaryDirectory() as root:
   models=ModelSources({'prod':{'host':'fixture.invalid','origin':'production','tables':{'DEVICE':{'service':'dcloud.model.common.ConModel','columns':['ID','NAME','ST_ID']}}}},Path(root))
   rows=[{'ID':'d1','NAME':'12#机组','ST_ID':'p1'},{'ID':'d2','NAME':'12#机组','ST_ID':'p2'}]
   page={'rows':rows,'source_cells':rows,'reported_count':2,'next_page':None,'read_at':'2020-01-01T00:00:00Z'}
   with patch.object(models,'query',return_value=page):models.refresh('prod','DEVICE')
   s=Investigation.__new__(Investigation);s._models=models;s._catalog_sync=SimpleNamespace(status=lambda source:{'targets':[],'policy':{},'freshness_semantics':'test'})
   filters=[{'field':'ST_ID','op':'eq','value':'p1'},{'field':'NAME','op':'eq','value':'12#机组'}]
   response=s.search_bus_catalog('prod',table='DEVICE',filters=filters,access_mode='cache')
   self.assertEqual(response['data']['total'],1);row=response['data']['objects'][0];self.assertEqual(row['object_id'],'d1');self.assertEqual(row['match_evidence']['filters'],filters)
 def test_key_ref_rejects_capstone_observation_namespace_in_schema(self):
  schema=implementation.make_tool(implementation.prepare_production_measurement_query,'prepare_production_measurement_query').parameters
  args={'route_id':'r','object_id':'o','metric_id':'m','data_source_id':'d','start_time':'2020-01-01T00:00:00+08:00','end_time':'2020-01-01T01:00:00+08:00','key_ref':'program-call:another-task:1'}
  self.assertTrue(list(Draft202012Validator(schema).iter_errors(args)))
 def test_client_call_id_is_retained_by_request_and_source_span(self):
  from data_gateway.diagnostics import Diagnostics,span
  with tempfile.TemporaryDirectory() as root:
   path=Path(root)/'calls.jsonl';d=Diagnostics(path)
   with d.call('fetch',{'task_id':'task','run_id':'attempt','client_call_id':'client-call-1'}) as trace:
    from data_gateway.contracts import result
    self.assertEqual(result('ok',{})['provenance'].get('client_call_id'),'client-call-1')
    with span('source.read') as fields:fields['source_response_received']=True
    d.finish(trace,'ok')
   d.close();rows=[json.loads(line) for line in path.read_text().splitlines()]
   self.assertTrue(all(row.get('client_call_id')=='client-call-1' for row in rows));self.assertEqual(len({r['request_id'] for r in rows}),1)
 def test_page_parameters_are_tool_specific_and_schema_bounded(self):
  fetch=implementation.make_tool(implementation.fetch_production_measurements,'fetch_production_measurements').parameters
  args={'query_ref':'x','page_index':2}
  self.assertTrue(list(Draft202012Validator(fetch).iter_errors(args)))
  self.assertEqual(fetch['properties']['page_size']['maximum'],120)
  read=implementation.make_tool(implementation.read_measurement_result,'read_measurement_result').parameters
  self.assertTrue(list(Draft202012Validator(read).iter_errors({'result_ref':'x','page_size':10})))
  self.assertEqual(read['properties']['limit']['maximum'],500)
 def test_tables_schema_describes_alias_binding_and_wrong_key_ref_kind_fails(self):
  from data_gateway.analysis_store import Store,ReferenceError
  from epri_service_bus.production_measurements import ProductionMeasurements
  schema=implementation.make_tool(implementation.prepare_bus_query,'prepare_bus_query').parameters
  self.assertIn('aliases',schema['properties']['tables']['description'])
  with tempfile.TemporaryDirectory() as root:
   store=Store(Path(root),'test');ref=store.put('production_query',{})
   service=ProductionMeasurements.__new__(ProductionMeasurements);service.store=store
   with self.assertRaises((ValueError,ReferenceError)):service._validate_key(ref,'r','o','m','d')
