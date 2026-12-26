import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus/src'))
from epri_national_dispatch_bus.business_navigation import resolve_business_query, resolve_business_queries

class Bus:
 def __init__(self):self.calls=[];self.multiple=False
 def search_directory(self,kind,query='',table=None,limit=20,**kwargs):
  self.calls.append((kind,query,table))
  rows={'metrics':[{'MEAS_ID':'11032001','NAME_CHN':'电网发受有功','DESCR':'发受有功','TABLE_NAME_ENG':'SG_CON_PWRGRID_B'}, {'MEAS_ID':'21032001','NAME_CHN':'全口径发受电力','DESCR':'全口径发受电力','TABLE_NAME_ENG':'SG_CON_PWRGRID_B'}, {'MEAS_ID':'11082001','NAME_CHN':'旋转备用容量','DESCR':'调度口径旋转备用容量','TABLE_NAME_ENG':'SG_CON_PWRGRID_B'}, {'MEAS_ID':'60332001','NAME_CHN':'负荷管理有功功率','TABLE_NAME_ENG':'SG_CON_PWRGRID_B'}], 'tables':[{'TABLE_NAME_ENG':'SG_CON_PWRGRID_H_WEATHERLIVE_2026','TABLE_NAME_CHN':'电网气象实况数据_2026','OBJECT_CODE':'0101'}], 'fields':[{'PROPERTY_NAME_ENG':x} for x in ['ID','DATE_TIME','DATASOURCE_ID','TEMPERATURE','RAIN']]}[kind]
  return {'rows':rows,'reported_count':len(rows),'next_page':None,'read_from':'source'}
 def query_model_records(self,*a,**kw):
  self.calls.append(('object',kw));return {'rows':[{'ID':'source-grid','NAME':'北京电网'}]*(2 if self.multiple else 1),'codes':[{'ID':'source-grid'}]*(2 if self.multiple else 1),'reported_count':2 if self.multiple else 1,'next_page':None}

