"""Business intent to source-directory evidence and schema-valid conditional actions.

No invented identifiers, no business scans, and no selection by result position.
"""
from copy import deepcopy
from datetime import timedelta
from zoneinfo import ZoneInfo
from .planning import aware
from .navigation_policy import check_scope, metric_step, source_choice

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
LOAD_NAMES={'调度口径':{'电网发受有功','调度口径发受电有功功率'},'全口径优先':{'全口径发受电力'},'全社会口径':{'全社会口径发受电有功功率'},'直调口径':{'直调口径发受电有功功率'},'并网口径':{'并网口径发受电有功功率'},'含低压分布式口径':{'含低压分布式口径发受电有功功率'}}
GRID_METRIC_ALIASES = {
 prefix + scope + suffix: canonical
 for prefix in ('', '电网')
 for scope in ('含低压分布', '含低压分布式', '含低压分布式口径')
 for suffix, canonical in (
  ('负荷', '含低压分布式口径发受电有功功率'),
  ('光伏', '含低压分布式口径光伏有功功率'),
  ('发受电电力', '含低压分布式口径发受电有功功率'),
  ('光伏发电电力', '含低压分布式口径光伏有功功率'),
 )
}
LOAD_TERMS={'负荷','负荷曲线','电网负荷','运行负荷','电网运行负荷','用电负荷','省网负荷','省网实际有功负荷'}
WEATHER={'气温':'TEMPERATURE','温度':'TEMPERATURE','降水':'RAIN','降水量':'RAIN','雨量':'RAIN'}
ALIASES={'发电有功':{'电网发电有功','发电有功'},'受电有功':{'电网受电有功','受电有功'},'发受有功':{'电网发受有功','发受有功'}}


def action(tool,arguments,purpose,missing,alternative='business_access'):
 return {'tool':tool,'arguments':arguments,'purpose':purpose,'applicable_when':'用户目标需要此项证据，且尚无相同准确范围的可复用结果',
         'addresses_missing_inputs':missing,'alternative_group':alternative}


def _validate_goal(goal, object_type, object_name, scope, start, end, sample, page, size):
    """Validate all user-controlled constraints before the first catalog or bridge read."""
    if not isinstance(goal, str) or not goal.strip() or len(goal) > 128:
        raise ValueError('Bounded business metric name required')
    if object_type not in OBJECTS:
        raise ValueError('Unsupported object type')
    if scope is not None and scope not in LOAD_NAMES:
        raise ValueError('Unsupported business scope')
    if type(sample) is not int or not 1 <= sample <= 60 or 60 % sample:
        raise ValueError('Sampling must divide 60 minutes')
    if type(page) is not int or not 1 <= page <= 1000000 or type(size) is not int or not 1 <= size <= 50:
        raise ValueError('Invalid choice page')
    if (start is None) != (end is None):
        raise ValueError('Both original time endpoints required')
    if start is not None:
        lo, hi = aware(start), aware(end)
        if lo >= hi or any(t.second or t.microsecond for t in (lo, hi)):
            raise ValueError('Increasing minute-aligned original window required')
    if object_name is not None and (not isinstance(object_name, str) or not object_name.strip() or len(object_name) > 128):
        raise ValueError('Bounded object name required')
    if object_type == '电网':
        embedded = {value for marker, value in (
            ('全社会', '全社会口径'), ('全口径', '全口径优先'), ('直调口径', '直调口径'),
            ('并网口径', '并网口径'), ('含低压分布式口径', '含低压分布式口径'), ('调度口径', '调度口径'),
        ) if marker in goal}
        if len(embedded) > 1 or (scope and embedded and scope not in embedded):
            raise ValueError('Business goal and explicit scope conflict')
        return next(iter(embedded), None)
    return None


