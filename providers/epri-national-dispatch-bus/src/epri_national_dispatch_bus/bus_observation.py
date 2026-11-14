"""Bounded bus-call metadata, never request bodies, SQL text or business values."""
from copy import deepcopy
from datetime import datetime,timezone
import json
import re
from uuid import uuid4

DETAIL_LIMIT=10
IDENT=re.compile(r'[A-Z][A-Z0-9_]{0,127}\Z')

def stamp():return datetime.now(timezone.utc).isoformat()

def begin(request,timeout,trace):
 params=request.get('params') or {};service=request.get('service','');method=request.get('method','')
 table=params.get('tablenameeng') or params.get('tableName')
 if not isinstance(table,str) or not IDENT.fullmatch(table):table=None
 projection=params.get('propertyList')
 if projection is None:
  m=re.match(r'\s*SELECT\s+(.*?)\s+FROM\s',params.get('sql',''),re.I|re.S);projection=m[1] if m else ''
 fields=[]
 for item in str(projection or '').split(',')[:128]:
  name=item.strip()
  if IDENT.fullmatch(name):fields.append(name)
  elif ' AS ' in name and IDENT.fullmatch(name.rsplit(' AS ',1)[1]):fields.append(name.rsplit(' AS ',1)[1])
 info={'call_id':uuid4().hex,'request_id':trace.get('request_id'),'span_id':trace.get('span_id') if trace.get('stage')=='source.read' else None,
       'service':service,'method':method,'table':table,'query_class':request.get('query_class') or ('raw_measurement' if service.startswith('dcloud.bigdata.measure.') else 'unknown'),
       'started_at':stamp(),'finished_at':None,'timeout_seconds':round(float(timeout),3),'elapsed_ms':None,
       'status':'running','bridge_response_received':False,'bus_response_code':None,'bus_result':'unknown','remote_execution':'unknown',
       'page_index':params.get('pageIndex'),'page_size':params.get('pageSize'),'columns':fields,
       'returned_records':None,'reported_output_rows':None,'response_body_bytes':None}
 purposes={'metadata':'目录/定义核对','model_detail':'模型定位或静态名录同步','raw_measurement':'原始量测取数','history_detail':'业务记录分页','aggregate':'源端聚合','historical_aggregate':'历史源端聚合'}
 info['purpose']=purposes.get(info['query_class'],'用途未分类')
 if trace.get('tool')=='discover_national_measurements' and info['query_class']=='history_detail':info['purpose']='量测来源键发现'
 if service.startswith('dcloud.bigdata.measure.'):
  info.update(object_count=len(params.get('ids') or []),metric_id=params.get('measType'),data_source_id=params.get('dataSourceId'),
              source_start_time_ms=params.get('startTime'),source_end_time_ms=params.get('endTime'),sample_minutes=params.get('timeSpace'),
              returned_record_scope='source packet before half-open endpoint filtering and quality normalization')
 else:info['returned_record_scope']='returned page rows; reported_output_rows is not source scan count or minute-point count'
 return info

def finish(info,elapsed,response=None,error=None):
 info.update(finished_at=stamp(),elapsed_ms=round(max(0,elapsed)*1000,3))
 if error is not None:
  info.update(status='transport_error',error_reason=getattr(error,'reason',type(error).__name__))
  return
 info.update(status='response_received',bridge_response_received=True)
 if not isinstance(response,dict):return
 if response.get('success') is not True:
  info['bus_result']='proxy_reported_error';return
 try:
  packet=response.get('body')
  if isinstance(packet,str):info['response_body_bytes']=len(packet.encode());packet=json.loads(packet)
  if not isinstance(packet,dict):return
  code=packet.get('code');code=str(code) if isinstance(code,(str,int)) and re.fullmatch(r'[0-9]{1,8}',str(code)) else None
  info['bus_response_code']=code
  info['bus_result']='declared_success' if code in {'200','302'} else 'declared_error' if code is not None else 'unknown'
  info['remote_execution']='response_observed' if code is not None else 'unknown'
  data=packet.get('data');data=json.loads(data) if isinstance(data,str) else data
  if isinstance(data,dict):
   values=data.get('values');count=data.get('count')
   info['returned_records']=len(values) if isinstance(values,list) else None
   info['reported_output_rows']=count if type(count)is int and count>=0 else None
  result=packet.get('result')
  if isinstance(result,dict) and all(isinstance(v,list) for v in result.values()):info['returned_records']=sum(len(v) for v in result.values())
 except (ValueError,TypeError):pass # Observability must not replace the actual response parser.

