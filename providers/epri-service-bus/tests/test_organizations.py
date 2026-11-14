import json
from pathlib import Path
import tempfile
import unittest
from epri_service_bus.model_sources import ModelSources
from epri_service_bus.organizations import Organizations
from epri_service_bus.measurement import SourceError

TABLE='SG_ORG_DCC_B'
CONFIG={'production':{'host':'production.invalid','origin':'production','tables':{
 TABLE:{'service':'dcloud.model.common.OrgModel','columns':['ID','NAME','PARENT_ID','LEVEL'],'label':'调度机构'},
 'SG_ORG_GRIDCOM_B':{'service':'dcloud.model.common.OrgModel','columns':['ID','NAME'],'label':'电网公司'}}}}

class Transport:
 def __init__(self):self.calls=[];self.fail_parent=False
 def _exchange(self,command,timeout=None):
  self.calls.append(command)
  self.last=json.loads(command.decode().split('.getDataList(',1)[1].split(')\r\n',1)[0])
  requested=self.last.get('filter','')
  if "ID='parent'" in requested:
   if self.fail_parent:raise SourceError('source_timeout','upstream timeout')
   items=[{'ID':'parent','NAME':'Parent','PARENT_ID':'','LEVEL':'1'}]
  elif "ID='missing'" in requested:items=[]
  else:items=[{'ID':'child','NAME':'Child','PARENT_ID':'parent','LEVEL':'2'}]
  cells=[{k:{'code':v,'value':('Parent label' if k=='PARENT_ID' and v else v)} for k,v in r.items() if k in self.last['propertyList'].split(',')} for r in items]
  return json.dumps({'code':'200','data':{'count':len(cells),'values':cells}}).encode()+b'\ndubbo>'

class OrganizationTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
  self.transport=Transport();self.models=ModelSources(CONFIG,Path(self.temp.name),lambda c:self.transport);self.org=Organizations(self.models)
 def test_detail_really_calls_orgmodel_with_bounded_id_filter_and_parent(self):
  data=self.org.get('production','child')
  self.assertEqual(data['organization']['ID'],'child')
  self.assertEqual(data['parent']['ID'],'parent')
  self.assertEqual(data['source_codes']['PARENT_ID'],'parent')
  self.assertEqual(len(self.transport.calls),2)
  for command in self.transport.calls:self.assertIn(b'dcloud.model.common.OrgModel.getDataList(',command)
  self.assertEqual(self.transport.last['pageSize'],1)
  self.assertEqual(data['children_lookup']['arguments']['parent_id'],'child')
 def test_local_search_and_parent_filter_reuse_bus_index_without_source(self):
  self.models.refresh('production',TABLE,page_size=1)
  self.transport.calls.clear()
  found=self.org.find('production',parent_id='parent')
  self.assertEqual(found['organizations'][0]['object_id'],'child')
  self.assertEqual(found['organizations'][0]['source_codes']['PARENT_ID'],'parent')
  self.assertFalse(found['source_accessed']);self.assertEqual(self.transport.calls,[])
  self.assertEqual(self.org.find('production',parent_id='other')['organizations'],[])
 def test_parent_failure_retains_successful_organization(self):
  self.transport.fail_parent=True
  data=self.org.get('production','child')
  self.assertEqual(data['organization']['ID'],'child');self.assertIsNone(data['parent'])
  self.assertEqual(data['_gaps'][0]['reason'],'organization_parent_unavailable')
 def test_missing_organization_not_fabricated(self):
  data=self.org.get('production','missing')
  self.assertFalse(data['found']);self.assertIsNone(data['organization'])
 def test_unconfigured_kind_does_not_contact_any_source(self):
  with self.assertRaises(ValueError):self.org.get('production','child',organization_type='personnel')
  self.assertEqual(self.transport.calls,[])
 def test_wrong_returned_id_is_rejected(self):
  with self.assertRaises(SourceError):self.org.get('production','different-id')
 def test_real_bound_tool_uses_orgmodel_and_preserves_partial_parent_result(self):
  import asyncio
  from types import SimpleNamespace
  from data_gateway.contracts import Settings
  from data_gateway.catalog import Catalog
  from epri_service_bus import implementation
  host=SimpleNamespace(catalog=Catalog(Settings(service_bus_models=CONFIG,limits={'cache_path':None}),Path(self.temp.name)))
  path=Path(__file__).resolve().parents[3]/'src/data_gateway/assets/toolsets/defaults/epri_service_discovery.json'
  bindings=implementation.load(host,json.loads(path.read_text()))
  host._bus_investigations['epri-service-bus']._models=self.models
  target='epri_service_bus.implementation:get_bus_organization'
  self.transport.fail_parent=True
  packet=asyncio.run(bindings[target].run({'source':'production','organization_id':'child'}))
  self.assertEqual(packet['status'],'partial')
  self.assertEqual(packet['data']['organization']['ID'],'child')
  self.assertTrue(packet['provenance']['source_accessed'])
  self.assertEqual(packet['gaps'][0]['reason'],'organization_parent_unavailable')

 def test_self_parent_is_preserved_without_inventing_a_root_or_child(self):
  original=self.transport._exchange
  def self_parent(*args,**kwargs):
   raw=original(*args,**kwargs);packet=json.loads(raw.split(b'\ndubbo>',1)[0])
   packet['data']['values'][0]['PARENT_ID']={'code':'child','value':'Child'}
   return json.dumps(packet).encode()+b'\ndubbo>'
  self.transport._exchange=self_parent
  data=self.org.get('production','child')
  self.assertEqual(data['parent_state'],'self_reference');self.assertEqual(data['_gaps'],[])
  self.models.refresh('production',TABLE,page_size=1)
  self.assertEqual(self.org.find('production',parent_id='child')['organizations'],[])

 def test_generic_cache_filter_is_structured_and_validated(self):
  with self.assertRaises(ValueError):self.models.search('production',table=TABLE,filters=[{'field':'ID','op':'sql','value':'1=1'}])
  with self.assertRaises(ValueError):self.models.search('production',table=TABLE,filters=[{'field':'ID; DROP TABLE state','op':'eq','value':'x'}])
  self.assertEqual(self.transport.calls,[])

if __name__=='__main__':unittest.main()