def _resolve_business_query(bus,business_goal,object_type='电网',object_name=None,start_time=None,end_time=None,business_scope=None,sample_minutes=1,preloaded_model=None,preloaded_metrics=None):
 goal=business_goal.strip();domain,table,method=OBJECTS[object_type]
 out={'business_goal':goal,'object_type':object_type,'object_table':table,'requested_scope':business_scope,'state':'needs_inputs','data_coverage_verified':False,
      'evidence_stage':'directory_resolution_only','next_actions':[],'missing_inputs':[],
      'parameter_sources':{'object_id':'国调对象目录原编码','metric_id':'对象基础表或 OBJ_ID 匹配的国调指标目录','data_source_id':'准确对象/指标的源记录或已核实RPC绑定','time':'原用户窗口，不改日期或采样','unit':'源明确单位优先；未显式声明时按国调电网业内缺省单位解释'},
      'analysis_constraints':['business_quality_unknown','directory_definition_is_not_numeric_coverage']}
 if not object_name:out['missing_inputs'].append('object_name')
 else:
  model=preloaded_model if preloaded_model is not None else bus.query_model_records(domain,table,['ID','NAME'],filters={'NAME':object_name},page_size=20)
  model_codes=model.get('codes') or []
  out['object_candidates']=[{**row,'ID':(model_codes[i].get('ID') if i<len(model_codes) else None) or row.get('ID')} for i,row in enumerate(model['rows'])]
  out['object_read_from']=model.get('read_from','source')
  if model['reported_count']!=1 or len(model['rows'])!=1 or model.get('next_page'):
   out['state']='needs_object_disambiguation';out['missing_inputs'].append('unique_object_identity')
  else:
   codes=(model.get('codes') or [{}])[0];identity=codes.get('ID') or model['rows'][0].get('ID')
   if not identity:out['missing_inputs'].append('source_object_id')
   else:out['object']={'id':str(identity),'name':model['rows'][0].get('NAME'),'table':table}
 if not start_time:out['missing_inputs']+=['start_time','end_time']
 if goal in WEATHER:
  if start_time:
   start,end=(aware(t).astimezone(ZoneInfo('Asia/Shanghai')) for t in (start_time,end_time))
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
 meas_service=getattr(bus,'measurements',None)
 defaults=[]
 if callable(meas_service):
  service=meas_service()
  if business_scope is None:
   defaults=service.resolve_default_metric(method,goal)
  elif preloaded_metrics is None:
   from .data_atlas import extract_metric_facets, SCOPE_TAGS
   from .navigation_policy import scoped_default
   factory=getattr(service,'directory_catalog',None)
   active=getattr(factory() if callable(factory) else None,'has_metric_generation',lambda:False)()
   # A scoped request may use the exact registered name on a cold instance.
   # Never replace an active declaration, use ranking or infer scope from an ID.
   if not active and hasattr(service,'resolve_default_metric'):
    candidates=service.resolve_default_metric(method,goal)
    name=candidates[0].get('name') if candidates else None
    tag=extract_metric_facets({'NAME_CHN':name},{})['scope_tag']
    if scoped_default(active,len(candidates)==1,name==goal,tag==SCOPE_TAGS.get(business_scope)):
     defaults=candidates
  if defaults:
   if goal in LOAD_TERMS:
    out['semantic_family']='regional_operating_load'
    out['analysis_constraints'].append('发受有功口径须原名披露，不能未经依据等同全社会终端用电负荷或行业负荷')
   chosen=defaults[0]
   from .unit_conventions import resolve_metric_unit, unit_convention_note
   unit_info = resolve_metric_unit(metric_id=chosen['metric_id'], name=chosen.get('name', goal))
   metric_row={'MEAS_ID':str(chosen['metric_id']),'NAME_CHN':chosen.get('name',goal),'unit':unit_info['unit'],'unit_basis':unit_info['basis'],'unit_convention':unit_convention_note(unit_info)}
   # Preserve a source declaration. Never invent its registered table from the route.
   if preloaded_metrics:
    declared=next((row for row in preloaded_metrics['rows'] if row['MEAS_ID']==metric_row['MEAS_ID']),None)
    if declared:
     u2=resolve_metric_unit(declared,metric_id=declared.get('MEAS_ID'),name=declared.get('NAME_CHN'))
     metric_row={**declared,'unit':u2['unit'],'unit_basis':u2['basis'],'unit_convention':unit_convention_note(u2)}
   out['metric_read_from']='metric_defaults'
   out['metric_defaults_version']=service.metric_defaults_version
   out['metric_default']=dict(chosen)
   out['metric_default_candidates']=[dict(candidate) for candidate in defaults]
   out['metric_candidates']=[metric_row]
   out['metric']=metric_row
   return out
 definitions=preloaded_metrics if preloaded_metrics is not None else bus.search_directory('metrics',query='发受' if goal in LOAD_TERMS else goal,table=table,limit=200);rows=definitions['rows'];out['metric_read_from']=definitions.get('read_from','source')
 if definitions.get('next_page') or definitions.get('incomplete'):
  out['state']='metric_catalog_incomplete';out['missing_inputs'].append('complete_scoped_metric_definitions');return out
 # Even if a fixture/cache returns extra rows, unrelated object definitions cannot win.
 from .measurements import metric_match_basis
 codes=definitions.get('codes') or []
 def applicable(index,row):
  raw=codes[index] if index<len(codes) else {}
  return metric_match_basis(method,raw.get('TABLE_NAME_ENG') or row.get('TABLE_NAME_ENG'),
                            str(raw.get('OBJ_ID') or row.get('OBJ_ID') or '')) in ('table_exact','object_type_match')
 rows=[row for i,row in enumerate(rows) if applicable(i,row)]
 if goal in LOAD_TERMS:
  selected_scope=business_scope
  out['semantic_family']='regional_operating_load';names=LOAD_NAMES.get(selected_scope,set().union(*LOAD_NAMES.values()))
  out['selected_scope']='全口径' if selected_scope=='全口径优先' else selected_scope
  if business_scope=='全口径优先':
   out['scope_selection']={'policy':'prefer_declared_full_scope','fallback':'requires_explicit_scope_selection',
                           'basis':'same_object_table_metric_directory; not numeric coverage or terminal consumption equivalence'}
  matches=[r for r in rows if r.get('NAME_CHN') in names]
  out['analysis_constraints'].append('发受有功口径须原名披露，不能未经依据等同全社会终端用电负荷或行业负荷')
  if not business_scope:out['missing_inputs'].append('business_scope');out['state']='needs_business_scope'
 else:
  names=ALIASES.get(goal,{goal});matches=[r for r in rows if r.get('MEAS_ID')==goal or r.get('NAME_CHN') in names]
  if not matches and not goal.isdigit():matches=[r for r in rows if goal in r.get('NAME_CHN','')]
 if business_scope in ('并网口径','直调口径','全社会口径','全口径优先'):
  from .data_atlas import extract_metric_facets, SCOPE_TAGS
  matches=[m for m in matches if extract_metric_facets(m,{})['scope_tag']==SCOPE_TAGS[business_scope]]
 out['metric_candidates']=matches
 if len(matches)!=1:
  if out['state']!='needs_business_scope':out['state']='needs_metric_disambiguation' if matches else 'metric_definition_unresolved'
  out['missing_inputs'].append('unique_applicable_metric');return out
 from .unit_conventions import resolve_metric_unit, unit_convention_note
 u_match = resolve_metric_unit(matches[0], metric_id=matches[0].get('MEAS_ID'), name=matches[0].get('NAME_CHN'))
 out['metric']={**matches[0], 'unit': u_match['unit'], 'unit_basis': u_match['basis'], 'unit_convention': unit_convention_note(u_match)}
 return out


