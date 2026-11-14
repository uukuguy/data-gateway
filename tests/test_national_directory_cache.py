import json,tempfile,time,unittest,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus/src'))
from epri_national_dispatch_bus.operations import NationalBus
class NationalDirectoryTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.calls=[];self.now=[1000.];self.source_fails=False
  def call(req,timeout):
   self.calls.append(req)
   if self.source_fails:raise TimeoutError('fixture failure')
   p=req['params'];size=p.get('pageSize',20);page=p.get('pageIndex',1)
   sql=p.get('sql','');field='TABLE_NAME_ENG' if 'SG_META_TABLE' in sql else 'PROPERTY_NAME_ENG' if 'SG_META_PROPERTY' in sql else 'ID'
   columns=sql.split('SELECT ',1)[1].split(' FROM ',1)[0].split(',') if sql else ['ID','NAME']
   rows=[{name:{'value':{'TABLE_NAME_ENG':'SG_CON_PWRGRID_B','TABLE_NAME_CHN':'Fixture table','ID':'fixture-grid','NAME':'Fixture grid','PROPERTY_NAME_ENG':'ID'}.get(name,'fixture')} for name in columns}]
   if 'no-match' in sql or 'no-match' in str(p.get('filters','')):rows=[]
   values=rows[(page-1)*size:page*size]
   return {'success':True,'body':json.dumps({'code':'200','data':{'count':len(rows),'values':values}})}
  self.bus=NationalBus({'url':'http://fixture','source_fingerprint':'fixture-v1','state_path':self.tmp.name},call=call)
  self.catalog=self.bus.directory_catalog();self.catalog.clock=lambda:self.now[0]
 def browse(self,**extra):return self.bus.manage_data('browse',{'source':'national','kind':'tables','limit':20,**extra})
 def test_unbuilt_directory_reads_source_and_positive_page_reuses_cache(self):
  first=self.browse();self.assertEqual(first['data']['read_from'],'source');self.assertTrue(first['data']['objects'])
  before=len(self.calls);second=self.browse();self.assertEqual(second['data']['read_from'],'query_cache');self.assertEqual(len(self.calls),before)
 def test_expired_page_revalidates_source(self):
  self.browse();self.now[0]+=301;before=len(self.calls);r=self.browse();self.assertEqual(r['data']['read_from'],'source');self.assertGreater(len(self.calls),before)
 def test_empty_never_becomes_source_absence_or_negative_cache(self):
  a=self.browse(query='no-match');before=len(self.calls);b=self.browse(query='no-match');self.assertEqual(a['data']['objects'],[]);self.assertGreater(len(self.calls),before);self.assertTrue(b['data']['source_accessed'])
 def test_failure_is_gap_and_does_not_replace_cached_data_with_zero(self):
  self.browse();self.now[0]+=301;self.source_fails=True;r=self.browse();self.assertEqual(r['status'],'unavailable');self.assertTrue(r['gaps']);self.assertIsNone(r['data'].get('total'))
 def test_full_generation_is_used_but_zero_match_still_reads_source(self):
  self.bus.manage_data('sync',{'source':'national','target':'dictionary:tables'})
  self.bus.background_tick();self.assertTrue(next(t for t in self.bus.manage_data('status',{})['sources'][0]['targets'] if t['target']=='dictionary:tables')['complete'])
  before=len(self.calls);r=self.browse();self.assertEqual(r['data']['read_from'],'local_index');self.assertEqual(len(self.calls),before)
  self.browse(query='no-match');self.assertGreater(len(self.calls),before)
 def test_offline_cannot_fill_index_from_source(self):
  r=self.bus.manage_data('browse',{'source':'national','kind':'tables'},source_access_allowed=lambda:False)
  self.assertEqual(r['status'],'unavailable');self.assertFalse(self.calls)
 def test_org_access_does_not_silently_borrow_other_provider(self):
  r=self.bus.manage_data('children',{'source':'national','parent_id':'fixture'})
  self.assertEqual(r['status'],'unavailable');self.assertEqual(r['gaps'][0]['reason'],'organization_not_authorized')
 def test_sync_failure_preserves_active_generation(self):
  self.bus.manage_data('sync',{'source':'national','target':'dictionary:tables'});self.bus.background_tick()
  self.source_fails=True;self.bus.manage_data('sync',{'source':'national','target':'dictionary:tables'});self.bus.background_tick()
  state=self.bus.manage_data('status',{})['sources'][0];target=next(t for t in state['targets'] if t['target']=='dictionary:tables');self.assertTrue(target['complete']);self.assertEqual(target['job_state'],'blocked')
  r=self.browse();self.assertTrue(r['data']['objects'])

 def test_stale_complete_index_rechecks_source(self):
  self.bus.manage_data('sync',{'source':'national','target':'dictionary:tables'});self.bus.background_tick()
  self.now[0]+=86401;before=len(self.calls);r=self.browse();self.assertEqual(r['data']['read_from'],'source');self.assertGreater(len(self.calls),before)
 def test_unfinished_generation_cannot_hide_other_source_records(self):
  def two(req,timeout):
   p=req['params'];rows=[{'TABLE_NAME_ENG':{'value':name},'TABLE_NAME_CHN':{'value':name},'OBJECT_CODE':{'value':'fixture'}} for name in ['TABLE_A','TABLE_B']]
   page=p.get('pageIndex',1);size=p.get('pageSize',20)
   return {'success':True,'body':json.dumps({'code':'200','data':{'count':2,'values':rows[(page-1)*size:page*size]}})}
  self.bus.call=two
  self.bus.manage_data('configure',{'source':'national','policy':{'page_size':1,'max_pages_per_tick':1}})
  self.bus.manage_data('sync',{'source':'national','target':'dictionary:tables'});self.bus.background_tick()
  target=next(t for t in self.catalog.status()['targets'] if t['target']=='dictionary:tables');self.assertFalse(target['complete']);self.assertEqual(target['staging_count'],1)
  r=self.browse();self.assertEqual(len(r['data']['objects']),2);self.assertEqual(r['data']['read_from'],'source')
 def test_source_fingerprint_isolates_all_cached_generations(self):
  self.bus.manage_data('sync',{'source':'national','target':'dictionary:tables'});self.bus.background_tick()
  other=NationalBus({'url':'http://fixture','source_fingerprint':'other-source','state_path':self.tmp.name},call=self.bus.call)
  self.assertNotEqual(other.directory_catalog().path,self.catalog.path)
  r=other.manage_data('browse',{'source':'national','kind':'tables'});self.assertEqual(r['data']['read_from'],'source')
 def test_paused_sync_resumes_same_generation_and_page(self):
  self.bus.manage_data('sync',{'target':'dictionary:tables'})
  with self.catalog.db() as db:db.execute("UPDATE targets SET page=7,expected=2000,state='paused',requested=0 WHERE key='dictionary:tables'")
  with self.catalog.db() as db:before=dict(db.execute("SELECT * FROM targets WHERE key='dictionary:tables'").fetchone())
  self.bus.manage_data('sync',{'target':'dictionary:tables'})
  with self.catalog.db() as db:after=dict(db.execute("SELECT * FROM targets WHERE key='dictionary:tables'").fetchone())
  self.assertEqual((after['staging'],after['page'],after['expected']),(before['staging'],7,2000));self.assertEqual(after['state'],'queued')
 def test_explicit_advance_is_not_silently_skipped_by_background_tick(self):
  self.bus.manage_data('sync',{'target':'dictionary:tables'});self.bus.manage_data('advance',{})
  self.bus.manage_data('sync',{'target':'dictionary:types'});before=len(self.calls)
  r=self.bus.manage_data('advance',{});self.assertGreater(len(self.calls),before);self.assertEqual(r['state'],'advanced')
 def test_service_switch_filters_table_families_in_source_sql(self):
  self.browse(service='dcloud.model.dev.GenerateDevModel')
  self.assertIn("TABLE_NAME_ENG LIKE 'SG_DEV_GENERATOR_%'",self.calls[-1]['params']['sql'])
 def test_unbound_object_table_has_bounded_source_sql_fallback(self):
  original=self.bus.call
  def source(req,timeout):
   if 'SG_META_PROPERTY' in req['params'].get('sql',''):
    return {'success':True,'body':json.dumps({'code':'200','data':{'count':2,'values':[{'PROPERTY_NAME_ENG':{'value':x},'DATA_TYPE':{'value':'VC'}} for x in ['ID','NAME']]}})}
   return original(req,timeout)
  self.bus.call=source
  r=self.bus.manage_data('browse',{'source':'national','kind':'objects','table':'SG_CON_LOAD_B','limit':20})
  self.assertEqual(r['status'],'ok');self.assertTrue(r['data']['source_accessed']);self.assertTrue(any('SG_DB:SG_CON_LOAD_B' in x['params'].get('sql','') for x in self.calls))
 def test_model_lookup_uses_keyword_only_reader_parameters(self):
  r=self.bus.query_model_records('container','SG_CON_PWRGRID_B',['ID','NAME'],filters={'NAME':'Fixture grid'},page_size=20)
  self.assertTrue(r['rows']);self.assertEqual(self.calls[-1]['method'],'getDataList');self.assertIn("NAME='Fixture grid'",self.calls[-1]['params']['filter'])
 def test_table_details_use_completed_field_index_without_claiming_it_is_missing(self):
  with self.catalog.db() as db:
   db.execute("INSERT INTO targets(key,active,updated,state) VALUES('dictionary:fields','fields-fixture',?,'idle')",(self.now[0],))
   for field in ['ID','NAME']:
    attrs={'TABLE_NAME_ENG':'SG_CON_PWRGRID_B','PROPERTY_NAME_ENG':field}
    db.execute('INSERT INTO records VALUES(?,?,?,?)',('dictionary:fields','fields-fixture',field,json.dumps({'attributes':attrs})))
  r=self.browse();o=r['data']['objects'][0];self.assertEqual(o['field_count'],2);self.assertTrue(o['field_count_complete']);self.assertTrue(o['access']['generic_object_lookup_configured'])
 def test_source_catalog_count_drift_is_named_and_keeps_partial_generation(self):
  self.bus.manage_data('sync',{'target':'dictionary:tables'})
  with self.catalog.db() as db:db.execute("UPDATE targets SET expected=9999 WHERE key='dictionary:tables'")
  self.bus.manage_data('advance',{})
  t=next(t for t in self.catalog.status()['targets'] if t['target']=='dictionary:tables')
  self.assertEqual(t['last_error'],'source_catalog_count_changed');self.assertFalse(t['complete']);self.assertEqual(t['job_state'],'blocked')
 def test_explicit_source_mode_bypasses_a_fresh_index(self):
  self.bus.manage_data('sync',{'target':'dictionary:tables'});self.bus.manage_data('advance',{})
  before=len(self.calls);r=self.bus.search_directory('tables',access_mode='source');self.assertGreater(len(self.calls),before);self.assertEqual(r['read_from'],'source')
 def test_cache_only_mode_never_calls_the_bus(self):
  from epri_national_dispatch_bus.source import BridgeError
  before=len(self.calls)
  with self.assertRaises(BridgeError):self.bus.query_model_records('container','SG_CON_PWRGRID_B',['ID','NAME'],access_mode='cache')
  self.assertEqual(len(self.calls),before)
 def test_metadata_sync_batches_are_private_and_generation_page_size_is_fixed(self):
  self.bus.manage_data('configure',{'policy':{'page_size':1000}})
  self.bus.manage_data('sync',{'target':'model:SG_CON_PWRGRID_B'})
  with self.catalog.db() as db:old=dict(db.execute("SELECT * FROM targets WHERE key='model:SG_CON_PWRGRID_B'").fetchone())
  self.assertEqual(old['page_size'],1000)
  self.bus.manage_data('configure',{'policy':{'page_size':200}})
  self.bus.manage_data('advance',{});self.assertEqual(self.calls[-1]['params']['pageSize'],1000)
 def test_explicit_restart_uses_new_generation_and_new_page_size(self):
  self.bus.manage_data('sync',{'target':'model:SG_CON_PWRGRID_B'});self.bus.manage_data('pause',{'target':'model:SG_CON_PWRGRID_B'})
  with self.catalog.db() as db:old=db.execute("SELECT staging FROM targets WHERE key='model:SG_CON_PWRGRID_B'").fetchone()[0]
  self.bus.manage_data('configure',{'policy':{'page_size':1000}})
  self.bus.manage_data('sync',{'target':'model:SG_CON_PWRGRID_B','restart':True})
  with self.catalog.db() as db:r=dict(db.execute("SELECT * FROM targets WHERE key='model:SG_CON_PWRGRID_B'").fetchone())
  self.assertNotEqual(r['staging'],old);self.assertEqual((r['page'],r['page_size']),(1,1000))
 def test_sync_all_defaults_to_dictionaries_and_small_grid_directory(self):
  self.bus.manage_data('sync',{})
  with self.catalog.db() as db:queued={r[0] for r in db.execute('SELECT key FROM targets WHERE requested=1')}
  self.assertEqual(queued,{'dictionary:tables','dictionary:types','dictionary:fields','dictionary:metrics','model:SG_CON_PWRGRID_B'})
 def test_automatic_full_sync_does_not_include_large_object_directories(self):
  self.bus.manage_data('configure',{'policy':{'enabled':True,'max_pages_per_tick':8}});self.bus.background_tick()
  model_tables={r['params'].get('tableName') for r in self.calls if r['method']=='getDataList'}
  self.assertLessEqual(model_tables,{'SG_CON_PWRGRID_B'})
