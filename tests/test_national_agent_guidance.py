"""Client-visible guidance and evidence-scoped bindings; synthetic records only."""
import contextvars
import json
from pathlib import Path
import sys
import threading
import time
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus/src'))
import test_national_measurements as fixtures

class GuidanceTests(unittest.TestCase):
    setUp=fixtures.MeasurementJobTests.setUp
    prepare=fixtures.MeasurementJobTests.prepare
    def test_discovery_returns_evidence_binding_and_original_window(self):
        job=self.prepare()['job_id'];self.service.fetch(job)
        before=len(self.calls)
        r=self.service.discover(method='PwrgridConMeasure',object_ids=['fixture-grid'],metric_id='metric-fixture',
            start_time='2020-12-31T23:59:00+08:00',end_time='2021-01-01T00:02:00+08:00')
        self.assertEqual(len(self.calls),before)
        self.assertEqual(r['binding_status'],'unique_observed')
        self.assertEqual(r['verified_bindings'][0]['data_source_id'],'source-fixture')
        self.assertEqual(r['next_actions'][0]['tool'],'prepare_national_measurement_query')
        self.assertEqual(r['next_actions'][0]['arguments']['start_time'],'2020-12-31T23:59:00+08:00')
        self.assertEqual(r['next_actions'][0]['arguments']['sample_minutes'],1)
    def test_expired_shards_and_cold_start_do_not_refresh_historical_evidence(self):
        job = self.prepare()['job_id']
        self.service.fetch(job)
        args = dict(method='PwrgridConMeasure', object_ids=['fixture-grid'], metric_id='metric-fixture',
                    start_time='2020-12-31T23:59:00+08:00', end_time='2021-01-01T00:02:00+08:00',
                    sample_minutes=1)
        with self.service.engine._db() as db:
            db.execute("UPDATE attempts SET updated=? WHERE job=?", (time.time()-8*86400, job))
            db.execute("DELETE FROM observed_metric_atlas")
            db.execute("DELETE FROM atlas_recorded_bindings")
        before = len(self.calls)
        atlas = self.service.binding_atlas
        self.assertEqual(atlas.backfill_from_existing_jobs(self.service), 1)
        choice = atlas.build_data_source_choice_point(self.service.fingerprint, args['method'],
                                                      'fixture-grid', args['metric_id'])
        self.assertEqual(choice['candidates'], [])
        self.assertEqual(choice['recheck_required_count'], 1)
        r = self.service.discover(**args)
        self.assertEqual(len(self.calls), before)
        self.assertEqual(r['binding_status'], 'not_observed')
        self.assertEqual(r['excluded_unfresh_shards'], 2)
        self.assertEqual(r['evidence_pages_examined'], 0)
        action, = r['next_actions']
        self.assertEqual(action['tool'], 'discover_national_measurements')
        self.assertEqual(action['arguments'], dict(args, lookup_source=True))
        self.assertFalse(self.service.discover(method=args['method'], object_ids=args['object_ids'],
                                               metric_id=args['metric_id'])['next_actions'])

    def test_no_evidence_does_not_invent_binding_or_next_prepare(self):
        r=self.service.discover(method='PwrgridConMeasure',object_ids=['fixture-grid'],metric_id='metric-fixture')
        self.assertEqual(r['binding_status'],'not_observed');self.assertEqual(r['verified_bindings'],[])
        self.assertFalse(r.get('next_actions'))
    def test_empty_response_does_not_become_verified_binding(self):
        original=self.service.call
        def empty(req,timeout):
            if req['method']=='getDataListBySQL':return original(req,timeout)
            return {'success':True,'body':{'code':200,'result':{'{"sgDevId":"fixture-grid"}':[]}}}
        self.service.call=empty
        job=self.prepare()['job_id'];r=self.service.fetch(job)
        self.assertEqual(r['state'],'succeeded');self.assertEqual(r['data_status'],'empty_unverified')
        self.assertEqual(r['expected_point_count'],3)
        self.assertEqual(r['gaps'][0]['reason'],'empty_measurement_result')
        read=self.service.read(job)
        self.assertEqual(read['data_status'],'empty_unverified');self.assertTrue(read['gaps'])
        self.assertEqual(self.service.discover(method='PwrgridConMeasure',object_ids=['fixture-grid'],metric_id='metric-fixture')['verified_bindings'],[])
    def test_two_data_sources_are_not_arbitrarily_selected(self):
        p=self.prepare();self.service.fetch(p['job_id'])
        p=self.service.prepare('PwrgridConMeasure',['fixture-grid'],'metric-fixture','other-source','2020-12-31T23:59:00+08:00','2021-01-01T00:02:00+08:00');self.service.fetch(p['job_id'])
        r=self.service.discover(method='PwrgridConMeasure',object_ids=['fixture-grid'],metric_id='metric-fixture')
        self.assertEqual(r['binding_status'],'ambiguous');self.assertEqual(len(r['verified_bindings']),2)
        self.assertFalse(r.get('next_actions'))
    def test_tampered_request_and_other_source_evidence_are_not_bindings(self):
        job=self.prepare()['job_id'];self.service.fetch(job)
        for path in (self.service.root/'source-pages'/job).glob('*.json'):
            page=json.loads(path.read_text());page['request']['params']['dataSourceId']='tampered'
            path.write_text(json.dumps(page))
        r=self.service.discover(method='PwrgridConMeasure',object_ids=['fixture-grid'],metric_id='metric-fixture')
        self.assertEqual(r['binding_status'],'scan_incomplete')
        with self.service.engine._db() as db:
            plan=json.loads(db.execute('SELECT plan FROM jobs WHERE id=?',(job,)).fetchone()['plan'])
            plan['source_fingerprint']='other-source'
            db.execute('UPDATE jobs SET plan=? WHERE id=?',(json.dumps(plan),job))
        r=self.service.discover(method='PwrgridConMeasure',object_ids=['fixture-grid'],metric_id='metric-fixture')
        self.assertEqual(r['verified_bindings'],[])
    def test_only_committed_attempts_are_used_as_binding_evidence(self):
        from unittest.mock import patch
        job=self.prepare()['job_id']
        with patch.object(self.service.engine, '_insert', side_effect=RuntimeError('commit failed')):
            self.assertEqual(self.service.fetch(job)['state'], 'failed')
        evidence=self.service.root/'source-pages'/job
        before=list(evidence.glob('*.json'))
        self.assertEqual(len(before),1)
        self.assertEqual(self.service.discover(method='PwrgridConMeasure',object_ids=['fixture-grid'],metric_id='metric-fixture')['verified_bindings'],[])
        self.assertEqual(self.service.fetch(job,retry_failed=True)['state'],'succeeded')
        after=list(evidence.glob('*.json'))
        self.assertGreater(len(after),len(before))
        attempts=self.service.status(job)['recent_attempts']
        failed=next(a for a in attempts if a['state']=='failed')
        self.assertEqual(failed['evidence_id']+'.json',before[0].name)
        committed=[a for a in attempts if a['state']=='committed']
        self.assertTrue(committed)
        self.assertTrue(all(a['evidence_id'] and a['evidence_sha256'] for a in committed))
        self.assertTrue(before[0].is_file())
        bindings=self.service.discover(method='PwrgridConMeasure',object_ids=['fixture-grid'],metric_id='metric-fixture')['verified_bindings']
        self.assertEqual(len(bindings),1)
        import hashlib
        self.assertNotIn(hashlib.sha256(before[0].read_bytes()).hexdigest(), [e['sha256'] for e in bindings[0]['evidence']])

    def test_expired_orphans_are_removed_but_committed_pages_are_preserved(self):
        import os
        from unittest.mock import patch
        job=self.prepare()['job_id'];self.service.fetch(job)
        folder=self.service.root/'source-pages'/job
        committed=list(folder.glob('*.json'))
        orphan=folder/('0-'+'a'*32+'.json');orphan.write_text('{}')
        past=time.time()-8*86400
        for path in [orphan,*committed]:os.utime(path,(past,past))
        self.service._reserve_evidence(job,folder,1)
        self.assertFalse(orphan.exists())
        self.assertTrue(all(path.exists() for path in committed))
        with patch('epri_national_dispatch_bus.measurements.EVIDENCE_JOB_MAX_BYTES',1):
            with self.assertRaisesRegex(ValueError,'storage budget'):
                self.service._reserve_evidence(job,folder,1)
        self.assertTrue(all(path.exists() for path in committed))

    def test_global_quota_protects_committed_and_live_job_evidence(self):
        import fcntl, os
        from unittest.mock import patch
        first=self.prepare()['job_id'];self.service.fetch(first)
        root=self.service.root/'source-pages'
        committed=list((root/first).glob('*.json'))
        second=self.prepare()['job_id']
        folder=root/second;folder.mkdir()
        orphan=folder/('0-'+'b'*32+'.json');orphan.write_text('{}')
        old=time.time()-8*86400;os.utime(orphan,(old,old))
        lock_path=self.service.engine.root/(second+'.lock')
        with lock_path.open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.service._reserve_evidence(first,root/first,1)
            self.assertTrue(orphan.exists())
        self.service._reserve_evidence(first,root/first,1)
        self.assertFalse(orphan.exists())
        self.assertTrue(all(p.exists() for p in committed))
        with patch('epri_national_dispatch_bus.measurements.EVIDENCE_TOTAL_MAX_BYTES',1):
            with self.assertRaisesRegex(ValueError,'Global source evidence'):
                self.service._reserve_evidence(second,folder,1)
        self.assertTrue(all(p.exists() for p in committed))

    def test_concurrent_jobs_cannot_exceed_global_quota(self):
        from unittest.mock import patch
        start='2021-01-01T00:00:00+08:00';end='2021-01-01T00:01:00+08:00'
        def prepare():
            return self.service.prepare('PwrgridConMeasure',['fixture-grid'],'metric-fixture','source-fixture',start,end)['job_id']
        baseline=prepare();self.service.fetch(baseline)
        root=self.service.root/'source-pages'
        size=sum(p.stat().st_size for p in (root/baseline).glob('*.json'))
        first,second=prepare(),prepare()
        barrier=threading.Barrier(2)
        original=self.service.call
        def simultaneous(req,timeout):
            if req['method']!='getDataListBySQL':barrier.wait(timeout=5)
            return original(req,timeout)
        self.service.call=simultaneous
        statuses=[]
        def fetch(job):statuses.append(self.service.fetch(job)['state'])
        with patch('epri_national_dispatch_bus.measurements.EVIDENCE_TOTAL_MAX_BYTES',size*2+100):
            threads=[threading.Thread(target=fetch,args=(job,)) for job in (first,second)]
            for thread in threads:thread.start()
            for thread in threads:thread.join(10)
            self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(sorted(statuses),['failed','succeeded'])
        self.assertLessEqual(sum(p.stat().st_size for p in root.glob('*/*.json')),size*2+100)
        self.assertEqual(len(list((root/baseline).glob('*.json'))),1)

    def test_truncated_evidence_does_not_issue_prepare_action(self):
        from unittest.mock import patch
        job=self.prepare()['job_id'];self.service.fetch(job)
        with patch('epri_national_dispatch_bus.bindings.MAX_PAGES',1):
            r=self.service.discover(method='PwrgridConMeasure',object_ids=['fixture-grid'],metric_id='metric-fixture',
                start_time='2020-12-31T23:59:00+08:00',end_time='2021-01-01T00:02:00+08:00')
        self.assertEqual(r['binding_status'],'scan_incomplete');self.assertFalse(r['next_actions'])
    def test_connection_label_is_rejected_before_source_access(self):
        before=len(self.calls)
        with self.assertRaisesRegex(Exception,'data_source_is_provider_label'):
            self.service.prepare('PwrgridConMeasure',['fixture-grid'],'metric-fixture','national-sg','2021-01-01T00:00:00Z','2021-01-01T01:00:00Z')
        self.assertEqual(len(self.calls),before)
    def test_background_inherits_context_without_sharing_request_counter(self):
        from epri_national_dispatch_bus.operations import SOURCE_CALLS
        marker=contextvars.ContextVar('fixture_trace',default=None);marker.set('trace-fixture');counter=[0];token=SOURCE_CALLS.set(counter)
        original=self.service.call;observed=[]
        def call(req,timeout):
            if req['method']!='getDataListBySQL':
                observed.append((marker.get(),SOURCE_CALLS.get()))
            return original(req,timeout)
        self.service.call=call
        try:
            job=self.prepare()['job_id'];self.service.fetch(job,background=True)
            until=time.monotonic()+3
            while until > time.monotonic():
                current = self.service.status(job)
                if current['state'] == 'succeeded' and not current.get('background_running'):
                    break
                time.sleep(.01)
        finally:SOURCE_CALLS.reset(token)
        self.assertTrue(observed);self.assertEqual(observed[0][0],'trace-fixture');self.assertIsNone(observed[0][1])
        page=json.loads(next((self.service.root/'source-pages'/job).glob('0-*.json')).read_text())
        self.assertEqual(page['correlation']['job_id'],job)

    def test_reserve_evidence_caches_unchanged_dirs_and_cleans_new_orphans(self):
        import os
        first=self.prepare()['job_id'];self.service.fetch(first)
        second=self.prepare()['job_id'];self.service.fetch(second)
        root=self.service.root/'source-pages'
        third=self.prepare()['job_id'];(root/third).mkdir(parents=True,exist_ok=True)
        self.service._reserve_evidence(third,root/third,1)
        with self.service.engine._db() as db:
            rows={r['job']:dict(r) for r in db.execute('SELECT * FROM evidence_dir_stats')}
        self.assertIn(first,rows);self.assertIn(second,rows)
        self.assertEqual(rows[first]['has_uncommitted'],0)
        orphan=(root/first)/('0-'+'c'*32+'.json');orphan.write_text('{}')
        past=time.time()-8*86400;os.utime(orphan,(past,past))
        self.service._reserve_evidence(third,root/third,1)
        self.assertFalse(orphan.exists())

    def test_observed_bindings_hits_shard_cache_and_still_detects_tampering(self):
        from unittest.mock import patch
        import epri_national_dispatch_bus.measurements as meas_mod
        job=self.prepare()['job_id'];self.service.fetch(job)
        with self.service.engine._db() as db:
            cnt=db.execute('SELECT count(*) FROM shard_bindings WHERE job=?',(job,)).fetchone()[0]
        self.assertEqual(cnt,2)
        with patch.object(meas_mod,'normalize_measurements',wraps=meas_mod.normalize_measurements) as norm:
            r=self.service.discover(method='PwrgridConMeasure',object_ids=['fixture-grid'],metric_id='metric-fixture')
        self.assertEqual(r['binding_status'],'unique_observed')
        self.assertEqual(norm.call_count,0)
        for path in (self.service.root/'source-pages'/job).glob('*.json'):
            path.write_text('{"tampered":true}');break
        tampered=self.service.discover(method='PwrgridConMeasure',object_ids=['fixture-grid'],metric_id='metric-fixture')
        self.assertEqual(tampered['binding_status'],'scan_incomplete')

    def test_discover_flags_metric_table_conflict_and_enriches_ambiguous_candidates(self):
        from epri_national_dispatch_bus.operations import NationalBus
        def custom_call(req,timeout):
            if req['method']=='getDataListBySQL':
                sql=req['params'].get('sql','')
                if 'SG_SYS_MEAS_B' in sql:
                    return {'success':True,'body':json.dumps({'code':'200','data':{'count':0,'values':[]}})}
                if 'SG_META_TABLE' in sql:
                    return {'success':True,'body':json.dumps({'code':'200','data':{'count':1,'values':[{'TABLE_NAME_ENG':{'value':'SG_CON_PWRGRID_H1_MEA_2026'}}]}})}
                if 'SG_META_PROPERTY' in sql:
                    return {'success':True,'body':json.dumps({'code':'200','data':{'count':4,'values':[{'PROPERTY_NAME_ENG':{'value':x}} for x in ['ID','MEAS_TYPE','DATASOURCE_ID','CREATE_TIME']]}})}
                mid='declared-metric' if "MEAS_TYPE='declared-metric'" in sql else 'conflict-metric'
                return {'success':True,'body':json.dumps({'code':'200','data':{'count':2,'values':[
                    {'ID':{'value':'fixture-grid'},'MEAS_TYPE':{'value':mid},'DATASOURCE_ID':{'value':'src-a'},'CREATE_TIME':{'value':1781452800000}},
                    {'ID':{'value':'fixture-grid'},'MEAS_TYPE':{'value':mid},'DATASOURCE_ID':{'value':'src-b'},'CREATE_TIME':{'value':1781452800000}},
                ]}})}
            return {'success':True,'body':{'code':200,'result':{json.dumps({'sgDevId':'fixture-grid'}):[]}}}
        bus=NationalBus({'url':'http://fixture','state_path':self.tmp.name+'/custom','source_fingerprint':'fixture-national-v1'},call=custom_call)
        svc=bus.measurements()
        r=svc.discover(method='PwrgridConMeasure',object_ids=['fixture-grid'],metric_id='conflict-metric',
            start_time='2026-06-15T00:00:00+08:00',end_time='2026-06-16T00:00:00+08:00',lookup_source=True)
        self.assertEqual(r['metric_declaration_status'],'not_declared_for_object_type')
        self.assertEqual(r['gaps'][0]['reason'],'metric_not_declared_for_object_type')
        self.assertNotIn('prepare_national_query',r['gaps'][0]['message'])
        self.assertNotIn('suggested_history_table',r['gaps'][0]['scope'])
        self.assertEqual(r['next_actions'],[])
        cat=bus.directory_catalog()
        with cat.db() as db:
            db.execute("INSERT OR REPLACE INTO targets(key,active,staging,page,expected,updated,state,requested,error,page_size) VALUES('dictionary:metrics','g1',NULL,1,4,?, 'completed', 4, NULL, 200)",(time.time(),))
            db.execute("INSERT OR REPLACE INTO records(target,generation,identity,payload) VALUES('dictionary:metrics','g1','m5103',?)",(json.dumps({'object_id':'51032001','name':'含低压分布式口径发受电有功功率','table':'SG_SYS_MEAS_B','attributes':{'MEAS_ID':'51032001','TABLE_NAME_ENG':'SG_DEV_GENERATOR_B','OBJ_ID':'0101','NAME_CHN':'含低压分布式口径发受电有功功率','MEAS_TYPE':'2001'},'source_codes':{'MEAS_ID':'51032001','TABLE_NAME_ENG':'SG_DEV_GENERATOR_B','OBJ_ID':'0101','MEAS_TYPE':'2001'}}),))
            db.execute("INSERT OR REPLACE INTO records(target,generation,identity,payload) VALUES('dictionary:metrics','g1','m5111',?)",(json.dumps({'object_id':'51112001','name':'含低压分布式口径光伏有功功率','table':'SG_SYS_MEAS_B','attributes':{'MEAS_ID':'51112001','TABLE_NAME_ENG':'SG_CON_PWRGRID_B','OBJ_ID':'0101','NAME_CHN':'含低压分布式口径光伏有功功率','MEAS_TYPE':'2001'},'source_codes':{'MEAS_ID':'51112001','TABLE_NAME_ENG':'SG_CON_PWRGRID_B','OBJ_ID':'0101','MEAS_TYPE':'2001'}}),))
            db.execute("INSERT OR REPLACE INTO records(target,generation,identity,payload) VALUES('dictionary:metrics','g1','m1103',?)",(json.dumps({'object_id':'11032001','name':'电网发受有功','table':'SG_SYS_MEAS_B','attributes':{'MEAS_ID':'11032001','TABLE_NAME_ENG':'SG_CON_PWRGRID_B','OBJ_ID':'0101','NAME_CHN':'电网发受有功','MEAS_TYPE':'2001'},'source_codes':{'MEAS_ID':'11032001','TABLE_NAME_ENG':'SG_CON_PWRGRID_B','OBJ_ID':'0101','MEAS_TYPE':'2001'}}),))
            db.execute("INSERT OR REPLACE INTO records(target,generation,identity,payload) VALUES('dictionary:metrics','g1','m2103',?)",(json.dumps({'object_id':'21032001','name':'全口径发受电力','table':'SG_SYS_MEAS_B','attributes':{'MEAS_ID':'21032001','TABLE_NAME_ENG':'SG_CON_PWRGRID_B','OBJ_ID':'0101','NAME_CHN':'全口径发受电力','MEAS_TYPE':'2001'},'source_codes':{'MEAS_ID':'21032001','TABLE_NAME_ENG':'SG_CON_PWRGRID_B','OBJ_ID':'0101','MEAS_TYPE':'2001'}}),))
        bus_calls_before=0
        def no_extra_dir_call(req,timeout):
            nonlocal bus_calls_before
            bus_calls_before+=1
            return custom_call(req,timeout)
        bus.call=no_extra_dir_call
        r_with_alt=svc.discover(method='PwrgridConMeasure',object_ids=['fixture-grid'],metric_id='51032001',
            start_time='2026-06-15T00:00:00+08:00',end_time='2026-06-16T00:00:00+08:00',lookup_source=True)
        self.assertEqual(r_with_alt['metric_declaration_status'],'declared')
        self.assertEqual(r_with_alt['match_basis'],'object_type_match')
        self.assertTrue(r_with_alt['catalog_table_mismatch'])
        self.assertNotIn('same_table_alternatives',r_with_alt)
        alt_ids=[a['MEAS_ID'] for a in svc._same_table_alternatives('PwrgridConMeasure','51032001')]
        self.assertEqual(alt_ids[:2],['21032001','11032001'])
        self.assertEqual(bus_calls_before,0)
        bus.call=custom_call
        svc._metric_def_cache[('PwrgridConMeasure','declared-metric')]=(time.monotonic(),{'reported_count':1,'next_page':None,'rows':[{'MEAS_ID':'declared-metric','NAME_CHN':'Fixture','DESCR':''}]})
        amb=svc.discover(method='PwrgridConMeasure',object_ids=['fixture-grid'],metric_id='declared-metric',
            start_time='2026-06-15T00:00:00+08:00',end_time='2026-06-16T00:00:00+08:00',lookup_source=True)
        self.assertEqual(amb['binding_status'],'ambiguous')
        self.assertEqual(len(amb['candidate_bindings']),2)
        self.assertIn('observed_in_local_rpc',amb['candidate_bindings'][0])
        self.assertEqual([a['tool'] for a in amb['next_actions']],['sample_national_measurement_windows'])
        self.assertEqual(amb['next_actions'][0]['arguments']['data_source_ids'],['src-a','src-b'])
        self.assertEqual(amb['next_actions'][0]['arguments']['windows'],[{'start_time':'2026-06-15T00:00:00+08:00','end_time':'2026-06-15T01:00:00+08:00'}])

    def test_diagnostics_records_execution_mode_fields(self):
        import asyncio
        from data_gateway.diagnostics import Diagnostics
        from data_gateway.instance_context import InstanceContext
        from data_gateway.toolset_runtime import ToolsetRuntime
        from epri_national_dispatch_bus.operations import NationalBus
        root=Path(__file__).resolve().parents[1]
        cfg=Path(self.tmp.name)/'gw.json'
        cfg.write_text(json.dumps({'toolset_sources':[str(p) for p in (root/'providers/epri-national-dispatch-bus/contracts').glob('*.json')],
            'tool_connections':{'epri-national-dispatch-bus':{'url':'http://fixture','token_file':self.tmp.name+'/tok','state_path':self.tmp.name+'/st'}}}))
        Path(self.tmp.name+'/tok').write_text('t')
        ctx=InstanceContext.from_file(cfg)
        bus=NationalBus(ctx.catalog.settings.tool_connections['epri-national-dispatch-bus'],call=self.service.call)
        bus._measurement_service=self.service;ctx._resources['epri-national-dispatch-bus']=bus
        diag=Diagnostics(Path(self.tmp.name)/'diag.jsonl')
        runtime=ToolsetRuntime(ctx)
        with diag.call('prepare_national_measurement_query',{'task_id':'t1','run_id':'r1'}):
            asyncio.run(runtime.call('prepare_national_measurement_query',{
                'method':'PwrgridConMeasure','object_ids':['fixture-grid'],'metric_id':'metric-fixture',
                'data_source_id':'source-fixture','start_time':'2020-12-31T23:59:00+08:00','end_time':'2021-01-01T00:02:00+08:00',
                'wait_seconds':5,'inline_limit':2}))
        rows=[json.loads(l) for l in (Path(self.tmp.name)/'diag.jsonl').read_text().splitlines()]
        exec_row=next(r for r in rows if r.get('stage')=='tool.execute' and r.get('event')=='finished')
        self.assertEqual(exec_row.get('wait_seconds'),5)
        self.assertEqual(exec_row.get('inline_limit'),2)