def _object_page(bus, domain, table, name, page, size):
 # Always check uniqueness against page one, even when paging a different choice.
 def read(index):
  return bus.query_model_records(domain,table,['ID','NAME'],filters={'NAME':name},page_size=size,page_index=index)
 first=read(1)
 if first['reported_count']<=size:return first
 if page==1:return {**first,'choice_slice':True}
 if (page-1)*size>=first['reported_count']:
  return {**first,'rows':[],'codes':[],'choice_slice':True}
 current=read(page)
 if current['reported_count']!=first['reported_count']:
  from .source import BridgeError
  raise BridgeError('source_catalog_count_changed')
 return {**current,'choice_slice':True}


def resolve_business_query(bus,business_goal,object_type='电网',object_name=None,start_time=None,end_time=None,business_scope=None,sample_minutes=1,preloaded_model=None,preferred_data_source_id=None,strict_scope=False,component_cache=None,choice_page=1,choice_page_size=8):
 """Resolve from local evidence and expose ambiguous choices explicitly."""
 from .data_atlas import resolve_object_locally, search_atlas_metrics, composite_kind, component_catalog
 embedded=_validate_goal(business_goal,object_type,object_name,business_scope,start_time,end_time,
                         sample_minutes,choice_page,choice_page_size)
 business_goal=business_goal.strip()
 catalog_factory=getattr(bus,'directory_catalog',None)
 catalog=catalog_factory() if callable(catalog_factory) else None
 choices=[]
 if catalog is not None and object_name and object_type in OBJECTS and preloaded_model is None:
  local=resolve_object_locally(catalog,OBJECTS[object_type][1],object_name)
  candidates=local.get('candidates',[])

  if candidates:
   preloaded_model={'rows':[r.get('attributes',r) for r in candidates],'codes':[r.get('source_codes',{'ID':r.get('ID')}) for r in candidates],
                    'reported_count':len(candidates),'next_page':None,'read_from':'local_index'}
 if preloaded_model is None and object_name and hasattr(bus,'query_model_records'):
  domain,table,_=OBJECTS[object_type]
  preloaded_model=_object_page(bus,domain,table,object_name,choice_page,choice_page_size)
 method=OBJECTS[object_type][2]
 service_factory=getattr(bus,'measurements',None)
 service=service_factory() if callable(service_factory) else None
 atlas=getattr(service,'binding_atlas',None)
 object_id=None
 if preloaded_model and preloaded_model.get('reported_count')==1 and len(preloaded_model.get('rows',[]))==1:
  object_id=(preloaded_model.get('codes') or [{}])[0].get('ID') or preloaded_model['rows'][0].get('ID')
 # Match only explicit grid aliases. Keep the original goal for reporting and choices.
 lookup=business_goal
 if object_type=='电网':
  if embedded:
   business_scope=embedded
   strict_scope=True
   lookup={'全社会负荷':'负荷','全社会口径负荷':'负荷','全口径负荷':'负荷',
           '全口径光伏':'全口径光伏有功功率','全口径风电':'全口径风电有功功率',
           '直调口径负荷':'负荷'}.get(business_goal,business_goal)
 if object_type=='电网' and business_scope in (None,'含低压分布式口径'):
  lookup=GRID_METRIC_ALIASES.get(business_goal,business_goal)
 if object_type=='电网' and strict_scope:
  lookup={
   ('调度口径','风电'):'调度口径风电有功功率',
   ('调度口径','风电有功功率'):'调度口径风电有功功率',
   ('含低压分布式口径','光伏'):'含低压分布式口径光伏有功功率',
   ('含低压分布式口径','光伏发电电力'):'含低压分布式口径光伏有功功率',
   ('含低压分布式口径','发受电有功功率'):'含低压分布式口径发受电有功功率',
  }.get((business_scope,business_goal),lookup)
 records,origin,complete=None,'local_atlas',True
 if catalog is not None and composite_kind(lookup):
  if component_cache is None:component_cache={}
  table=OBJECTS[object_type][1]
  if table not in component_cache:
   component_cache[table]=component_catalog(catalog,table)
  records,origin,complete=component_cache[table]
 matches=search_atlas_metrics(catalog,lookup,records=records,method=method,business_scope=business_scope,object_id=object_id,binding_atlas=atlas,limit=None) if catalog is not None else []
 composite=next((m.get('composite_query') for m in matches if m.get('composite_query')),None)
 definitions={'rows':matches,'codes':[{'OBJ_ID':m.get('object_code')} for m in matches], 'incomplete':not complete,'read_from':origin} if matches or origin=='source' else None
 out=_resolve_business_query(bus,lookup,object_type,object_name,start_time,end_time,business_scope,sample_minutes,preloaded_model,definitions)
 if lookup!=business_goal:
  out['business_goal']=business_goal
  out['normalized_goal']=lookup
 if business_scope in ('直调口径','并网口径','全社会口径') or (business_scope=='全口径优先' and lookup not in LOAD_TERMS):
  strict_scope=True
 if len(out.get('object_candidates', []))>1 or (preloaded_model or {}).get('choice_slice'):
  choices.append({'kind':'object_identity','source_total':(preloaded_model or {}).get('reported_count'),'candidates':out['object_candidates'],'ranking_basis':'user_confirmation_recommended','recommended_option_id':None,'user_confirmation_recommended':True})
 if not matches and len(out.get('metric_candidates',[]))>1:
  choices.append({'kind':'metric_scope','business_goal':business_goal,'candidates':out['metric_candidates'],
                  'ranking_basis':'user_confirmation_recommended','recommended_option_id':None,'user_confirmation_recommended':True})
 if matches and business_goal not in WEATHER:
  out['atlas_metric_candidates']=matches
  # Binding history can rank candidates but cannot distinguish homonymous metrics.
  top_name=matches[0].get('NAME_CHN')
  homonyms={m.get('MEAS_ID') for m in matches if m.get('NAME_CHN')==top_name}
  decisive=len(matches)==1 or (len(homonyms)==1 and matches[0]['score']>matches[1]['score'])
  if not business_goal.isdigit() and not (strict_scope and business_scope) and business_goal not in GRID_METRIC_ALIASES and business_goal not in LOAD_TERMS and not composite and not out.get('metric') and decisive and matches[0]['score']>0 and matches[0].get('MEAS_ID') and out.get('object') and start_time and end_time:
   out['metric']=matches[0]
   out['missing_inputs']=[x for x in out['missing_inputs'] if x!='unique_applicable_metric']
 check_scope(out,business_scope,strict_scope)
 if matches and business_goal not in WEATHER:
  if out.get('metric') and all(m['MEAS_ID']!=out['metric']['MEAS_ID'] for m in matches):
   matches=[out['metric'],*matches]
  if len(matches)>1:
   selected=out.get('metric',{}).get('MEAS_ID') if not composite else None
   choices.append({'kind':'metric_scope','business_goal':business_goal,'candidates':matches,
                   'ranking_basis':'explicit_preference' if selected and business_scope else 'semantic_facets' if selected else 'user_confirmation_recommended',
                   'recommended_option_id':selected,'user_confirmation_recommended':not selected})
  if composite:
   out['state']='needs_component_selection'
   out.pop('metric',None)
   out['next_actions']=[]
   out['composite_guidance']={'components':matches[0]['suggested_components'],'tool':'analyze_national_measurement_series','constraint':'选择并核实各分项的对象、指标、来源与口径后再对齐'}
   if 'component_metrics' not in out['missing_inputs']:out['missing_inputs'].append('component_metrics')
 if out.get('metric'):
  from .measurements import METHOD_OBJECT_CODE
  out['metric_owner']={'object_type':object_type,'object_code':METHOD_OBJECT_CODE[method],
                       'measurement_method':method,'object_table':OBJECTS[object_type][1],
                       'metric_id':out['metric']['MEAS_ID'],'window_verified':False}
 if out.get('object') and out.get('metric'):
  _issue_measurement(out,choices,atlas,getattr(bus,'fingerprint',None),method,preferred_data_source_id,
                     start_time,end_time,sample_minutes)
 if choices:
  out['choice_points']=choices
  page_choices(out,atlas,getattr(bus,'fingerprint',None),method,choice_page,choice_page_size)
 return out


