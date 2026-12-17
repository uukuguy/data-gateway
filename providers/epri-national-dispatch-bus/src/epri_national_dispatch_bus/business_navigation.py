"""Business intent to source-directory evidence and schema-valid conditional actions.

No invented identifiers, no business scans, and no selection by result position.
"""
from datetime import timedelta
from zoneinfo import ZoneInfo
from .planning import aware

OBJECTS={
 '电网':('container','SG_CON_PWRGRID_B','PwrgridConMeasure'),
 '电厂':('container','SG_CON_PLANT_B','PlantConMeasure'),
 '变电站':('container','SG_CON_SUBSTATION_B','SubstationConMeasure'),
 '断面':('container','SG_CON_SECTION_B','SectionConMeasure'),
 '直流系统':('container','SG_CON_HVDCSYS_B','HvdcsysConMeasure'),
 '换流器':('container','SG_CON_CONVERTER_B','ConverterConMeasure'),
 '发电机':('generation','SG_DEV_GENERATOR_B','GeneratorDevMeasure'),
 '交流线路':('transmission','SG_DEV_ACLINE_B','AclineDevMeasure'),
 '母线':('transformation','SG_DEV_BUSBAR_B','BusbarDevMeasure'),
 '变压器绕组':('transformation','SG_DEV_TRANSFMWD_B','TransformerWindDevMeasure')}
LOAD_NAMES={'调度口径':{'电网发受有功','调度口径发受电有功功率'},'全社会口径':{'全口径发受电力','全社会口径发受电有功功率'},'含低压分布式口径':{'含低压分布式口径发受电有功功率'}}
LOAD_TERMS={'负荷','负荷曲线','电网负荷','运行负荷','电网运行负荷','用电负荷','省网负荷','省网实际有功负荷'}
WEATHER={'气温':'TEMPERATURE','温度':'TEMPERATURE','降水':'RAIN','降水量':'RAIN','雨量':'RAIN'}
ALIASES={'发电有功':{'电网发电有功','发电有功'},'受电有功':{'电网受电有功','受电有功'},'发受有功':{'电网发受有功','发受有功'}}


def action(tool,arguments,purpose,missing,alternative='business_access'):
 return {'tool':tool,'arguments':arguments,'purpose':purpose,'applicable_when':'用户目标需要此项证据，且尚无相同准确范围的可复用结果',
         'addresses_missing_inputs':missing,'alternative_group':alternative}


