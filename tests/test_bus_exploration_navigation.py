import unittest
from epri_service_bus.response_guidance import attach
from epri_service_bus.tool_guidance import capability_for
class ExplorationNavigationTests(unittest.TestCase):
 def actions(self,name,args,data):return attach(name,args,{'status':'ok','data':data})['provenance']
 def test_object_search_keeps_metric_keyword_semantics_separate(self):
  p=self.actions('search_bus_catalog',{'source':'prod','query':'负荷'},{'objects':[],'total':0})
  self.assertFalse(any(a['tool']=='search_bus_directory' for a in p['next_actions']))
  self.assertIn('对象',p['exploration_guidance']['scope'])
 def test_discovery_does_not_require_complete_metric_and_table_catalogs(self):
  p=self.actions('discover_production_measurements',{}, {'routes':{'grid':{'source_id':'prod','year':2020}}})
  kinds={a['arguments'].get('kind') for a in p['next_actions'] if a['tool']=='search_bus_directory'}
  self.assertEqual(kinds,set())
  self.assertIn('不等于',p['exploration_guidance']['scope'])
 def test_metric_uses_declared_table_to_find_historical_tables(self):
  p=self.actions('search_bus_directory',{'source':'prod','kind':'metrics','query':'发受电力'}, {'objects':[{'attributes':{'MEAS_ID':'21032001','TABLE_NAME_ENG':'SG_CON_PWRGRID_B'}}]})
  self.assertTrue(any(a['arguments'].get('kind')=='tables' and a['arguments'].get('query')=='SG_CON_PWRGRID' for a in p['next_actions']))
 def test_normal_fields_offer_offline_preparation_but_historical_never_guesses_keys(self):
  p=self.actions('search_bus_directory',{'source':'prod','kind':'fields','table':'SG_X_B'},{'objects':[{'attributes':{'PROPERTY_NAME_ENG':'ID'}}]})
  self.assertTrue(any(a['tool']=='prepare_bus_query' for a in p['next_actions']))
  h=self.actions('search_bus_directory',{'source':'prod','kind':'fields','table':'SG_X_H1_MEA_2019'},{'objects':[{'attributes':{'PROPERTY_NAME_ENG':c}} for c in ['ID','MEAS_TYPE','DATASOURCE_ID','CREATE_TIME']]})
  self.assertFalse(any(a['tool']=='prepare_bus_query' for a in h['next_actions']))
  self.assertIn('data_source_id',h['exploration_guidance']['missing_inputs'])
 def test_discovery_summaries_have_provider_owned_exploration_roles(self):
  for name in ['discover_bus_models','discover_production_measurements','search_bus_directory','search_bus_catalog']:
   self.assertTrue(capability_for('epri_service_discovery',name)['exploration']['role'])

 def test_runtime_resolves_actions_to_actual_published_tools_and_filters_hidden(self):
  import asyncio,json,os,tempfile
  from pathlib import Path
  from unittest.mock import patch
  from data_gateway.instance_context import InstanceContext
  from data_gateway.toolset_management import ToolsetManagement
  from jsonschema import Draft202012Validator
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);config=root/'gateway.json';config.write_text(json.dumps({'limits':{'cache_path':None},'service_bus_models':{'prod':{'host':'bus.invalid','origin':'production','tables':{}}},'service_bus_queries':{'prod':{'service':'dcloud.model.common.ConModel'}},'tool_selection':{'toolsets':{'epri_service_discovery':True,'epri_structured_query':True}}}))
   with patch.dict(os.environ,{'DATA_GATEWAY_STATE_DIR':str(root/'state')}):
    runtime=ToolsetManagement(InstanceContext.from_file(config),root/'state').runtime
    name=next(n for n in runtime.published if runtime.tools[n].definition.tool_id=='discover_bus_models')
    async def check():
     with patch('socket.socket.connect',side_effect=AssertionError('Discovery guidance must not read source')):
      result=await runtime.call(name,{})
     p=result.structuredContent['provenance'];self.assertEqual(p['next_action_scope'],'published');self.assertEqual(p['next_actions'],[])
     action={'tool':'search_bus_directory','arguments':{'source':'prod','kind':'metrics','query':'目标指标','limit':20},'purpose':'仅补缺失指标定义','applicable_when':'用户指标语义尚未确认','addresses_missing_inputs':['metric_definition'],'alternative_group':'measurement_access'}
     result=runtime._resolve_next_actions(runtime.tools[name],{'status':'ok','data':{},'provenance':{'next_action_scope':'provider','next_actions':[action]}})
     p=result.structuredContent['provenance'];self.assertEqual(len(p['next_actions']),1);self.assertEqual(p['next_actions'][0]['applicable_when'],action['applicable_when'])
     for action in p['next_actions']:
      self.assertIn(action['tool'],runtime.published);Draft202012Validator(runtime.tools[action['tool']].definition.input_schema).validate(action['arguments'])
     hidden={n for n in runtime.published if runtime.tools[n].definition.tool_id=='search_bus_directory'};runtime.published-=hidden
     result=await runtime.call(name,{})
     self.assertTrue(all(a['tool'] not in hidden for a in result.structuredContent['provenance']['next_actions']))
    asyncio.run(check())