def _issue_measurement(row, choices, atlas, fingerprint, method, preferred, start, end, sample):
    """The only transition that can issue a measurement action, after final selection."""
    oid, mid = row['object']['id'], str(row['metric']['MEAS_ID'])
    point = (atlas.build_data_source_choice_point(fingerprint, method, oid, mid, preferred)
             if atlas is not None else {})
    candidates = point.get('candidates', [])
    if 'verification_max_age_seconds' in point:
        row['binding_evidence'] = dict(max_age_seconds=point['verification_max_age_seconds'],
            recheck_required_count=point['recheck_required_count'],
            catalog_changed_count=point.get('catalog_changed_count', 0),
            eligible_count=len(candidates), requested_window_verified=False)
    recommended = source_choice(point, preferred)
    needs_choice = bool(candidates or preferred or point.get('recommended_option_id')) and not recommended
    if len(candidates) > 1 or needs_choice:
        if needs_choice:
            point = dict(point, kind='data_source', candidates=candidates, recommended_option_id=None,
                         ranking_basis='user_confirmation_recommended', user_confirmation_recommended=True)
        choices.append(point)
    complete = bool(start and end and not row['missing_inputs'])
    step = metric_step(complete, needs_choice, recommended is not None)
    if step == 'blocked':
        return
    row['state'] = step
    args = dict(method=method, object_ids=[oid], metric_id=mid, start_time=start, end_time=end,
                sample_minutes=sample)
    if step == 'needs_data_source_selection':
        row['missing_inputs'].append('data_source_id')
    elif step == 'ready_for_measurement_prepare':
        row['data_source_origin'] = 'verified_atlas_history'
        row['source_recommendation'] = dict(data_source_id=recommended, basis=point.get('ranking_basis'),
                                            requested_window_coverage_verified=False)
        args.update(data_source_id=recommended, wait_seconds=15, inline_limit=20)
        row['next_actions'] = [action('prepare_national_measurement_query', args,
                '使用本地已验证数据源查询原始窗口', ['observed_numeric_records'])]
    elif step == 'ready_for_binding_lookup':
        row['next_actions'] = [action('discover_national_measurements', dict(args, lookup_source=True),
                '核实准确对象/指标的数据源绑定。多个源分别列出，不能混算', ['data_source_binding'])]