def resolve_business_query(bus,business_goal,object_type='电网',object_name=None,start_time=None,end_time=None,business_scope=None,sample_minutes=1,preloaded_model=None):
 if not isinstance(business_goal,str) or not business_goal.strip() or len(business_goal)>128:raise ValueError('Bounded business metric name required')
 if object_type not in OBJECTS:raise ValueError('Unsupported object type')
 if business_scope is not None and business_scope not in {*LOAD_NAMES,'全口径优先'}:raise ValueError('Unsupported business scope')
 if type(sample_minutes)is not int or sample_minutes<1 or sample_minutes>60 or 60%sample_minutes:raise ValueError('Sampling must divide 60 minutes')
 if bool(start_time)!=bool(end_time):raise ValueError('Both original time endpoints required')
 if start_time:
  start,end=(aware(t).astimezone(ZoneInfo('Asia/Shanghai')) for t in (start_time,end_time))
  if start>=end or any(t.second or t.microsecond for t in (start,end)):raise ValueError('Increasing minute-aligned original window required')
 if object_name is not None and (not isinstance(object_name,str) or not object_name.strip() or len(object_name)>128):raise ValueError('Bounded object name required')
 goal=business_goal.strip();domain,table,method=OBJECTS[object_type]
 out={'business_goal':goal,'object_type':object_type,'object_table':table,'requested_scope':business_scope,'state':'needs_inputs','data_coverage_verified':False,
      'evidence_stage':'directory_resolution_only','next_actions':[],'missing_inputs':[],
      'parameter_sources':{'object_id':'国调对象目录原编码','metric_id':'同一对象基础表的国调指标目录','data_source_id':'准确对象/指标的源记录或已核实RPC绑定','time':'原用户窗口，不改日期或采样','unit':'源明确单位契约；未知保持未知'},
      'analysis_constraints':['unit_not_verified','business_quality_unknown','directory_definition_is_not_numeric_coverage']}
 if not object_name:out['missing_inputs'].append('object_name')
 else:
  model=preloaded_model if preloaded_model is not None else bus.query_model_records(domain,table,['ID','NAME'],filters={'NAME':object_name},page_size=20)
  out['object_candidates']=model['rows'];out['object_read_from']=model.get('read_from','source')
  if model['reported_count']!=1 or len(model['rows'])!=1 or model.get('next_page'):
   out['state']='needs_object_disambiguation';out['missing_inputs'].append('unique_object_identity')
  else:
   codes=(model.get('codes') or [{}])[0];identity=codes.get('ID') or model['rows'][0].get('ID')
   if not identity:out['missing_inputs'].append('source_object_id')
   else:out['object']={'id':str(identity),'name':model['rows'][0].get('NAME'),'table':table}
 if not start_time:out['missing_inputs']+=['start_time','end_time']
 if goal in WEATHER:
  out['analysis_constraints']+=['precipitation_accumulation_unknown','temperature_spatial_representativeness_unknown']
  if object_type!='电网':out['state']='needs_spatial_weather_mapping';out['missing_inputs'].append('weather_object_mapping');return out
  declared=bus.search_directory('tables',query='电网气象实况',limit=200)
  years=list(range(start.year,(end-timedelta(microseconds=1)).year+1)) if start_time else []
  required=['SG_CON_PWRGRID_H_WEATHERLIVE_'+str(y) for y in years];available={r['TABLE_NAME_ENG'] for r in declared['rows']}
  out['declared_tables']=sorted(available);out['required_years']=years
  if declared.get('next_page') or set(required)-available:
   out['state']='needs_declared_year_tables';out['missing_inputs'].append('declared_weather_year_tables');return out
  for name in required:
   columns=['ID','DATE_TIME','DATASOURCE_ID',WEATHER[goal]]
   definitions=bus.search_directory('fields',table=name,limit=200)
   if definitions.get('next_page') or set(columns)-{r['PROPERTY_NAME_ENG'] for r in definitions['rows']}:
    out['state']='needs_source_fields';out['missing_inputs'].append('declared_weather_columns');out['next_actions']=[];return out
  if out['missing_inputs']:return out
  out['state']='ready_for_records_prepare';out['value_field']=WEATHER[goal];out['spatial_scope']='源电网ID对应的气象记录；不等同城市/站点或区域面积加权实况'
  china=ZoneInfo('Asia/Shanghai')
  for year,name in zip(years,required):
   lower=max(start,start.replace(year=year,month=1,day=1,hour=0,minute=0));upper=min(end,start.replace(year=year+1,month=1,day=1,hour=0,minute=0))
   filters=[{'field':'ID','op':'eq','value':out['object']['id']},{'field':'DATE_TIME','op':'gte','value':lower.astimezone(china).strftime('%Y-%m-%d %H:%M:%S')},{'field':'DATE_TIME','op':'lt','value':upper.astimezone(china).strftime('%Y-%m-%d %H:%M:%S')}]
   out['next_actions'].append(action('prepare_national_query',{'table':name,'columns':['ID','DATE_TIME','DATASOURCE_ID',WEATHER[goal]],'filters':filters,'page_size':200},'按源实况字段准备原窗口；后续按实际数据源分别读取，不把空宽表当全部气象缺失',['observed_numeric_records'],'weather_year_'+str(year)))
  return out
 if business_scope is None:
  meas_service=getattr(bus,'measurements',None)
  defaults=meas_service().resolve_default_metric(method,goal) if callable(meas_service) else []
  if defaults:
   if goal in LOAD_TERMS:
    out['semantic_family']='regional_operating_load'
    out['analysis_constraints'].append('发受有功口径须原名披露，不能未经依据等同全社会终端用电负荷或行业负荷')
   chosen=defaults[0]
   metric_row={'MEAS_ID':str(chosen['metric_id']),'NAME_CHN':chosen.get('name',goal),'TABLE_NAME_ENG':table}
   out['metric_read_from']='metric_defaults'
   out['metric_defaults_version']=meas_service().metric_defaults_version
   out['metric_default']=dict(chosen)
   out['metric_default_candidates']=[dict(candidate) for candidate in defaults]
   out['metric_candidates']=[metric_row]
   out['metric']=metric_row
   if out['missing_inputs']:return out
   out['state']='ready_for_binding_lookup'
   out['next_actions']=[action('discover_national_measurements',{'method':method,'object_ids':[out['object']['id']],'metric_id':metric_row['MEAS_ID'],'start_time':start_time,'end_time':end_time,'sample_minutes':sample_minutes,'lookup_source':True},'核实准确对象/指标的数据源绑定；多个源分别列出，不能混算',['data_source_binding'])]
   return out
 definitions=bus.search_directory('metrics',query='发受' if goal in LOAD_TERMS else goal,table=table,limit=200);rows=definitions['rows'];out['metric_read_from']=definitions.get('read_from','source')
 if definitions.get('next_page'):
  out['state']='metric_catalog_incomplete';out['missing_inputs'].append('complete_scoped_metric_definitions');return out
 # Even if a fixture/cache returns extra rows, unrelated object definitions cannot win.
 rows=[r for r in rows if r.get('TABLE_NAME_ENG')==table]
 if goal in LOAD_TERMS:
  selected_scope='全社会口径' if business_scope=='全口径优先' else business_scope
  out['semantic_family']='regional_operating_load';names=LOAD_NAMES.get(selected_scope,set().union(*LOAD_NAMES.values()))
  out['selected_scope']=selected_scope
  if business_scope=='全口径优先':
   out['scope_selection']={'policy':'prefer_declared_full_scope','fallback':'requires_explicit_scope_selection',
                           'basis':'same_object_table_metric_directory; not numeric coverage or terminal consumption equivalence'}
  matches=[r for r in rows if r.get('NAME_CHN') in names]
  out['analysis_constraints'].append('发受有功口径须原名披露，不能未经依据等同全社会终端用电负荷或行业负荷')
  if not business_scope:out['missing_inputs'].append('business_scope');out['state']='needs_business_scope'
 else:
  names=ALIASES.get(goal,{goal});matches=[r for r in rows if r.get('MEAS_ID')==goal or r.get('NAME_CHN') in names]
  if not matches:matches=[r for r in rows if goal in r.get('NAME_CHN','')]
 out['metric_candidates']=matches
 if len(matches)!=1:
  if out['state']!='needs_business_scope':out['state']='needs_metric_disambiguation' if matches else 'metric_definition_unresolved'
  out['missing_inputs'].append('unique_applicable_metric');return out
 out['metric']=matches[0]
 if out['missing_inputs']:return out
 out['state']='ready_for_binding_lookup'
 out['next_actions']=[action('discover_national_measurements',{'method':method,'object_ids':[out['object']['id']],'metric_id':str(matches[0]['MEAS_ID']),'start_time':start_time,'end_time':end_time,'sample_minutes':sample_minutes,'lookup_source':True},'核实准确对象/指标的数据源绑定；多个源分别列出，不能混算',['data_source_binding'])]
 return out