class NavigationTests(unittest.TestCase):
 def resolve(self,goal,**kw):return resolve_business_query(self.bus,goal,object_name='北京电网',start_time='2026-06-15T00:00:00+08:00',end_time='2026-08-16T00:00:00+08:00',**kw)
 def setUp(self):self.bus=Bus()
 def test_load_requires_scope_and_does_not_select_industry_or_control(self):
  r=self.resolve('负荷');self.assertEqual(r['state'],'needs_business_scope');self.assertEqual({x['MEAS_ID'] for x in r['metric_candidates']},{'11032001','21032001'});self.assertEqual(r['next_actions'],[])
 def test_dispatch_load_uses_declared_metric_and_exact_original_window(self):
  r=self.resolve('负荷',business_scope='调度口径');self.assertEqual(r['metric']['MEAS_ID'],'11032001');a=r['next_actions'][0];self.assertEqual(a['tool'],'discover_national_measurements');self.assertEqual(a['arguments']['object_ids'],['source-grid']);self.assertEqual(a['arguments']['end_time'],'2026-08-16T00:00:00+08:00');self.assertIn('applicable_when',a)
 def test_explicit_scope_conflict_stops_single_and_batch_lookups(self):
  self.bus.search_directory=lambda *a,**kw:dict(rows=[
   dict(MEAS_ID='77777',NAME_CHN='含低压分布式口径光伏有功功率',TABLE_NAME_ENG='SG_CON_PWRGRID_B')])
  window=dict(object_name='示例网',start_time='2025-01-01T00:00:00+08:00',end_time='2025-01-02T00:00:00+08:00')
  for goal in ('光伏','77777'):
   scoped=dict(business_scope='调度口径')
   single=resolve_business_query(self.bus,goal,**scoped,**window)
   batches=[resolve_business_queries(self.bus,[goal],**args,**window)
            for args in (scoped,dict(business_scopes=['调度口径']))]
   for row in [single,*(b['resolutions'][0] for b in batches)]:
    self.assertEqual(row['state'],'needs_metric_disambiguation')
    self.assertIn('matching_business_scope',row['missing_inputs'])
    self.assertNotIn('metric',row)
    self.assertNotIn('metric_owner',row)
    self.assertEqual(row['next_actions'],[])
   self.assertTrue(all(b['next_actions']==[] for b in batches))
   accepted=resolve_business_query(self.bus,goal,business_scope='含低压分布式口径',**window)
   self.assertEqual(accepted['next_actions'][0]['arguments']['metric_id'],'77777')
 def test_full_scope_preference_uses_declared_full_metric(self):
  r=self.resolve('负荷',business_scope='全口径优先',sample_minutes=60)
  self.assertEqual(r['metric']['MEAS_ID'],'21032001')
  self.assertEqual(r['selected_scope'],'全口径')
  self.assertEqual(r['requested_scope'],'全口径优先')
  self.assertEqual(r['next_actions'][0]['arguments']['sample_minutes'],60)
  self.assertFalse(r['data_coverage_verified'])
 def test_full_scope_preference_never_silently_falls_back_or_breaks_ties(self):
  original=self.bus.search_directory
  for mode in ('missing','ambiguous'):
   def search(*args,**kwargs):
    result=original(*args,**kwargs)
    if args[0]=='metrics':
     if mode=='missing':result['rows']=[r for r in result['rows'] if r['MEAS_ID']!='21032001']
     else:result['rows'].append(dict(result['rows'][1],MEAS_ID='other-full-metric'))
    return result
   self.bus.search_directory=search
   r=self.resolve('负荷',business_scope='全口径优先')
   self.assertEqual(r['next_actions'],[])
   self.assertNotIn('metric',r)
   self.assertFalse(r['data_coverage_verified'])
 def test_arbitrary_declared_metric_is_supported_not_only_load_and_weather(self):
  r=self.resolve('旋转备用容量');self.assertEqual(r['metric']['MEAS_ID'],'11082001');self.assertEqual(r['state'],'ready_for_binding_lookup')
 def test_ambiguous_objects_do_not_issue_an_execution_action(self):
  self.bus.multiple=True;r=self.resolve('旋转备用容量');self.assertEqual(r['state'],'needs_object_disambiguation');self.assertEqual(r['next_actions'],[])
 def test_weather_uses_live_scalar_fields_not_empty_hourly_wide_table(self):
  r=self.resolve('气温');a=r['next_actions'][0];self.assertEqual(a['tool'],'prepare_national_query');self.assertEqual(a['arguments']['table'],'SG_CON_PWRGRID_H_WEATHERLIVE_2026');self.assertIn('TEMPERATURE',a['arguments']['columns']);self.assertEqual(a['arguments']['page_size'],200);self.assertEqual(a['arguments']['filters'][0]['value'],'source-grid');self.assertIn('precipitation_accumulation_unknown',r['analysis_constraints'])
 def test_cross_year_weather_does_not_drop_years(self):
  r=resolve_business_query(self.bus,'降水',object_name='北京电网',start_time='2025-12-31T00:00:00+08:00',end_time='2026-01-02T00:00:00+08:00');self.assertEqual(r['state'],'needs_declared_year_tables');self.assertEqual(r['next_actions'],[])
 def test_missing_metric_is_not_no_data(self):
  r=self.resolve('不存在的指标');self.assertEqual(r['state'],'metric_definition_unresolved');self.assertFalse(r['data_coverage_verified']);self.assertEqual(r['next_actions'],[])

class ParameterDocumentationTests(unittest.TestCase):
 def test_every_public_parameter_has_provider_specific_guidance(self):
  from epri_national_dispatch_bus import implementation as api
  for _,names in api.GROUPS.values():
   for name in names:
    tool=api.make_tool(getattr(api,name),name)
    for param,schema in tool.parameters.get('properties',{}).items():
     self.assertTrue(schema.get('description'),(name,param))

class BusinessMapTests(unittest.TestCase):
 def test_map_separates_indicators_objects_storage_and_executable_routes(self):
  from epri_national_dispatch_bus.business_map import business_map
  m=business_map();dimensions={d['name'] for d in m['dimensions']}
  self.assertTrue({'业务指标','对象类型','具体对象','存储与年份'}<=dimensions)
  self.assertIn('供需与负荷',{d['name'] for d in m['business_regions']})
  self.assertIn('原始量测',{r['name'] for r in m['routes']})
  self.assertIn('已有结果复用',{r['name'] for r in m['routes']})