def resolve_business_queries(bus,business_goals,object_type='电网',object_name=None,start_time=None,end_time=None,business_scope=None,sample_minutes=1,preferred_data_source_id=None,business_scopes=None,choice_page=1,choice_page_size=8):
 if not isinstance(business_goals,list) or not 1<=len(business_goals)<=6 or any(not isinstance(g,str) or not g.strip() or len(g)>128 for g in business_goals):
  raise ValueError('Select 1–6 nonempty bounded business goals')
 if business_scopes is not None and (not isinstance(business_scopes,list) or business_scope is not None
                                     or len(business_scopes)!=len(business_goals)):
  raise ValueError('Provide one business_scopes entry per business goal without business_scope')
 scopes=business_scopes if business_scopes is not None else [business_scope]*len(business_goals)
 for goal,scope in zip(business_goals,scopes,strict=True):
  _validate_goal(goal,object_type,object_name,scope,start_time,end_time,sample_minutes,choice_page,choice_page_size)
 domain,table,_=OBJECTS[object_type]
 preloaded_model=None
 if object_name:
  from .data_atlas import resolve_object_locally
  factory=getattr(bus,'directory_catalog',None)
  local=resolve_object_locally(factory(), table, object_name)['candidates'] if callable(factory) else []
  if local:
   preloaded_model={'rows':[r['attributes'] for r in local],'codes':[r['source_codes'] for r in local],
                    'reported_count':len(local),'next_page':None,'read_from':'local_index'}
  else:
   preloaded_model=_object_page(bus,domain,table,object_name,choice_page,choice_page_size)
 component_cache={}
 resolutions=[];grouped_meas={};other_actions=[];missing=[];states={}
 resolved_by_key={}
 for goal,scope in zip(business_goals,scopes,strict=True):
  key=(goal.strip(),scope)
  if key in resolved_by_key:
   resolutions.append(deepcopy(resolved_by_key[key]))
   continue
  resolved=resolve_business_query(
   bus,goal,object_type=object_type,object_name=object_name,
   start_time=start_time,end_time=end_time,business_scope=scope,
   sample_minutes=sample_minutes,preloaded_model=preloaded_model,preferred_data_source_id=preferred_data_source_id,strict_scope=business_scopes is not None,component_cache=component_cache,choice_page=choice_page,choice_page_size=choice_page_size,
  )
  resolved_by_key[key]=resolved
  resolutions.append(resolved)
  states[resolved['business_goal']]=resolved['state']
  for m in resolved.get('missing_inputs',[]):
   if m not in missing:missing.append(m)
  for act in resolved.get('next_actions',[]):
   if act.get('tool')=='discover_national_measurements':
    args=act['arguments']
    gkey=(args['method'],tuple(args['object_ids']),args.get('start_time'),args.get('end_time'),args.get('sample_minutes',1))
    grouped_meas.setdefault(gkey,[]).append(args['metric_id'])
   elif act not in other_actions:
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
 prepared=sum(1 for r in resolutions if r['state'] in ('ready_for_measurement_prepare','ready_for_records_prepare'))
 ready_count=sum(1 for r in resolutions if r['state']=='ready_for_binding_lookup')
 return {
  'resolutions':resolutions,
  'choice_points':[point for resolution in resolutions for point in resolution.get('choice_points',[])],
  'next_actions':next_actions,
  'missing_inputs':missing,
  'states':states,
  'summary':{'total':len(resolutions),'ready_for_binding_lookup':ready_count,'unresolved':len(resolutions)-ready_count-prepared,**({'ready_for_prepare':prepared} if prepared else {})},
 }


