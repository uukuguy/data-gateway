import tempfile,unittest
from pathlib import Path
from epri_service_bus.catalog_sync import CatalogSync
from epri_service_bus.measurement import SourceError
class FakeViews:
 def __init__(self):
  self.sources={'prod':{'enabled':True,'tables':{'MODEL':{'service':'dcloud.model.common.ConModel'}}}};self.rows={'MODEL':{'table':'MODEL','complete':True,'refresh_in_progress':False,'updated_at':'2026-11-08T00:00:00+00:00','indexed_count':2,'reported_count':2,'next_page':None}};self.calls=[];self.fail=False
 def fingerprint(self,source):return 'source-v1'
 def index_state(self,source,table):return dict(self.rows[table])
 def refresh(self,source,table,max_pages=1,page_size=200,reset=False):
  self.calls.append((table,page_size,reset))
  if self.fail:raise SourceError('source_timeout','unknown remote result')
  row=self.rows[table]
  if not row['refresh_in_progress']:row.update(refresh_in_progress=True,next_page=1)
  row['next_page']+=1
  if row['next_page']>=3:row.update(refresh_in_progress=False,next_page=None,updated_at='2026-11-10T00:00:00+00:00')
  return dict(row)
class NoDictionaries:
 definitions={}
class SyncTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.models=FakeViews();self.now=1794182400.;self.sync=CatalogSync(self.models,Path(self.tmp.name),directory=NoDictionaries(),services=False,clock=lambda:self.now)
 def test_disabled_default_does_not_read_source(self):
  self.sync.advance();self.assertEqual(self.models.calls,[])
 def test_fresh_enabled_does_not_read_source_and_due_run_is_bounded(self):
  self.sync.configure('prod',{'enabled':True,'max_pages_per_tick':1});self.now=1794096001.;self.sync.advance();self.assertEqual(self.models.calls,[])
  self.now=1794270000.;self.sync.advance();self.assertEqual(len(self.models.calls),1);self.assertTrue(self.sync.status('prod')['targets'][0]['refresh_in_progress'])
 def test_explicit_request_resume_and_failure_requires_review(self):
  self.sync.request('prod','model:MODEL');self.models.fail=True;self.sync.advance();self.assertEqual(len(self.models.calls),1)
  self.now+=10000;self.sync.advance();self.assertEqual(len(self.models.calls),1);self.assertEqual(self.sync.status('prod')['targets'][0]['job_state'],'blocked')
  self.models.fail=False;self.sync.request('prod','model:MODEL');self.sync.advance();self.assertFalse(self.sync.status('prod')['targets'][0]['refresh_in_progress'])
 def test_pause_keeps_old_snapshot_and_no_requests_until_resumed(self):
  self.sync.configure('prod',{'max_pages_per_tick':1});self.sync.request('prod','model:MODEL');self.sync.advance();self.sync.pause('prod','model:MODEL');self.now+=99999;self.sync.advance();self.assertEqual(len(self.models.calls),1)
  restarted=CatalogSync(self.models,Path(self.tmp.name),directory=NoDictionaries(),services=False,clock=lambda:self.now);restarted.request('prod','model:MODEL');restarted.advance();self.assertEqual(len(self.models.calls),2);self.assertFalse(self.models.calls[-1][2])
 def test_disabled_source_and_invalid_policy_cannot_start_network(self):
  self.models.sources['prod']['enabled']=False;self.sync.request('prod','model:MODEL');self.sync.advance();self.assertEqual(self.models.calls,[])
  for patch in [{'max_pages_per_tick':1000},{'page_size':True},{'enabled':'true'},{'password':'x'}]:
   with self.subTest(patch=patch),self.assertRaises(ValueError):self.sync.configure('prod',patch)
 def test_configuration_change_disables_automatic_reads_until_reviewed(self):
  self.sync.configure('prod',{'enabled':True});self.models.fingerprint=lambda source:'source-v2';self.sync.advance();self.assertEqual(self.models.calls,[])
  status=self.sync.status('prod');self.assertFalse(status['policy']['enabled']);self.assertTrue(status['configuration_changed'])
 def test_cross_process_guard_prevents_duplicate_advancement(self):
  import fcntl
  self.sync.request('prod','model:MODEL')
  with (Path(self.tmp.name)/'runner.lock').open('a') as guard:
   fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB);self.assertEqual(self.sync.advance()['state'],'busy')
  self.assertEqual(self.models.calls,[])
 def test_live_provider_gate_can_stop_between_pages(self):
  self.sync.request('prod','model:MODEL');allowed=[True];original=self.models.refresh
  def refresh(*a,**kw):
   result=original(*a,**kw);allowed[0]=False;return result
  self.models.refresh=refresh;self.sync.advance(can_access=lambda:allowed[0]);self.assertEqual(len(self.models.calls),1)
 def test_new_snapshot_replaces_removed_rows_only_after_complete(self):
  import json
  from epri_service_bus.model_sources import ModelSources
  data=['A','B']
  class Transport:
   def _exchange(self,command,timeout=None):
    request=json.loads(command.decode().split('.getDataList(',1)[1].split(')\r\n',1)[0]);index=request['pageIndex']-1;identifier=data[index]
    return json.dumps({'code':'200','data':{'count':2,'values':[{'ID':{'code':identifier,'value':identifier},'NAME':{'code':identifier,'value':identifier}}]}}).encode()+b'\ndubbo>'
  models=ModelSources({'prod':{'origin':'production','host':'source.invalid','tables':{'MODEL':{'service':'dcloud.model.common.ConModel','columns':['ID','NAME']}}}},Path(self.tmp.name)/'views',lambda c:Transport())
  models.refresh('prod','MODEL',max_pages=2,page_size=1);data[:]=['A','C'];sync=CatalogSync(models,Path(self.tmp.name)/'sync2',directory=NoDictionaries(),services=False,clock=lambda:self.now)
  sync.configure('prod',{'page_size':1,'max_pages_per_tick':1});sync.request('prod','model:MODEL');sync.advance()
  self.assertEqual({v['object_id'] for v in models.search('prod')['objects']},{'A','B'});self.assertTrue(sync.status('prod')['targets'][0]['refresh_in_progress'])
  self.now+=31;sync.advance();self.assertEqual({v['object_id'] for v in models.search('prod')['objects']},{'A','C'});self.assertFalse(sync.status('prod')['targets'][0]['refresh_in_progress'])

 def test_restart_during_source_page_is_held_until_explicit_review(self):
  self.sync.request('prod','model:MODEL')
  with self.sync._edit() as doc:
   job=self.sync._source(doc,'prod')['jobs']['model:MODEL'];job.update(state='running',inflight=True)
  restarted=CatalogSync(self.models,Path(self.tmp.name),directory=NoDictionaries(),services=False,clock=lambda:self.now);restarted.advance()
  self.assertEqual(self.models.calls,[]);row=restarted.status('prod')['targets'][0];self.assertEqual(row['job_state'],'blocked');self.assertEqual(row['last_error'],'catalog_sync_interrupted_unknown')

 def test_visibility_exclusions_persist_and_survive_source_change_without_enabling_reads(self):
  names=['dcloud.model.auto.SoftwareModel']
  self.sync.configure('prod',{'excluded_services':names,'enabled':True})
  reopened=CatalogSync(self.models,Path(self.tmp.name),directory=NoDictionaries(),services=False,clock=lambda:self.now)
  self.assertEqual(reopened.status('prod')['policy']['excluded_services'],names)
  self.models.fingerprint=lambda source:'changed'
  state=reopened.status('prod');self.assertEqual(state['policy']['excluded_services'],names);self.assertFalse(state['policy']['enabled'])
  for value in [['invalid interface'],[1],'not-a-list']:
   with self.subTest(value=value),self.assertRaises(ValueError):reopened.configure('prod',{'excluded_services':value})