def empty():
 return {'attempt_count':0,'finished_count':0,'response_count':0,'transport_error_count':0,'bus_declared_error_count':0,
         'bus_declared_success_count':0,'unknown_result_count':0,'observed_elapsed_ms':0.0,'first_started_at':None,'last_finished_at':None,'details':[]}

def add_start(summary,info):
 summary['attempt_count']+=1
 summary['first_started_at']=summary['first_started_at'] or info['started_at']
 summary['details']=(summary['details']+[deepcopy(info)])[-DETAIL_LIMIT:]

def add_finish(summary,info):
 old=next((x for x in summary['details'] if x['call_id']==info['call_id']),None)
 if old and old['status']!='running':return
 if old is None:add_start(summary,info)
 summary['details']=[deepcopy(info) if x['call_id']==info['call_id'] else x for x in summary['details']]
 summary['finished_count']+=1;summary['observed_elapsed_ms']+=info['elapsed_ms'];summary['last_finished_at']=info['finished_at']
 if info['bridge_response_received']:summary['response_count']+=1
 if info['status']=='transport_error':summary['transport_error_count']+=1
 elif info['bus_result'] in {'declared_error','proxy_reported_error'}:summary['bus_declared_error_count']+=1
 elif info['bus_result']=='declared_success':summary['bus_declared_success_count']+=1
 else:summary['unknown_result_count']+=1

def present(summary,total,scope):
 out=deepcopy(summary);captured=out['attempt_count'];out['observed_attempt_count']=captured;out['attempt_count']=total
 out.update(scope=scope,count_kind='SDK bridge invocation attempts; not proof of database execution',
            duration_basis='gateway-observed queue/bridge/network time; not database-only execution time',
            history_complete=captured==total,detail_limit=DETAIL_LIMIT,details_truncated=total>len(out['details']))
 out['completed_observed_elapsed_ms']=round(out['observed_elapsed_ms'],3)
 out['observed_elapsed_ms']=round(out['observed_elapsed_ms'],3) if captured==total and captured==out['finished_count'] else None
 out['inflight_or_unknown_count']=max(0,captured-out['finished_count'])
 if scope=='job_business_fetch':out['excludes_preparation_directory_reads']=True
 return out

def current_call(counter):
 summary=empty()
 for info in counter[1] if len(counter)>1 else []:
  add_start(summary,{**info,'status':'running'})
  if info['status']!='running':add_finish(summary,info)
 return present(summary,counter[0],'current_tool_call')

def update_job(bus,kind,job,info,finished=False):
 if not isinstance(job,str) or not re.fullmatch('[a-f0-9]{32}',job):return
 try:
  with bus.db() as db:
   db.execute('BEGIN IMMEDIATE')
   row=db.execute('SELECT payload FROM bus_call_jobs WHERE kind=? AND job=?',(kind,job)).fetchone();summary=json.loads(row[0]) if row else empty()
   (add_finish if finished else add_start)(summary,info)
   db.execute('INSERT OR REPLACE INTO bus_call_jobs VALUES(?,?,?)',(kind,job,json.dumps(summary,ensure_ascii=False)))
 except Exception as error:
  import logging
  logging.getLogger(__name__).warning('Bus-call metadata persistence failed: %s',type(error).__name__)

def job_summary(bus,kind,job,total):
 try:
  with bus.db() as db:row=db.execute('SELECT payload FROM bus_call_jobs WHERE kind=? AND job=?',(kind,job)).fetchone()
  return present(json.loads(row[0]) if row else empty(),total,'job_business_fetch')
 except Exception:
  out=present(empty(),total,'job_business_fetch');out.update(history_complete=False,history_error='call_history_unavailable',observed_elapsed_ms=None)
  return out