def page_choices(resolution, atlas, fingerprint, method, page, size):
    """Rank over the full candidate set. Pagination must not change any decision."""
    start = (page - 1) * size
    object_id = resolution.get('object', {}).get('id')
    fields = {'object_identity': 'ID', 'metric_scope': 'MEAS_ID', 'data_source': 'data_source_id'}
    for point in resolution.get('choice_points', []):
        kind = point['kind']
        field = fields[kind]
        candidates = point['candidates']
        total = point.get('source_total') or len(candidates)
        sliced = total > len(candidates)
        history = {}
        if kind != 'data_source' and hasattr(atlas, 'candidate_history'):
            history = atlas.candidate_history(fingerprint, method, kind,
                                              [str(c.get(field)) for c in candidates], object_id)
        if kind != 'data_source':
            for candidate in candidates:
                option = str(candidate.get(field))
                candidate['history'] = history.get(option, dict(usage_count=0, last_verified_at=None,
                                                              last_point_count=None, status='unobserved'))
            if kind == 'metric_scope' and point.get('recommended_option_id'):
                selected = str(point['recommended_option_id'])
                if resolution.get('metric_default'):
                    point['ranking_basis'] = 'explicit_preference'
                elif (point['ranking_basis'] == 'semantic_facets' and selected in history
                      and len(candidates) > 1 and candidates[0].get('MEAS_ID') == selected
                      and candidates[0].get('verified_binding_count')
                      and not candidates[1].get('verified_binding_count')
                      and candidates[0].get('semantic_score', 0) <= candidates[1].get('semantic_score', 0)
                      and resolution.get('business_goal') not in (selected, candidates[0].get('NAME_CHN'))):
                    point['ranking_basis'] = 'historical_habit'
            point['history_scope'] = ('object_metric' if kind == 'metric_scope' and object_id
                                      else 'method_across_objects' if kind == 'metric_scope'
                                      else 'object_across_metrics')
            # A suggestion cannot resolve identity, scope, homonyms or component selection.
            if not point.get('recommended_option_id') and history and kind == 'object_identity' and not sliced:
                ranked = sorted(history.items(), key=lambda p: p[1]['usage_count'], reverse=True)
                if (ranked[0][1]['status'] == 'verified_non_empty'
                        and (len(ranked) == 1 or ranked[0][1]['usage_count'] > ranked[1][1]['usage_count'])):
                    point.update(recommended_option_id=ranked[0][0], ranking_basis='historical_habit',
                                 user_confirmation_recommended=True)
        point.update(total_candidates=total, choice_page=page, choice_page_size=size,
                     next_choice_page=page + 1 if start + size < total else None,
                     requested_window_verified=False)
        point['candidates'] = candidates if sliced else candidates[start:start + size]
        for key in ('object_candidates', 'metric_candidates', 'atlas_metric_candidates'):
            if resolution.get(key) is candidates:
                resolution[key] = point['candidates']
    # Some exact-name subsets also appear alongside the full ranked metric list.
    for key in ('object_candidates', 'metric_candidates', 'atlas_metric_candidates'):
        if len(resolution.get(key, [])) > size:
            resolution[key] = resolution[key][start:start + size]


