"""Provider-local catalog acceleration. Missing, stale and negative hits recheck the bus."""
from contextlib import contextmanager
from datetime import datetime,timezone
import fcntl,hashlib,json,sqlite3,threading,time,uuid
from pathlib import Path
from data_gateway.contracts import result,gap
from .source import BridgeError

from . import section_atlas
BINDINGS={
 section_atlas.TABLE:('container','dcloud.model.common.ConModel','断面成员关系',section_atlas.COLUMNS),
 'SG_DEV_DCLINE_B':('transmission','dcloud.model.dev.TransmitDevModel','直流线路',['ID','NAME','DCSYSTEM_ID']),
 'SG_CON_ES_B':('container','dcloud.model.common.ConModel','储能',['ID','NAME','CONNECTIVE_PG_ID']),
 'SG_CON_DCPOLE_B':('container','dcloud.model.common.ConModel','直流极',['ID','NAME','ST_ID','SYS_ID']),
 'SG_CON_HVDCSYS_B':('container','dcloud.model.common.ConModel','直流系统',["ID","NAME","SEND_PG","RECEIVE_PG","VOLTAGE_TYPE","CAPACITY","OPERATE_STATE"]),
 'SG_CON_SECTION_B':('container','dcloud.model.common.ConModel','断面',["ID","NAME","GRID_ID","LIMITTABLE_ID","MEMBER_COUNT","RUNNING_STATE","SECTION_TYPE"]),
 'SG_CON_CONNECTIONLINE_B':('container','dcloud.model.common.ConModel','联络线',["ID","NAME","PG1","PG2","LINE_NUM","CONNECTIONLINE_TYPE"]),
 'SG_CON_CONVERTER_B':('container','dcloud.model.common.ConModel','换流器',["ID","NAME","ST_ID",'DCPOLE_ID']),
 'SG_CON_CONVERSUBSTATION_B':('container','dcloud.model.common.ConModel','换流站',["ID","NAME","HVDCSYS_ID","PG_ID"]),

 'SG_CON_PWRGRID_B':('container','dcloud.model.common.ConModel','电网',['ID','NAME','PARENT_ID','LEVEL','MANAGER']),
 'SG_CON_PLANT_B':('container','dcloud.model.common.ConModel','电厂',['ID','NAME','DCC_ID','CONNECTIVE_PG_ID']),
 'SG_CON_SUBSTATION_B':('container','dcloud.model.common.ConModel','变电站',['ID','NAME','DCC_ID','PG_ID']),
 'SG_DEV_GENERATOR_B':('generation','dcloud.model.dev.GenerateDevModel','发电机',['ID','NAME','ST_ID']),
 'SG_DEV_PWRTRANSFM_B':('transformation','dcloud.model.dev.TransformDevModel','变压器',['ID','NAME']),
 'SG_DEV_ACLINE_B':('transmission','dcloud.model.dev.TransmitDevModel','交流线路',['ID','NAME','START_ST_ID','END_ST_ID','VOLTAGE_TYPE','RUNNING_STATE'])}
ATLAS_TABLES={'dictionary:metrics':'atlas_metrics','dictionary:tables':'atlas_table_families'}
DICTIONARIES={'tables':'SG_META_TABLE','types':'SG_META_OBJECT','fields':'SG_META_PROPERTY','metrics':'SG_SYS_MEAS_B'}
def service_tables(service):
 tables=[t for t,b in BINDINGS.items() if b[1]==service]
 if service and not tables:raise ValueError('Service table-family mapping is not resolved')
 return tables
DEFAULT={'enabled':False,'dictionary_interval_seconds':86400,'model_interval_seconds':3600,'page_size':100,'max_pages_per_tick':2,'tick_seconds':30,'excluded_services':[],'model_sync_tables':['SG_CON_PWRGRID_B']}
BOUNDS={'dictionary_interval_seconds':(300,31536000),'model_interval_seconds':(300,31536000),'page_size':(1,1000),'max_pages_per_tick':(1,8),'tick_seconds':(10,3600)}
def iso(value):return datetime.fromtimestamp(value,timezone.utc).isoformat() if value else None

def normalized(kind,row,codes,table=None,code_only=()):
 from .directory_projection import MODEL_DOMAINS
 attrs=dict(row)
 if table:attrs['TABLE_NAME_ENG']=table
 key={'tables':'TABLE_NAME_ENG','types':'CODE','fields':'PROPERTY_NAME_ENG','metrics':'MEAS_ID','objects':'ID'}[kind]
 raw=codes.get(key) or attrs.get(key) or ''
 identity=str(raw)
 if kind in ('fields','metrics'):identity=json.dumps([attrs.get(k) for k in ('TABLE_NAME_ENG',key,'OBJ_ID','GEN_TYPE','OWNER')],ensure_ascii=False)
 label=attrs.get({'tables':'TABLE_NAME_CHN','types':'NAME_CHN','fields':'PROPERTY_NAME_CHN','metrics':'NAME_CHN','objects':'NAME'}[kind]) or str(raw)
 out={'object_id':identity,'name':label,'table':table or DICTIONARIES.get(kind),'attributes':attrs,'source_codes':codes,'missing_translation_fields':[k for k in code_only if codes.get(k)==row.get(k)]}
 if kind=='objects' and table==section_atlas.TABLE and 'N' in attrs:out['object_id']=section_atlas.identity(out)
 if kind=='objects' and table=='SG_DEV_GENERATOR_B' and codes.get('ST_ID'):out['relations']={'ST_ID':{'table':'SG_CON_PLANT_B','evidence':'declared generator station relation'}}
 if kind=='tables':out['access']={'query_configured':True,'model_binding_configured':attrs.get('TABLE_NAME_ENG') in MODEL_DOMAINS,'data_coverage_verified':False,'requires_prepare':True}
 return out