def resolve_business_queries(bus,business_goals,object_type='电网',object_name=None,start_time=None,end_time=None,business_scope=None,sample_minutes=1):
 if not isinstance(business_goals,list) or not 1<=len(business_goals)<=6 or any(not isinstance(g,str) or not g.strip() or len(g)>128 for g in business_goals):
  raise ValueError('Select 1–6 nonempty bounded business goals')
 if object_type not in OBJECTS:raise ValueError('Unsupported object type')
 if object_name is not None and (not isinstance(object_name,str) or not object_name.strip() or len(object_name)>128):
  raise ValueError('Bounded object name required')
 domain,table,_=OBJECTS[object_type]
 preloaded_model=bus.query_model_records(domain,table,['ID','NAME'],filters={'NAME':object_name},page_size=20) if object_name else None
 resolutions=[];grouped_meas={};other_actions=[];missing=[];states={}
 for goal in business_goals:
  resolved=resolve_business_query(
   bus,goal,object_type=object_type,object_name=object_name,
   start_time=start_time,end_time=end_time,business_scope=business_scope,
   sample_minutes=sample_minutes,preloaded_model=preloaded_model,
  )
  resolutions.append(resolved)
  states[resolved['business_goal']]=resolved['state']
  for m in resolved.get('missing_inputs',[]):
   if m not in missing:missing.append(m)
  for act in resolved.get('next_actions',[]):
   if act.get('tool')=='discover_national_measurements':
    args=act['arguments']
    gkey=(args['method'],tuple(args['object_ids']),args.get('start_time'),args.get('end_time'),args.get('sample_minutes',1))
    grouped_meas.setdefault(gkey,[]).append(args['metric_id'])
   else:
    other_actions.append(act)
 next_actions=[]
 for (method,obj_tuple,st,et,sm),mids in grouped_meas.items():
  unique_mids=list(dict.fromkeys(mids))
  args={'method':method,'object_ids':list(obj_tuple),'start_time':st,'end_time':et,'sample_minutes':sm,'lookup_source':True}
  if len(unique_mids)==1:
   args['metric_id']=unique_mids[0]
   purpose='核实准确对象/指标的数据源绑定；多个源分别列出，不能混算'
  else:
   args['metric_ids']=unique_mids
   purpose='单次批量核实同对象多个指标的数据源绑定与声明状态，减少多轮发现调用'
  next_actions.append(action('discover_national_measurements',args,purpose,['data_source_binding']))
 next_actions.extend(other_actions)
 ready_count=sum(1 for r in resolutions if r['state']=='ready_for_binding_lookup')
 return {
  'resolutions':resolutions,
  'next_actions':next_actions,
  'missing_inputs':missing,
  'states':states,
  'summary':{'total':len(resolutions),'ready_for_binding_lookup':ready_count,'unresolved':len(resolutions)-ready_count},
 }