def resolve_object_group(bus, goal, object_type, names, plant_name, **options):
    """Resolve one metric on a bounded set, retaining independent object evidence."""
    from .history_records import original_rows
    from .measurements import METHOD_OBJECT_CODE

    if not isinstance(goal, str) or not goal.strip() or len(goal) > 128 or goal.strip() in WEATHER:
        raise ValueError('A single measurement goal is required for an object group')
    if object_type not in OBJECTS or (names is None) == (plant_name is None):
        raise ValueError('Select object_names or plant_name for one supported object type')
    _, table, method = OBJECTS[object_type]
    scope = dict(object_type=object_type, business_goal=goal, requested_window_verified=False)
    def stop(reason, message, **details):
        return dict(object_group=dict(scope, state=reason, **details), next_actions=[],
                    gaps=[dict(reason=reason, message=message)])
    start_time, end_time = options.get('start_time'), options.get('end_time')
    if (start_time is None) != (end_time is None):
        return stop('incomplete_group_window',
                    '请根据原指令和当前业务日期核对起止时刻，同时提供带时区的 start_time 和 end_time。未执行取数。',
                    requested_window=dict(start_time=start_time, end_time=end_time),
                    missing_inputs=['start_time' if start_time is None else 'end_time'])
    _validate_goal(goal, object_type, None, options.get('business_scope'), start_time, end_time,
                   options.get('sample_minutes', 1), options.get('choice_page', 1),
                   options.get('choice_page_size', 8))
    if getattr(bus.directory_catalog(), 'has_object_directory', True) is False:
        return stop('offline_object_directory_unavailable', '离线快照无对象名录，无法核实对象集合。')
    if plant_name is not None:
        if object_type != '发电机' or not isinstance(plant_name,str) or not 1 <= len(plant_name.strip()) <= 128:
            raise ValueError('plant_name requires generator objects and one exact plant name')
        import re
        requested_plant = plant_name
        plant_name = re.sub(r'(电厂|电站)(左岸|右岸)$', r'\2\1', plant_name.strip())
        scope['requested_plant'] = requested_plant
        plants = bus.query_model_records('container','SG_CON_PLANT_B',['ID','NAME'],
                                         filters={'NAME':plant_name},page_size=2,access_mode='source')
        parents = list(original_rows(plants))
        if (plants['reported_count'] != 1 or len(parents) != 1 or plants.get('next_page')
                or parents[0]['NAME'] != plant_name):
            candidates = []
            if plant_name.endswith(('电厂','电站')) and not any(k in plant_name for k in ('左岸','右岸')):
                from .data_atlas import resolve_object_locally
                catalog = bus.directory_catalog()
                if hasattr(catalog, 'db'):
                    for bank in ('左岸','右岸'):
                        alias = plant_name[:-2] + bank + plant_name[-2:]
                        hits = resolve_object_locally(catalog, 'SG_CON_PLANT_B', alias)['candidates']
                        if hits:
                            candidates.append(alias)
            return stop('plant_identity_unconfirmed','核对原指令左右岸限定，按候选全名传 plant_name，勿将厂名当机组名。',
                        plant_candidates=candidates)
        pid = parents[0]['ID']
        if not isinstance(pid,str) or not pid.isdigit() or not pid.startswith('0111'):
            return stop('plant_identity_unconfirmed','电厂原码与对象类型不符。')
        units = bus.query_model_records('generation',table,['ID','NAME','ST_ID'],
                                        filters={'ST_ID':pid},page_size=100,access_mode='source')
        members=list(original_rows(units))
        if (not members or units.get('next_page') or len(members)!=units['reported_count']
                or len({r['ID'] for r in members})!=len(members)
                or any(r['ST_ID']!=pid or not isinstance(r['ID'],str) or not r['ID'].isdigit()
                       or not r['ID'].startswith('1101') or not r.get('NAME') for r in members)):
            return stop('generator_membership_unconfirmed','机组清单为空、不完整、重复或厂站关联不符，不按部分清单查询。',
                        reported_count=units['reported_count'])
        members.sort(key=lambda r:r['ID'])
        scope.update(plant_id=pid,plant_name=plant_name,relationship='SG_DEV_GENERATOR_B.ST_ID',
                     membership='model_only_not_operating_status',total_members=len(members))
        models=[(r['NAME'],dict(rows=[r],codes=[{}],reported_count=1,next_page=None,read_from='source')) for r in members]
    else:
        if (not isinstance(names,list) or not 1<=len(names)<=10 or
                any(not isinstance(n,str) or not n.strip() or len(n)>128 for n in names)
                or len(set(n.strip() for n in names))!=len(names)):
            raise ValueError('Select 1–10 distinct nonempty object names')
        models=[(n.strip(),None) for n in names]
        scope.update(total_members=len(models))
    # Use a single full model read for membership, never mix pages from different generations.
    cache={}
    resolutions=[]
    actions={}
    choices=[]
    seen=set()
    for name,model in models:
        row=resolve_business_query(bus,goal,object_type,object_name=name,preloaded_model=model,
                                   component_cache=cache,**options)
        oid=row.get('object',{}).get('id')
        if oid:
            if not oid.isdigit() or not oid.startswith(METHOD_OBJECT_CODE[method]) or oid in seen:
                return stop('group_identity_conflict','对象原码重复或类型不符，请核对名称。')
            seen.add(oid)
        item={k:row[k] for k in ('object','state','missing_inputs','source_recommendation','metric_owner') if k in row}
        item['requested_name']=name
        resolutions.append(item)
        for point in row.get('choice_points',[]):
            choices.append(dict(point, requested_name=name, member_id=oid))
        for action_row in row['next_actions']:
            args=action_row['arguments']
            key=(action_row['tool'],args['method'],args['metric_id'],args.get('data_source_id'))
            actions.setdefault(key,[]).append(action_row)
    ready=[]
    # Do not submit a subset when some members require a different interpretation.
    metrics={r.get('metric_owner',{}).get('metric_id') for r in resolutions}
    if len(seen)==len(models) and len(metrics)==1 and None not in metrics and all(not r['missing_inputs'] for r in resolutions):
        for group in actions.values():
            for i in range(0,len(group),10):
                batch=group[i:i+10]
                args=dict(batch[0]['arguments'],object_ids=[a['arguments']['object_ids'][0] for a in batch])
                ready.append(dict(batch[0],arguments=args))
    scope.update(members=resolutions,state='actions_ready' if ready else 'needs_confirmation',
                 constraint='按成员逐项核实数值覆盖，不能将部分成员或首小时有键当作全组全窗有数。')
    summary = dict(total_members=len(models), resolved_members=len(seen),
                   members=[dict(id=r['object']['id'], name=r['object']['name'])
                            for r in resolutions if r.get('object')],
                   action_batches=len(ready), requested_window_verified=False,
                   instruction='成员数只看 total_members。choice_points 仅列需选择的成员，不能用于计数。按 provenance.next_actions 执行后逐台核实，未取数不能报告曲线。')
    result=dict(group_summary=summary,object_group=scope,choice_points=choices,next_actions=ready)
    if not ready:
        result['gaps']=[dict(reason='object_group_unresolved',message='逐项核实对象、统一指标口径、来源和原始窗口。')]
    return result