class DirectoryCatalog:
 def __init__(self,bus,clock=time.time):
  self.bus=bus;self.clock=clock;self.allow_empty_index=False;folder=bus.root/'directory-catalog';folder.mkdir(parents=True,exist_ok=True,mode=0o700)
  self.path=folder/(hashlib.sha256(bus.fingerprint.encode()).hexdigest()+'.sqlite3');self.runner=threading.Lock()
  with self.db() as db:
   db.executescript('CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);CREATE TABLE IF NOT EXISTS pages(key TEXT PRIMARY KEY,payload TEXT,at REAL);CREATE TABLE IF NOT EXISTS targets(key TEXT PRIMARY KEY,active TEXT,staging TEXT,page INTEGER,expected INTEGER,updated REAL,state TEXT,requested INTEGER,error TEXT);CREATE TABLE IF NOT EXISTS records(target TEXT,generation TEXT,identity TEXT,payload TEXT,PRIMARY KEY(target,generation,identity));')
   db.execute("CREATE INDEX IF NOT EXISTS catalog_field_lookup ON records(generation,json_extract(payload,'$.attributes.TABLE_NAME_ENG'),json_extract(payload,'$.attributes.PROPERTY_NAME_ENG')) WHERE target='dictionary:fields'")
   if 'page_size' not in {r[1] for r in db.execute('PRAGMA table_info(targets)')}:
    db.execute('ALTER TABLE targets ADD COLUMN page_size INTEGER')
    saved=db.execute("SELECT value FROM settings WHERE key='policy'").fetchone()
    legacy_size=(json.loads(saved[0]).get('page_size',100) if saved else 100)
    db.execute('UPDATE targets SET page_size=? WHERE page_size IS NULL',(min(legacy_size,200),))
   db.execute('CREATE TABLE IF NOT EXISTS atlas_metrics(generation TEXT, identity TEXT, payload TEXT, PRIMARY KEY(generation,identity))')
   db.execute('CREATE TABLE IF NOT EXISTS atlas_table_families(generation TEXT, identity TEXT, payload TEXT, PRIMARY KEY(generation,identity))')
   db.execute('CREATE TABLE IF NOT EXISTS atlas_generations(target TEXT PRIMARY KEY, generation TEXT NOT NULL)')
   db.execute('''CREATE TABLE IF NOT EXISTS atlas_binding_changes(
       target TEXT, owner TEXT, subject TEXT, changed REAL NOT NULL,
       PRIMARY KEY(target,owner,subject))''')
   # Facets are derived data. Upgrade active and in-progress generations together.
   version=db.execute("SELECT value FROM settings WHERE key='facet_version'").fetchone()
   if not version or version[0]!='4':
    for key,table in ATLAS_TABLES.items():
     db.execute('DELETE FROM '+table)
     for generation, in db.execute('SELECT active FROM targets WHERE key=? UNION SELECT staging FROM targets WHERE key=?',(key,key)):
      if generation:
       rows=db.execute('SELECT identity,payload FROM records WHERE target=? AND generation=?',(key,generation))
       self._stage_atlas(db,key,generation,((identity,json.loads(payload)) for identity,payload in rows))
    db.execute("INSERT OR REPLACE INTO settings VALUES('facet_version','4')")
   # Each metadata page commits rows and cursor atomically. A process restart
   # resumes that cursor; constructing a reader must not interrupt another runner.
  self.path.chmod(0o600)
 @contextmanager
 def db(self):
  db=sqlite3.connect(self.path,timeout=10);db.row_factory=sqlite3.Row
  try:
   with db:yield db
  finally:db.close()
 def _stage_atlas(self,db,key,generation,items):
  table=ATLAS_TABLES.get(key)
  if not table:return
  from .data_atlas import extract_metric_facets, table_family
  def values():
   for identity,item in items:
    attrs=item['attributes'];codes=item.get('source_codes',{})
    facets=(extract_metric_facets(attrs,codes) if key=='dictionary:metrics' else
            {'family':table_family(str(codes.get('TABLE_NAME_ENG') or attrs.get('TABLE_NAME_ENG') or ''))})
    yield generation,identity,json.dumps({**item,'facets':facets},ensure_ascii=False)
  db.executemany('INSERT INTO '+table+' VALUES(?,?,?)',values())

 def _record_binding_changes(self,db,key,generation):
  """Publish invalidation times in the same transaction as the active pointer."""
  if key not in ATLAS_TABLES and not key.startswith('model:'):
   return
  active=db.execute('SELECT active FROM targets WHERE key=?',(key,)).fetchone()
  if not active or not active[0] or active[0]==generation:
   return
  from .measurements import ROUTES
  tables=[table for _,table in ROUTES.values()]
  def records(version):
   sql='SELECT identity,payload FROM records WHERE target=? AND generation=?'
   params=[key,version]
   if key=='dictionary:tables':
    sql+=' AND identity IN ('+','.join('?' for _ in tables)+')'
    params.extend(tables)
   return dict(db.execute(sql,params))
  previous,current=records(active[0]),records(generation)
  changed=set()
  for identity in previous.keys() | current.keys():
   before,after=previous.get(identity),current.get(identity)
   if before==after:
    continue
   pair=[json.loads(payload) if payload else None for payload in (before,after)]
   if key=='dictionary:metrics':
    def declaration(item):
     if not item:return None
     attrs=item['attributes']
     codes=item.get('source_codes',{})
     return {field:(codes.get(field) or attrs.get(field),attrs.get(field)) for field in attrs}
    if declaration(pair[0])==declaration(pair[1]):continue
    for item in pair:
     if item:
      attrs,codes=item['attributes'],item.get('source_codes',{})
      owner=str(codes.get('OBJ_ID') or attrs.get('OBJ_ID') or '')
      metric=str(codes.get('MEAS_ID') or attrs.get('MEAS_ID') or '')
      if owner and metric:changed.add((key,owner,metric))
   elif key=='dictionary:tables':
    def owner_code(item):
     return item and (item.get('source_codes',{}).get('OBJECT_CODE') or item['attributes'].get('OBJECT_CODE'))
    if owner_code(pair[0])!=owner_code(pair[1]):changed.add((key,'',identity))
   elif pair[0]!=pair[1]:
    changed.add((key,'',identity))
  stamp=self.clock()
  db.executemany('INSERT OR REPLACE INTO atlas_binding_changes VALUES(?,?,?,?)',
                 ((*item,stamp) for item in changed))

 def binding_changes(self,object_code,table):
  with self.db() as db:
   rows=db.execute("""SELECT target,subject,changed FROM atlas_binding_changes
      WHERE (target='dictionary:metrics' AND owner=?) OR target=?
         OR (target='dictionary:tables' AND subject=?)""",(object_code,'model:'+table,table))
   return {(r['target'],r['subject']):r['changed'] for r in rows}

 def _refresh_atlas(self,db,key,generation):
  self._record_binding_changes(db,key,generation)
  table=ATLAS_TABLES.get(key)
  if not table:return
  # Old installations may already have an active or partially synced generation.
  missing=db.execute('SELECT r.identity,r.payload FROM records r WHERE r.target=? AND r.generation=? '
                     'AND NOT EXISTS(SELECT 1 FROM '+table+' a WHERE a.generation=r.generation AND a.identity=r.identity)',
                     (key,generation))
  self._stage_atlas(db,key,generation,((identity,json.loads(payload)) for identity,payload in missing))
  db.execute('INSERT OR REPLACE INTO atlas_generations VALUES(?,?)',(key,generation))

 def _retire_atlas(self,db,key):
  # At the start of the next sync retire old pages outside the publication lock.
  # Keep both the active and any paused generation. Readers join on active only.
  if key in ATLAS_TABLES:
   db.execute('DELETE FROM '+ATLAS_TABLES[key]+' WHERE generation NOT IN '
              '(SELECT active FROM targets WHERE key=? AND active IS NOT NULL UNION '
              'SELECT staging FROM targets WHERE key=? AND staging IS NOT NULL)',(key,key))

 def atlas(self):
  # Upgrade older active catalog generations without source access.
  with self.db() as db:
   for key in ('dictionary:metrics','dictionary:tables'):
    row=db.execute('SELECT active FROM targets WHERE key=?',(key,)).fetchone()
    if row and row['active']:
     ready=db.execute('SELECT generation FROM atlas_generations WHERE target=?',(key,)).fetchone()
     if not ready or ready[0]!=row['active']:
      if not db.in_transaction:db.execute('BEGIN IMMEDIATE')
      active=db.execute('SELECT active FROM targets WHERE key=?',(key,)).fetchone()
      if active and active[0]:self._refresh_atlas(db,key,active[0])
   return {r['target']:r['generation'] for r in db.execute('SELECT * FROM atlas_generations')}
 def has_metric_generation(self):
  with self.db() as db:
   return bool(db.execute("SELECT 1 FROM targets WHERE key='dictionary:metrics' AND active IS NOT NULL").fetchone())

 def policy(self):
  with self.db() as db:r=db.execute("SELECT value FROM settings WHERE key='policy'").fetchone()
  return {**DEFAULT,**(json.loads(r[0]) if r else {})}
 def keys(self):return ['dictionary:'+k for k in DICTIONARIES]+['model:'+t for t in BINDINGS]
 def scheduled_keys(self):return ['dictionary:'+k for k in DICTIONARIES]+['model:'+t for t in self.policy()['model_sync_tables']]
 def _key(self,kind,table=None):return 'model:'+table if kind=='objects' and table in BINDINGS else 'dictionary:'+kind if kind in DICTIONARIES else None
 def interval(self,key):return self.policy()['model_interval_seconds' if key.startswith('model:') else 'dictionary_interval_seconds']
 def _public(self,kind,args,live,refresh=False,allow_source=True):
  signature=json.dumps({'source':self.bus.fingerprint,'kind':kind,'args':args,'metric_scope':2 if kind=='metrics' else None},sort_keys=True);digest=hashlib.sha256(signature.encode()).hexdigest()
  key=self._key(kind,args.get('table'));now=self.clock()
  if not refresh and key:
   cached=self.index_query(kind,args,key)
   if cached is not None:return cached
  with self.db() as db:
   page=db.execute('SELECT payload,at FROM pages WHERE key=?',(digest,)).fetchone()
   state=db.execute('SELECT active,updated FROM targets WHERE key=?',(key,)).fetchone() if key else None
   if state and state['active'] and state['updated'] is not None and 0<=now-state['updated']<self.interval(key):page=None
  if not refresh and page and 0<=now-page['at']<60:
   value=json.loads(page['payload'])
   if value['rows']:return {**value,'read_from':'query_cache','source_accessed':False,'cache_checked_at':iso(page['at']),'max_age_seconds':60}
  if not allow_source:
   from .source import BridgeError
   raise BridgeError('provider_offline_and_cache_unconfirmed')
  data=live()
  value={**data,'read_from':'source','source_accessed':True,'cache_checked_at':iso(now),'max_age_seconds':60,'cache_scope':'exact_query_page_only; not a complete catalog'}
  # Never negative-cache a source result, nor overwrite a good entry on exception.
  if data['rows']:
   with self.db() as db:db.execute('INSERT OR REPLACE INTO pages VALUES(?,?,?)',(digest,json.dumps(value,ensure_ascii=False),now))
  return value
 def directory(self,kind,query='',table=None,page_index=1,limit=20,object_code=None,refresh=False,allow_source=True,service=None):
  from .planning import positive
  positive(page_index,'page_index');positive(limit,'limit')
  if kind not in DICTIONARIES or limit>200 or page_index>1000000 or not isinstance(query,str) or len(query)>128:raise ValueError('Invalid bounded directory request')
  prefixes=service_tables(service) if service else []
  args={'query':query,'table':table,'page_index':page_index,'limit':limit,'object_code':object_code,'service':service}
  return self._public(kind,args,lambda:self.bus._live_directory(kind,query,table,page_index,limit,object_code,service_tables=prefixes),refresh,allow_source)
 def model(self,domain,table,columns,filters=None,page_index=1,page_size=20,refresh=False,allow_source=True):
  from .planning import positive
  from .source import IDENTIFIER
  from .operations import DOMAINS
  positive(page_index,'page_index');positive(page_size,'page_size')
  if domain not in DOMAINS or not IDENTIFIER.fullmatch(table) or not isinstance(columns,list) or not columns or len(columns)>128 or any(not isinstance(c,str) or not IDENTIFIER.fullmatch(c) for c in columns) or page_size>200 or page_index>1000000:raise ValueError('Invalid bounded model request')
  if filters is not None and (not isinstance(filters,dict) or len(filters)>10 or any(k not in columns or not isinstance(v,str) or len(v)>256 for k,v in filters.items())):raise ValueError('Invalid model filters')
  args={'domain':domain,'table':table,'columns':columns,'filters':filters or {},'page_index':page_index,'limit':page_size,'query':''}
  return self._public('objects',args,lambda:self.bus._live_model(domain,table,columns,filters,page_index,page_size),refresh,allow_source)
 def index_query(self,kind,args,key):
  table=args.get('table');query=args.get('query') or '';obj=args.get('object_code');filters=args.get('filters') or {};columns=args.get('columns')
  if kind=='objects' and table==section_atlas.TABLE:return None
  if args.get('domain') and (table not in BINDINGS or args['domain']!=BINDINGS[table][0]):return None
  if kind=='objects' and not (set(columns or [])|set(filters))<=set(BINDINGS.get(table,('','','',[]))[3]):return None
  where=['target=?','generation=?'];params=[]
  def attr(field):return "json_extract(payload,'$.attributes."+field+"')"
  def raw(field):return "COALESCE(NULLIF(json_extract(payload,'$.source_codes."+field+"'),''),"+attr(field)+")"
  if table:
   if kind=='metrics':
    from .data_atlas import object_tables
    object_codes=[code for code, value in object_tables(self).items() if value==table]
    if object_codes:
     obj_id=raw('OBJ_ID')
     where.append(f"(({raw('TABLE_NAME_ENG')}=? AND COALESCE({obj_id},'')='') OR {obj_id}=?)")
     params.extend([table,object_codes[0]])
    else:where.append(attr('TABLE_NAME_ENG')+'=?');params.append(table)
   else:where.append(attr('TABLE_NAME_ENG')+'=?');params.append(table)
  if args.get('service'):
   tables=service_tables(args['service'])
   if kind=='types':
    where.append(raw('NAME_ENG')+' IN ('+','.join('?' for _ in tables)+')');params.extend(t.split('_',2)[2][:-2] for t in tables)
   else:
    where.append('('+' OR '.join(attr('TABLE_NAME_ENG')+' LIKE ?' for _ in tables)+')');params.extend(t[:-1]+'%' for t in tables)
  if query:
   label={'tables':'TABLE_NAME_CHN','types':'NAME_CHN','fields':'PROPERTY_NAME_CHN','metrics':'NAME_CHN','objects':'NAME'}[kind];code={'tables':'TABLE_NAME_ENG','types':'CODE','fields':'PROPERTY_NAME_ENG','metrics':'MEAS_ID','objects':'ID'}[kind]
   where.append('('+attr(label)+' LIKE ? OR '+raw(code)+' LIKE ?)');params.extend(['%'+query+'%']*2)
  if obj:
   field={'tables':'OBJECT_CODE','types':'CODE','metrics':'OBJ_ID'}.get(kind)
   if field is None:return None
   where.append(raw(field)+'=?');params.append(obj)
  for field,value in filters.items():where.append(raw(field)+'=?');params.append(value)
  with self.db() as db:
   state=db.execute('SELECT * FROM targets WHERE key=?',(key,)).fetchone()
   if not state or not state['active'] or state['updated'] is None or not 0<=self.clock()-state['updated']<self.interval(key):return None
   values=[key,state['active'],*params];clause=' AND '.join(where)
   total=db.execute('SELECT count(*) FROM records WHERE '+clause,values).fetchone()[0]
   limit=args['limit'];offset=(args['page_index']-1)*limit
   page=[json.loads(r[0]) for r in db.execute('SELECT payload FROM records WHERE '+clause+' ORDER BY identity LIMIT ? OFFSET ?',[*values,limit,offset])]
  if not page:
   if not self.allow_empty_index:return None
   return {'rows':[],'codes':[],'reported_count':total,'next_page':None,'read_from':'local_index','source_accessed':False,'cache_checked_at':iso(state['updated']),'max_age_seconds':self.interval(key),'catalog_generation':state['active'],'code_only_fields':[],'transaction_snapshot_verified':False}
  required=set(columns or [])|set(filters)
  if any(not required<=set(item['attributes']) for item in page):return None
  rows=[{k:v for k,v in item['attributes'].items() if k in columns} if columns else item['attributes'] for item in page]
  if kind=='metrics' and table:
   for row,item in zip(rows,page):
    row['match_basis']='table_exact' if (item['source_codes'].get('TABLE_NAME_ENG') or item['attributes'].get('TABLE_NAME_ENG'))==table else 'object_type_match'
  return {'rows':rows,'codes':[item['source_codes'] for item in page],'reported_count':total,'next_page':args['page_index']+1 if offset+len(page)<total else None,'read_from':'local_index','source_accessed':False,'cache_checked_at':iso(state['updated']),'max_age_seconds':self.interval(key),'catalog_generation':state['active'],'code_only_fields':sorted({k for item in page for k in item.get('missing_translation_fields',[])}),'transaction_snapshot_verified':False}
 def status(self):
  from .directory_projection import MODEL_DOMAINS
  policy=self.policy();targets=[]
  with self.db() as db:
   for key in self.keys():
    state=db.execute('SELECT * FROM targets WHERE key=?',(key,)).fetchone();s=dict(state) if state else {};count=db.execute('SELECT count(*) FROM records WHERE target=? AND generation=?',(key,s.get('active') or s.get('staging'))).fetchone()[0]
    age=self.clock()-s['updated'] if s.get('updated') else None;complete=bool(s.get('active'));kind='model' if key.startswith('model:') else 'dictionary';name=key.split(':',1)[1]
    targets.append({'target':key,'kind':kind,'table':name if kind=='model' else DICTIONARIES[name],'label':BINDINGS[name][2] if kind=='model' else {'tables':'表目录','types':'对象类型','fields':'字段定义','metrics':'指标定义'}[name],'automatic_sync_selected':kind=='dictionary' or name in policy['model_sync_tables'],'indexed_count':count if complete else 0,'complete':complete,'updated_at':iso(s.get('updated')),'last_successful_sync_at':iso(s.get('updated')) if complete else None,'next_page':s.get('page',1),'source_page_size':s.get('page_size') or min(policy['page_size'],200),'staging_count':db.execute('SELECT count(*) FROM records WHERE target=? AND generation=?',(key,s.get('staging'))).fetchone()[0], 'staging_expected':s.get('expected'),'refresh_in_progress':bool(s.get('staging')),'job_state':s.get('state') or 'idle','last_error':s.get('error'),'freshness':'unbuilt' if not complete else 'fresh' if age is not None and age<self.interval(key) else 'stale','stale':age is not None and age>=self.interval(key),'age_seconds':age,'max_age_seconds':self.interval(key)})
  services={}
  for table,(_,service,_,_) in BINDINGS.items():services.setdefault(service,[]).append(table)
  return {'source_id':'national','source_enabled':True,'display_name':'国调总线 · 电科院','origin':'production','data_environment':'live_production','endpoint':{'protocol':'national_dispatch_proxy'},'policy':policy,'targets':targets,'configured_services':services,'configured_service_count':len(services),'configured_service_names':{'dcloud.model.common.ConModel':'电网与厂站模型服务','dcloud.model.dev.GenerateDevModel':'发电机模型服务','dcloud.model.dev.TransformDevModel':'变压器模型服务','dcloud.model.dev.TransmitDevModel':'交流线路模型服务'},'services':[],'discovered_service_count':None,'service_catalog':{'state':'not_verified','complete':False},'read_strategy':'fresh_index_or_exact_positive_cache_then_source; zero_miss_rechecks_source','freshness_semantics':'目录核对时间，不是量测时间；无源变更游标或事务快照承诺','query_capabilities':{'model_sync_selection':True,'metadata_sync_max_page_rows':1000,'dictionary_sync_max_page_rows':200,'source_taxonomy':True,'provider':'national','operators':['eq','ne','gt','gte','lt','lte','like','in'],'order_by':False,'max_rows':200,'max_conditions':16,'model_domains':dict(MODEL_DOMAINS)}}
 def request(self,target=None,restart=False):
  keys=[target] if target else self.scheduled_keys()
  size=self.policy()['page_size']
  if any(k not in self.keys() for k in keys):raise ValueError('Unknown catalog target')
  with self.db() as db:
   for key in keys:
    existing=db.execute('SELECT * FROM targets WHERE key=?',(key,)).fetchone()
    self._retire_atlas(db,key)
    if existing and existing['state'] in ('running','queued'):
     if restart:raise ValueError('Pause active catalog generation before restarting')
     continue
    if not restart and existing and existing['state']=='paused' and existing['staging']:
     db.execute("UPDATE targets SET state='queued',requested=1,error=NULL WHERE key=?",(key,));continue
    if existing and existing['staging'] and key in ATLAS_TABLES:
     db.execute('DELETE FROM '+ATLAS_TABLES[key]+' WHERE generation=?',(existing['staging'],))
    if existing and existing['staging']:db.execute('DELETE FROM records WHERE target=? AND generation=?',(key,existing['staging']))
    page_size=min(size,200) if key.startswith('dictionary:') or key=='model:'+section_atlas.TABLE else size
    db.execute("INSERT INTO targets(key,staging,page,state,requested,page_size) VALUES(?,?,1,'queued',1,?) ON CONFLICT(key) DO UPDATE SET staging=excluded.staging,page=1,expected=NULL,state='queued',requested=1,error=NULL,page_size=excluded.page_size",(key,uuid.uuid4().hex,page_size))
   db.execute("INSERT OR REPLACE INTO settings VALUES('next_tick','0')")
  return self.status()
 def advance(self,can_access=lambda:True,manual=False):
  if not can_access() or not self.runner.acquire(False):return {'state':'idle','source_requests':0}
  lock=self.path.with_suffix('.sync.lock').open('a')
  try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:
   lock.close();self.runner.release();return {'state':'idle','source_requests':0}
  calls=0
  try:
   policy=self.policy();now=self.clock()
   with self.db() as db:
    last=db.execute("SELECT value FROM settings WHERE key='next_tick'").fetchone()
   if not manual and last and now<float(last[0]):return {'state':'idle','source_requests':0}
   if policy['enabled']:
    status=self.status()
    for target in status['targets']:
     if target['kind']=='model' and target['table'] not in policy['model_sync_tables']:continue
     if target['freshness']!='fresh' and target['job_state'] not in ('queued','running','blocked','paused'):self.request(target['target'])
   for _ in range(policy['max_pages_per_tick']):
    with self.db() as db:r=db.execute("SELECT * FROM targets WHERE requested=1 AND state IN ('queued','running') ORDER BY CASE key WHEN 'dictionary:metrics' THEN 0 WHEN 'dictionary:tables' THEN 1 WHEN 'dictionary:types' THEN 2 ELSE 3 END,key LIMIT 1").fetchone()
    if not r:break
    key=r['key'];page=r['page'];kind,name=key.split(':',1);calls+=1
    try:
     with self.db() as db:db.execute("UPDATE targets SET state='running' WHERE key=?",(key,))
     size=r['page_size'] or min(policy['page_size'],200)
     if kind=='dictionary':data=self.bus._live_directory(name,page_index=page,limit=size)
     elif name==section_atlas.TABLE:data=section_atlas.read_page(self.bus,page,size)
     else:
      domain,_,_,columns=BINDINGS[name];data=self.bus._live_model(domain,name,columns,page_index=page,page_size=size,metadata_batch=True)
     if r['expected'] is not None and r['expected']!=data['reported_count']:raise BridgeError('source_catalog_count_changed')
     with self.db() as db:
      staged=[]
      for index,row in enumerate(data['rows']):
       item=normalized('objects' if kind=='model' else name,row,data['codes'][index] if index<len(data.get('codes',[])) else {},name if kind=='model' else None,data.get('code_only_fields',[]))
       db.execute('INSERT INTO records VALUES(?,?,?,?)',(key,r['staging'],item['object_id'],json.dumps(item,ensure_ascii=False)))
       if key in ATLAS_TABLES:staged.append((item['object_id'],item))
      self._stage_atlas(db,key,r['staging'],staged)
      count=db.execute('SELECT count(*) FROM records WHERE target=? AND generation=?',(key,r['staging'])).fetchone()[0]
      if data['next_page'] is None:
       if count!=data['reported_count']:raise BridgeError('catalog_generation_count_mismatch')
       self._refresh_atlas(db,key,r['staging'])
       db.execute('DELETE FROM pages')
       db.execute("UPDATE targets SET active=staging,staging=NULL,page=1,expected=?,updated=?,state='idle',requested=0,error=NULL WHERE key=?",(count,now,key))
       db.execute('DELETE FROM records WHERE target=? AND generation<>?',(key,r['staging']))
      else:db.execute('UPDATE targets SET expected=?,page=? WHERE key=?',(data['reported_count'],data['next_page'],key))
    except Exception as error:
     with self.db() as db:db.execute("UPDATE targets SET state='blocked',requested=0,error=? WHERE key=?",(getattr(error,'reason',type(error).__name__),key))
     break
   with self.db() as db:db.execute("INSERT OR REPLACE INTO settings VALUES('next_tick',?)",(str(now+policy['tick_seconds']),))
   return {'state':'advanced','source_requests':calls}
  finally:
   fcntl.flock(lock,fcntl.LOCK_UN);lock.close();self.runner.release()
 def manage(self,operation,args,can_access):
  fields={'taxonomy':{'source','refresh'},'status':{'source'},'configure':{'source','policy'},'sync':{'source','target','restart'},'pause':{'source','target'},'advance':{'source'},'children':{'source','organization_type','parent_id','limit','offset'},'browse':{'source','kind','table','query','limit','offset','object_code','service'}}
  if operation not in fields or set(args)-fields[operation] or args.get('source','national')!='national':raise ValueError('Unsupported national directory operation or arguments')
  if operation=='status':return {'sources':[self.status()]}
  if operation=='taxonomy':
   from .catalog_taxonomy import taxonomy
   return taxonomy(self,can_access,refresh=args.get('refresh',False))
  if operation=='configure':
   patch=args.get('policy',{})
   if not isinstance(patch,dict) or set(patch)-set(DEFAULT):raise ValueError('Unknown synchronization policy field')
   for key,value in patch.items():
    if key=='enabled':
     if type(value)is not bool:raise ValueError('enabled must be boolean')
    elif key=='model_sync_tables':
     if not isinstance(value,list) or len(value)!=len(set(value)) or any(not isinstance(t,str) or t not in BINDINGS for t in value):raise ValueError('Unknown full model sync table')
    elif key=='excluded_services':
     if value!=[]:raise ValueError('National interface exclusions are not supported')
    elif type(value)is not int or not BOUNDS[key][0]<=value<=BOUNDS[key][1]:raise ValueError('Policy outside bounds')
   with self.db() as db:db.execute("INSERT OR REPLACE INTO settings VALUES('policy',?)",(json.dumps({**self.policy(),**patch}),))
   return self.status()
  if operation=='children':return result('unavailable',gaps=[gap('organization_not_authorized','国调组织模型未授权，不能从内网补齐。')])
  if operation=='sync':
   if not can_access():raise ValueError('Provider offline; source synchronization paused')
   if type(args.get('restart',False))is not bool:raise ValueError('restart must be boolean')
   return self.request(args.get('target'),restart=args.get('restart',False))
  if operation=='pause':
   with self.db() as db:
    if args.get('target'):db.execute("UPDATE targets SET state='paused',requested=0 WHERE key=?",(args['target'],))
    else:db.execute("UPDATE targets SET state='paused',requested=0")
   return self.status()
  if operation=='advance':return self.advance(can_access,manual=True)
  return self.browse(args,can_access)
 def table_details(self,items):
  names=[o['attributes']['TABLE_NAME_ENG'] for o in items]
  if not names:return
  counts={};types={};state=None
  with self.db() as db:
   db.execute('BEGIN')
   state=db.execute("SELECT active,updated FROM targets WHERE key='dictionary:fields'").fetchone()
   if state and state['active']:
    sql="SELECT json_extract(payload,'$.attributes.TABLE_NAME_ENG') AS name,count(*) AS n,MAX(json_extract(payload,'$.attributes.PROPERTY_NAME_ENG')='ID') AS has_id,MAX(json_extract(payload,'$.attributes.PROPERTY_NAME_ENG')='NAME') AS has_name FROM records WHERE target='dictionary:fields' AND generation=? AND json_extract(payload,'$.attributes.TABLE_NAME_ENG') IN ("+','.join('?' for _ in names)+') GROUP BY name'
    counts={r['name']:dict(r) for r in db.execute(sql,[state['active'],*names])}
   ts=db.execute("SELECT active FROM targets WHERE key='dictionary:types'").fetchone()
   if ts and ts['active']:
    types={str(r['CODE']):r for (payload,) in db.execute("SELECT payload FROM records WHERE target='dictionary:types' AND generation=?",(ts['active'],)) for r in [json.loads(payload)['attributes']]}
  for item in items:
   name=item['attributes']['TABLE_NAME_ENG'];fields=counts.get(name);typ=types.get(str(item['attributes'].get('OBJECT_CODE')),{})
   item['object_type_name']=typ.get('NAME_CHN')
   item['field_count']=fields['n'] if fields else None
   item['field_count_complete']=bool(fields and state and state['active'])
   item['field_count_updated_at']=iso(state['updated']) if state else None
   item['field_count_freshness']='fresh' if state and state['updated'] is not None and 0<=self.clock()-state['updated']<self.interval('dictionary:fields') else 'unknown_or_stale'
   item['access']['organization_authorized']=False if typ.get('CATEGORY')=='ORG' or name.startswith('SG_ORG_') else None
   item['access']['generic_object_lookup_configured']=bool(fields and fields['has_id'] and fields['has_name'] and name.endswith('_B') and typ.get('CATEGORY')!='ORG' and not name.startswith('SG_ORG_'))
 def browse(self,args,can_access):
  kind=args.get('kind','objects');limit=args.get('limit',50);offset=args.get('offset',0);table=args.get('table');query=args.get('query','');obj=args.get('object_code')
  if type(limit)is not int or not 1<=limit<=100 or type(offset)is not int or offset<0 or offset%limit:raise ValueError('Directory offset must align to bounded page size')
  if not isinstance(query,str) or len(query)>128:raise ValueError('Bounded query required')
  if kind=='services':
   state=self.status();services=[{'object_id':s,'name':state['configured_service_names'][s],'attributes':{'INTERFACE':s},'bound_tables':tables,'configured':True,'discovered':False} for s,tables in state['configured_services'].items() if query.casefold() in s.casefold() or query in state['configured_service_names'][s]]
   return result('ok',{'objects':services[offset:offset+limit],'total':len(services),'next_offset':None,'read_from':'declared_bindings','source_accessed':False,'scope':'仅为已绑定模型接口，不是源端全部服务清单'})
  try:
   if kind in DICTIONARIES:
    data=self.directory(kind,query,table,offset//limit+1,limit,obj,allow_source=can_access(),service=args.get('service'))
    items=[normalized(kind,row,data.get('codes',[{}]*len(data['rows']))[i],code_only=data.get('code_only_fields',[])) for i,row in enumerate(data['rows'])];total=data['reported_count'];next_offset=offset+len(items) if data['next_page'] else None
   elif kind=='objects':
    choices=[(t,b) for t,b in BINDINGS.items() if (not table or t==table) and (not args.get('service') or b[1]==args['service'])]
    if table and not choices:
     if not can_access():raise ValueError('Provider offline; unbound object lookup requires source evidence')
     from .operations import ident,literal
     from .source import query_sql,BridgeError
     ident(table)
     if table.startswith('SG_ORG_'):raise BridgeError('organization_not_authorized')
     fields=self.directory('fields',table=table,limit=200,allow_source=True)
     if fields.get('next_page') or not {'ID','NAME'}<={r['PROPERTY_NAME_ENG'] for r in fields['rows']}:raise BridgeError('object_identity_columns_unconfirmed')
     sql='SELECT ID,NAME FROM SG_DB:'+table
     if query:sql+=' WHERE (ID LIKE '+literal('%'+query+'%')+' OR NAME LIKE '+literal('%'+query+'%')+')'
     sql+=' ORDER BY ID'
     data=self._public('objects',{'query':query,'table':table,'page_index':offset//limit+1,'limit':limit},lambda:query_sql(self.bus.call,table,['ID','NAME'],sql,page_index=offset//limit+1,page_size=limit),allow_source=True)
     items=[normalized('objects',r,data.get('codes',[{}]*len(data['rows']))[i],table) for i,r in enumerate(data['rows'])]
     return result('ok',{'source_id':'national','objects':items,'total':data['reported_count'],'next_offset':offset+len(items) if data['next_page'] else None,'read_from':data['read_from'],'source_accessed':data.get('source_accessed',False),'scope':'未配置专用对象索引；经实际字段核对后有界直查源端SQL，不代表源缺失。'})
    if not choices:return result('partial',{'objects':[],'total':None,'next_offset':None,'tables':[],'scope':'当前接口未声明对象浏览表，不代表源端无对象。'},gaps=[gap('model_binding_unknown','请选择已绑定对象表或表记录查询。')])
    if len(choices)>1:
     return result('partial',{'objects':[],'total':None,'next_offset':None,'tables':[],'scope':'请选择对象表以直接核对源端范围；已声明对象表不代表全源全部对象。'},gaps=[gap('object_table_required','请在表名中选择对象表，或从表详情进入业务对象名录。',tables=[t for t,_ in choices])])
    table,binding=choices[0];domain,_,_,columns=binding
    if query:
     from .operations import literal
     from .source import query_sql
     sql='SELECT '+','.join(columns)+' FROM SG_DB:'+table+' WHERE (ID LIKE '+literal('%'+query+'%')+' OR NAME LIKE '+literal('%'+query+'%')+') ORDER BY ID'
     data=self._public('objects',{'query':query,'table':table,'page_index':offset//limit+1,'limit':limit},lambda:query_sql(self.bus.call,table,columns,sql,page_index=offset//limit+1,page_size=limit),allow_source=can_access())
    else:data=self.model(domain,table,columns,page_index=offset//limit+1,page_size=limit,allow_source=can_access())
    if data is None:raise ValueError('Provider offline; no cached result')
    items=[normalized('objects',row,data.get('codes',[{}]*len(data['rows']))[i],table,data.get('code_only_fields',[])) for i,row in enumerate(data['rows'])];total=data['reported_count'];next_offset=offset+len(items) if data['next_page'] else None
   else:raise ValueError('Unsupported directory kind')
   if kind=='tables':self.table_details(items)
   for item in items:item['source_id']='national'
   data_view={'source_id':'national','source_fingerprint':self.bus.fingerprint,'objects':items,'total':total,'next_offset':next_offset,'read_from':data['read_from'],'source_accessed':data.get('source_accessed',False),'checked_at':data.get('cache_checked_at'),'tables':[t for t in self.status()['targets'] if t['target']==self._key(kind,table)],'scope':'按当前条件读取；源定义、索引完整性与业务量测覆盖分别核验。','transaction_snapshot_verified':False}
   return result('ok',data_view,provenance={'provider_id':'epri-national-dispatch-bus','source_accessed':data_view['source_accessed']})
  except Exception as error:
   return result('unavailable',{'objects':[],'total':None,'next_offset':None,'read_from':'unconfirmed'},gaps=[gap(getattr(error,'reason','catalog_source_unconfirmed'),'未能确认本次目录结果；不能解释成没有数据。保留原条件，检查源错误或缓存状态。',error_type=type(error).__name__)])