class DeclarationTests(unittest.TestCase):
    def test_self_description_shared_and_business_workflow_visible(self):
        root=Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus'
        desc=json.loads((root/'src/epri_national_dispatch_bus/self_description.json').read_text())
        for p in (root/'contracts').glob('*.json'):
            self.assertEqual(json.loads(p.read_text())['metadata']['self_description'],desc)
        text=json.dumps(desc,ensure_ascii=False)
        for term in ['query_national_model_records','search_national_directory','discover_national_measurements','data_source_id','national-sg','空结果']:
            self.assertIn(term,text)
        c=json.loads((root/'contracts/national_measurement_data.json').read_text())
        prepare=next(t for t in c['tools'] if t['name']=='prepare_national_measurement_query')
        for key in ('object_ids','metric_id','data_source_id'):
            self.assertTrue(prepare['input_schema']['properties'][key].get('description'))

class ClientContractTests(unittest.TestCase):
    def test_client_discovery_schema_next_actions_and_empty_gap(self):
        import asyncio
        import tempfile
        from data_gateway.instance_context import InstanceContext
        from data_gateway.toolset_runtime import ToolsetRuntime
        from data_gateway.registered_contracts import RegisteredContracts
        root=Path(__file__).resolve().parents[1]
        fixture=GuidanceTests();fixture.setUp()
        try:
            seed=fixture.prepare()['job_id'];fixture.service.fetch(seed)
            with tempfile.TemporaryDirectory() as tmp:
                config=Path(tmp)/'gateway.json';config.write_text(json.dumps({'toolset_sources':[str(p) for p in (root/'providers/epri-national-dispatch-bus/contracts').glob('*.json')],
                  'tool_connections':{'epri-national-dispatch-bus':{'url':'http://fixture','token_file':str(Path(tmp)/'token'),'state_path':str(Path(tmp)/'state')}}}))
                context=InstanceContext.from_file(config)
                from epri_national_dispatch_bus.operations import NationalBus
                bus=NationalBus(context.catalog.settings.tool_connections['epri-national-dispatch-bus'],call=fixture.service.call)
                bus._measurement_service=fixture.service;context._resources['epri-national-dispatch-bus']=bus
                runtime=ToolsetRuntime(context)
                catalog=RegisteredContracts(runtime,[]).discover()
                self.assertIn('business_step_3',catalog['providers'][0]['self_description']['runtime_rules'])
                schema=runtime.tools['discover_national_measurements'].definition.input_schema
                self.assertIn('metric_id',schema['properties'])
                async def run():
                    reply=await runtime.call('discover_national_measurements',{'method':'PwrgridConMeasure','object_ids':['fixture-grid'],'metric_id':'metric-fixture','start_time':'2020-12-31T23:59:00+08:00','end_time':'2021-01-01T00:02:00+08:00'})
                    data=reply.structuredContent;self.assertEqual(data['provenance']['next_action_scope'],'published')
                    next_call=data['provenance']['next_actions'][0]
                    self.assertEqual(next_call['tool'],'prepare_national_measurement_query')
                    self.assertEqual(next_call['arguments']['wait_seconds'],15)
                    self.assertEqual(next_call['arguments']['inline_limit'],20)
                    self.assertTrue(next_call['arguments']['background_if_incomplete'])
                    one_step=(await runtime.call(next_call['tool'],next_call['arguments'])).structuredContent
                    self.assertEqual(one_step['status'],'ok')
                    self.assertEqual(one_step['data']['state'],'succeeded')
                    self.assertEqual(len(one_step['data']['points']),3)
                    self.assertEqual(one_step['data']['aggregates'][0]['count'],3)
                    original=fixture.service.call
                    def empty(req,timeout):
                        if req['method']=='getDataListBySQL':return original(req,timeout)
                        return {'success':True,'body':{'code':200,'result':{'{"sgDevId":"fixture-grid"}':[]}}}
                    fixture.service.call=empty
                    prepared=(await runtime.call('prepare_national_measurement_query',{'method':'PwrgridConMeasure','object_ids':['fixture-grid'],'metric_id':'metric-fixture','data_source_id':'source-fixture','start_time':'2020-12-31T23:59:00+08:00','end_time':'2021-01-01T00:02:00+08:00'})).structuredContent
                    self.assertEqual(prepared['provenance']['next_actions'][0]['tool'],'fetch_national_measurements')
                    job=prepared['data']['job_id']
                    finished=(await runtime.call('fetch_national_measurements',{'job_id':job})).structuredContent
                    self.assertEqual(finished['status'],'partial');self.assertEqual(finished['gaps'][0]['reason'],'empty_measurement_result')
                    read=(await runtime.call('read_national_measurements',{'job_id':job})).structuredContent
                    self.assertEqual(read['status'],'partial');self.assertEqual(read['data']['point_count'],0)
                asyncio.run(run())
        finally:fixture.doCleanups()
    def test_background_diagnostics_persist_job_and_request(self):
        from data_gateway.diagnostics import Diagnostics
        from epri_national_dispatch_bus.operations import NationalBus
        fixture=GuidanceTests();fixture.setUp()
        try:
            config={'url':'http://fixture','state_path':str(Path(fixture.tmp.name)/'bus'),'source_fingerprint':'fixture-national-v1'}
            bus=NationalBus(config,call=fixture.service.call);service=bus.measurements()
            sink=Diagnostics(Path(fixture.tmp.name)/'calls.jsonl')
            with sink.call('fetch_national_measurements',{'task_id':'work_fixture','run_id':'attempt_fixture'}) as caller:
                p=service.prepare('PwrgridConMeasure',['fixture-grid'],'metric-fixture','source-fixture','2020-12-31T23:59:00+08:00','2021-01-01T00:02:00+08:00')
                job=p['job_id'];service.fetch(job,background=True)
            until=time.monotonic()+3
            while time.monotonic()<until and service.status(job)['background_running']:time.sleep(.01)
            rows=[json.loads(l) for l in (Path(fixture.tmp.name)/'calls.jsonl').read_text().splitlines()]
            spans=[r for r in rows if r.get('stage')=='source.read' and r.get('job_id')==job]
            self.assertTrue(spans);self.assertTrue(all(r['request_id']==caller['request_id'] for r in spans))
            page=json.loads(next((service.root/'source-pages'/job).glob('0-*.json')).read_text())
            self.assertEqual(page['correlation']['request_id'],caller['request_id'])
            self.assertEqual(page['correlation']['job_id'],job)
        finally:fixture.doCleanups()

    def test_batch_discovery_multi_source_sample_and_hourly_summary_via_runtime(self):
        import asyncio
        from data_gateway.instance_context import InstanceContext
        from data_gateway.toolset_runtime import ToolsetRuntime
        from epri_national_dispatch_bus.operations import NationalBus
        fixture=GuidanceTests();fixture.setUp()
        try:
            tmp_dir=Path(fixture.tmp.name)
            root=Path(__file__).resolve().parents[1]
            model_calls=[]
            def custom_call(req,timeout):
                method=req['method'];params=req['params']
                if method=='getDataList':
                    model_calls.append(params.get('tableName'))
                    return {'success':True,'body':json.dumps({'code':'200','data':{'count':1,'values':[{'ID':{'code':'0101340000','value':'0101340000'},'NAME':{'value':'江苏电网'}}]}})}
                if method=='getDataListBySQL':
                    sql=params.get('sql','')
                    if 'SG_META_TABLE' in sql:
                        return {'success':True,'body':json.dumps({'code':'200','data':{'count':1,'values':[{'TABLE_NAME_ENG':{'value':'SG_CON_PWRGRID_H1_MEA_2026'}}]}})}
                    if 'SG_META_PROPERTY' in sql:
                        return {'success':True,'body':json.dumps({'code':'200','data':{'count':4,'values':[{'PROPERTY_NAME_ENG':{'value':x}} for x in ['ID','MEAS_TYPE','DATASOURCE_ID','CREATE_TIME']]}})}
                    if 'SG_SYS_MEAS_B' in sql:
                        if "'unconfigured'" in sql or 'conflict-metric' in sql:
                            return {'success':True,'body':json.dumps({'code':'200','data':{'count':0,'values':[]}})}
                        return {'success':True,'body':json.dumps({'code':'200','data':{'count':2,'values':[
                            {'MEAS_ID':{'value':'11032001'},'NAME_CHN':{'value':'省网负荷'},'DESCR':{'value':''}},
                            {'MEAS_ID':{'value':'16012001'},'NAME_CHN':{'value':'风电出力'},'DESCR':{'value':''}},
                        ]}})}
                    all_rows=[
                        {'ID':{'value':'0101340000'},'MEAS_TYPE':{'value':'11032001'},'DATASOURCE_ID':{'value':'src-a'},'CREATE_TIME':{'value':1781452800000}},
                        {'ID':{'value':'0101340000'},'MEAS_TYPE':{'value':'11032001'},'DATASOURCE_ID':{'value':'src-b'},'CREATE_TIME':{'value':1781452800000}},
                        {'ID':{'value':'0101340000'},'MEAS_TYPE':{'value':'16012001'},'DATASOURCE_ID':{'value':'src-a'},'CREATE_TIME':{'value':1781452800000}},
                    ]
                    matched=[row for row in all_rows if f"'{row['MEAS_TYPE']['value']}'" in sql]
                    return {'success':True,'body':json.dumps({'code':'200','data':{'count':len(matched),'values':matched}})}
                p=params;ds=p.get('dataSourceId')
                rows=[]
                if ds!='src-b':
                    for idx,stamp in enumerate(range(p['startTime'],p['endTime']+1,p['timeSpace']*60000)):
                        rows.append({'time':stamp,'value':10+idx,'isNull':1,'collectTime':'2026-06-15 00:00:00'})
                return {'success':True,'body':{'code':200,'result':{json.dumps({'sgDevId':'0101340000'}):rows}}}

            defaults=json.loads((root/'config/providers/epri-national-dispatch-bus.example.json').read_text())['tool_connections']['epri-national-dispatch-bus']['metric_defaults']
            cfg=tmp_dir/'gw-batch.json'
            (tmp_dir/'tok').write_text('t')
            cfg.write_text(json.dumps({
                'toolset_sources':[str(p) for p in (root/'providers/epri-national-dispatch-bus/contracts').glob('*.json')],
                'tool_connections':{'epri-national-dispatch-bus':{'url':'http://fixture','token_file':str(tmp_dir/'tok'),'state_path':str(tmp_dir/'st-batch'),'metric_defaults':defaults}},
            }))
            ctx=InstanceContext.from_file(cfg)
            bus=NationalBus(ctx.catalog.settings.tool_connections['epri-national-dispatch-bus'],call=custom_call)
            ctx._resources['epri-national-dispatch-bus']=bus
            runtime=ToolsetRuntime(ctx)

            async def run():
                bus_resp=(await runtime.call('discover_national_bus',{
                    'business_goals':['省网负荷','风电'],
                    'object_type':'电网','object_name':'江苏电网',
                    'start_time':'2026-06-15T00:00:00+08:00','end_time':'2026-06-15T02:00:00+08:00',
                })).structuredContent
                self.assertEqual(len(model_calls),1)
                self.assertEqual(bus_resp['data']['business_resolution_summary'],{'total':2,'ready_for_binding_lookup':2,'unresolved':0})
                self.assertEqual(len(bus_resp['data']['business_resolutions']),2)
                actions=bus_resp['provenance']['next_actions']
                self.assertEqual(len(actions),1)
                self.assertEqual(actions[0]['tool'],'discover_national_measurements')
                self.assertEqual(actions[0]['arguments']['metric_ids'],['11032001','16012001'])

                batch_ids=(await runtime.call('discover_national_measurements',{
                    'method':'PwrgridConMeasure','object_ids':['0101340000'],
                    'metric_ids':['11032001','conflict-metric'],
                    'start_time':'2026-06-15T00:00:00+08:00','end_time':'2026-06-15T02:00:00+08:00',
                    'lookup_source':True,
                })).structuredContent
                self.assertEqual(batch_ids['data']['batch_summary']['ambiguous'],1)
                self.assertEqual(batch_ids['data']['batch_summary']['not_declared'],1)

                batch_bm=(await runtime.call('discover_national_measurements',{
                    'method':'PwrgridConMeasure','object_ids':['0101340000'],
                    'business_metrics':['风电','不存在的指标'],
                    'start_time':'2026-06-15T00:00:00+08:00','end_time':'2026-06-15T02:00:00+08:00',
                    'lookup_source':True,
                })).structuredContent
                self.assertEqual(batch_bm['data']['batch_summary']['ready_for_prepare'],1)
                self.assertEqual(batch_bm['data']['batch_summary']['unconfigured'],1)

                self.assertTrue(runtime.tools['prepare_national_measurement_query'].annotations.readOnlyHint)
                self.assertTrue(runtime.tools['sample_national_measurement_windows'].annotations.readOnlyHint)
                self.assertTrue(runtime.tools['analyze_national_measurement_series'].annotations.readOnlyHint)
                self.assertTrue(runtime.tools['analyze_national_measurement_series'].annotations.idempotentHint)

                sampled=(await runtime.call('sample_national_measurement_windows',{
                    'method':'PwrgridConMeasure','object_id':'0101340000','metric_id':'11032001',
                    'data_source_ids':['src-a','src-b'],
                    'windows':[{'start_time':'2026-06-15T00:00:00+08:00','end_time':'2026-06-15T01:00:00+08:00'}],
                })).structuredContent
                by_ds={item['data_source_id']:item for item in sampled['data']['by_data_source']}
                self.assertTrue(by_ds['src-a']['non_empty'])
                self.assertEqual(by_ds['src-a']['total_points'],60)
                self.assertEqual(by_ds['src-a']['windows'][0]['result']['points'],[])
                self.assertTrue(by_ds['src-a']['windows'][0]['result']['points_omitted'])
                self.assertTrue(by_ds['src-a']['aggregates'][0])
                self.assertFalse(by_ds['src-b']['non_empty'])
                self.assertEqual(by_ds['src-b']['total_points'],0)

                sampled_with_pts=(await runtime.call('sample_national_measurement_windows',{
                    'method':'PwrgridConMeasure','object_id':'0101340000','metric_id':'11032001',
                    'data_source_id':'src-a','points_limit':3,
                    'windows':[{'start_time':'2026-06-15T00:00:00+08:00','end_time':'2026-06-15T01:00:00+08:00'}],
                })).structuredContent
                self.assertEqual(len(sampled_with_pts['data']['windows'][0]['result']['points']),3)

                bad_sample=(await runtime.call('sample_national_measurement_windows',{
                    'method':'PwrgridConMeasure','object_id':'0101340000','metric_id':'11032001',
                    'data_source_id':'src-a','data_source_ids':['src-a','src-b'],
                    'windows':[{'start_time':'2026-06-15T00:00:00+08:00','end_time':'2026-06-15T01:00:00+08:00'}],
                })).structuredContent
                self.assertEqual(bad_sample['status'],'error')
                self.assertEqual(bad_sample['gaps'][0]['scope']['detail'],'Provide either data_source_id or data_source_ids')

                one_step_compact=(await runtime.call('prepare_national_measurement_query',{
                    'method':'PwrgridConMeasure','object_ids':['0101340000'],'metric_id':'16012001',
                    'data_source_id':'src-a',
                    'start_time':'2026-06-15T00:00:00+08:00','end_time':'2026-06-15T02:00:00+08:00',
                    'wait_seconds':15,'inline_limit':20,
                })).structuredContent
                self.assertEqual(one_step_compact['data']['state'],'succeeded')
                self.assertNotIn('hourly_summary',one_step_compact['data'])

                get_hourly=(await runtime.call('get_national_measurement_query',{
                    'job_id':one_step_compact['data']['job_id'],'include_hourly_summary':True,
                })).structuredContent
                self.assertEqual(get_hourly['data']['hourly_summary_scope'],'arithmetic_stats_of_valid_samples_per_china_hour; empty_hours_omitted; unit=MW (grid_industry_default)')
                self.assertEqual(len(get_hourly['data']['hourly_summary'][0]['hours']),2)

                one_step=(await runtime.call('prepare_national_measurement_query',{
                    'method':'PwrgridConMeasure','object_ids':['0101340000'],'metric_id':'16012001',
                    'data_source_id':'src-a',
                    'start_time':'2026-06-15T00:00:00+08:00','end_time':'2026-06-15T02:00:00+08:00',
                    'wait_seconds':15,'inline_limit':20,'include_hourly_summary':True,
                })).structuredContent
                self.assertEqual(one_step['data']['state'],'succeeded')
                self.assertEqual(one_step['data']['hourly_summary_scope'],'arithmetic_stats_of_valid_samples_per_china_hour; empty_hours_omitted; unit=MW (grid_industry_default)')
                hours=one_step['data']['hourly_summary'][0]['hours']
                self.assertEqual(len(hours),2)
                self.assertEqual(hours[0]['hour_start'],'2026-06-15T00:00:00+08:00')
                self.assertEqual(hours[0]['valid_count'],60)
                self.assertEqual(hours[0]['expected_count'],60)
                self.assertTrue(hours[0]['sample_coverage_complete'])
                self.assertEqual(hours[0]['min'],'10')
                self.assertEqual(hours[0]['max'],'69')
                self.assertEqual(hours[0]['mean'],'39.5')

                load_step=(await runtime.call('prepare_national_measurement_query',{
                    'method':'PwrgridConMeasure','object_ids':['0101340000'],'metric_id':'11032001',
                    'data_source_id':'src-a',
                    'start_time':'2026-06-15T00:00:00+08:00','end_time':'2026-06-15T02:00:00+08:00',
                    'wait_seconds':15,
                })).structuredContent
                aligned=(await runtime.call('analyze_national_measurement_series',{
                    'inputs':[{'alias':'wind','job_id':one_step['data']['job_id']},{'alias':'load','job_id':load_step['data']['job_id']}],
                    'expressions':[
                        {'name':'total_mw','op':'sum','terms':['wind','load']},
                        {'name':'ratio_pct','op':'ratio','numerator':'wind','denominator':'load','scale':100},
                    ],
                })).structuredContent
                self.assertEqual(aligned['status'],'ok')
                self.assertEqual(aligned['provenance']['source_requests'],0)
                self.assertEqual(aligned['data']['results'][0]['aligned_valid_count'],120)
                self.assertEqual(aligned['data']['results'][1]['max'],'100')

                bad_align=(await runtime.call('analyze_national_measurement_series',{
                    'inputs':[{'alias':'wind','job_id':one_step['data']['job_id']}],
                    'expressions':[{'name':'bad','op':'bogus','terms':['wind']}],
                })).structuredContent
                self.assertEqual(bad_align['status'],'error')
                self.assertIn('inputs',bad_align['gaps'][0]['scope']['expected_format'])

                mismatch=(await runtime.call('prepare_national_measurement_query',{
                    'method':'GeneratorDevMeasure','object_ids':['0101340000'],'metric_id':'51032001',
                    'data_source_id':'src-a',
                    'start_time':'2026-06-15T00:00:00+08:00','end_time':'2026-06-15T01:00:00+08:00',
                    'wait_seconds':15,
                })).structuredContent
                self.assertEqual(mismatch['status'],'error')
                self.assertEqual(mismatch['gaps'][0]['reason'],'object_id_method_mismatch')
                self.assertEqual(mismatch['provenance']['source_requests'],0)

            asyncio.run(run())
        finally:fixture.doCleanups()