def topology_overview(bus, page=1, size=8):
    """Plan bounded source groups, keeping model counts distinct from flow limits."""
    plans = [
        ('SG_CON_CONNECTIONLINE_B', ['PG1', 'PG2', 'CONNECTIONLINE_TYPE'],
         '按网对和类型统计联络记录。核实两端省网、投退时间与LINE_NUM，不能当作交流回路。'),
        ('SG_CON_HVDCSYS_B', ['SEND_PG', 'RECEIVE_PG', 'VOLTAGE_TYPE', 'OPERATE_STATE'],
         '按送受电网、电压和状态统计直流系统。另核CAPACITY单位和有效期，额定容量不等于运行限额。'),
        ('SG_CON_SECTION_B', ['GRID_ID', 'SECTION_TYPE', 'RUNNING_STATE'],
         '按所属电网、类型和状态统计断面。GRID_ID不能当成送受两端，PG_ID已作废。'),
    ]
    actions, gaps = [], []
    if getattr(bus.directory_catalog(), 'has_object_directory', True) is False:
        return dict(next_actions=[], gaps=[dict(reason='offline_topology_unavailable',
                    message='离线目录不含模型记录，无法核实省间拓扑或运行限额。')])
    for table, columns, purpose in plans:
        fields = bus.search_directory('fields', table=table, limit=200)
        declared = {r['PROPERTY_NAME_ENG'] for r in fields['rows']}
        if not declared.issuperset(columns):
            gaps.append(dict(reason='topology_fields_unverified', message=purpose,
                             scope=dict(table=table, missing=sorted(set(columns)-declared))))
            continue
        args = dict(table=table, columns=columns, group_by=columns,
                    aggregates=[dict(column='*', function='count', alias='ROW_COUNT')],
                    page_size=200, max_source_calls=8, wait_seconds=15, inline_limit=200)
        actions.append(action('prepare_national_query', args, purpose, ['model_groups'], table))
    actions.append(action('search_national_directory', dict(kind='metrics', object_code='0401',
                          query='限额', limit=100), '区分断面正反向、日前及中长期限额，另核来源和时间窗。',
                          ['limit_definitions'], 'section_limits'))
    from .topology import local_topology
    summary = local_topology(bus.directory_catalog())
    if summary:
        groups = summary.pop('groups')
        offset = (page-1)*size
        summary.update(total_groups=len(groups), groups=groups[offset:offset+size],
                       choice_page=page, choice_page_size=size,
                       next_choice_page=page+1 if offset+size<len(groups) else None)
    return dict(next_actions=actions, gaps=gaps, topology=dict(province_summary=summary,
        scope='全国模型候选，未筛定国网经营区、省间归属或在运时点，不能直接报总数。',
        section_members='SG_CON_SECTION_R_CONSTITUTE.ID关联断面，按OBJ_TYPE和DEV_ID核实成员，保留SYMBOL和RATIO。',
        ac_endpoints='SG_DEV_ACLINE_B按START_ST_ID和END_ST_ID分别回查厂站所属省网，按ID去重后分VOLTAGE_TYPE统计。',
        coverage_verified=False))
