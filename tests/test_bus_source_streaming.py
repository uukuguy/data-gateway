"""Explicit source-chunk aggregation using the existing synthetic Dubbo fixture."""
import unittest
from unittest.mock import patch
import test_bus_investigation as fixture

class SourceStreamingTests(unittest.TestCase):
    setUp=fixture.InvestigationTests.setUp
    prepare=fixture.InvestigationTests.prepare
    options={'group_map':{'A':'region'},'mapping_evidence':'explicit fixture','bucket_seconds':3600}

    def plan(self,refs=None,**kw):
        return self.service.prepare_measurement_aggregation(options=self.options,query_refs=refs or [self.prepare()],**kw)['data']['plan_ref']
    def job(self):return self.service.start_measurement_analysis(self.plan())['data']['job_ref']

    def test_prepare_is_offline_and_advances_fetch_one_chunk_at_a_time(self):
        plan=self.plan();self.assertEqual(self.transport.calls,0)
        job=self.service.start_measurement_analysis(plan)['data']['job_ref']
        first=self.service.advance_measurement_analysis(job)['data']
        self.assertEqual((first['next_step'],self.transport.calls),(1,1))
        from epri_service_bus.investigation import Investigation
        final=Investigation(self.host).advance_measurement_analysis(job)['data']
        self.assertEqual((final['state'],final['processed_rows'],self.transport.calls),('succeeded',5,2))
        rows=self.service.read_measurement_result(final['outputs']['aggregate'])['data']['rows']
        self.assertEqual((rows[0]['sum'],rows[0]['count']),(6,5))
        self.assertEqual(final['source_access']['attempted_requests'],2)
        self.assertEqual(len(final['source_pages']),2)
        self.service.advance_measurement_analysis(job);self.assertEqual(self.transport.calls,2)

    def test_preflight_rejects_overlap_and_budgets_without_source(self):
        q=self.prepare()
        for refs,args in [([q,q],{}),([q],{'max_source_requests':1}),([q],{'max_total_rows':4})]:
            with self.subTest(args=args),self.assertRaises(ValueError):self.plan(refs,**args)
        self.assertEqual(self.transport.calls,0)

    def test_failure_and_cancel_never_retry_source(self):
        job=self.job();self.transport.fail=True
        failed=self.service.advance_measurement_analysis(job)['data'];self.assertEqual(failed['state'],'failed')
        self.service.advance_measurement_analysis(job);self.assertEqual(self.transport.calls,1)
        self.transport.fail=False;job=self.job();self.service.cancel_measurement_analysis(job)
        self.service.advance_measurement_analysis(job);self.assertEqual(self.transport.calls,1)

    def test_unknown_source_outcome_is_not_reissued_after_interruption(self):
        job=self.job();self.service.store.update_job(job,state='running',source_inflight=0)
        with patch('data_gateway.analysis_store._alive',return_value=False):self.service.store.get_job(job)
        final=self.service.advance_measurement_analysis(job)['data']
        self.assertEqual(final['state'],'failed');self.assertIn('uncertain',final['error']['message'])
        self.assertEqual(self.transport.calls,0)

    def test_saved_source_page_reused_after_checkpoint_commit_failure(self):
        job=self.job();update=self.service.store.update_job
        def fail(ref,**changes):
            if 'aggregation_checkpoint' in changes:raise OSError('fixture disk interruption')
            return update(ref,**changes)
        with patch.object(self.service.store,'update_job',side_effect=fail):
            with self.assertRaises(OSError):self.service.advance_measurement_analysis(job)
        self.assertEqual(self.transport.calls,1)
        with patch('data_gateway.analysis_store._alive',return_value=False):self.service.store.get_job(job)
        self.service.advance_measurement_analysis(job)
        self.assertEqual(self.transport.calls,1)
        final=self.service.advance_measurement_analysis(job)['data']
        self.assertEqual(final['processed_rows'],5);self.assertEqual(self.transport.calls,2)

    def test_source_budget_deadline_forwarded_to_every_fetch(self):
        job=self.job();fetch=self.service.fetch_measurements
        with patch.object(self.service,'fetch_measurements',wraps=fetch) as observed:
            self.service.advance_measurement_analysis(job,max_steps=2)
        self.assertEqual(len(observed.call_args_list),2)
        deadlines=[call.kwargs['deadline'] for call in observed.call_args_list]
        self.assertEqual(deadlines[0],deadlines[1])

    def test_empty_source_finishes_without_claiming_samples_exist(self):
        import json
        self.transport.invoke=lambda service,method,payload,timeout=None:json.dumps({'code':200,'result':{json.dumps(obj):[] for obj in payload['ids']}}).encode()+b'\ndubbo>'
        job=self.job();final=self.service.advance_measurement_analysis(job,max_steps=2)['data']
        self.assertEqual(final['state'],'succeeded');self.assertEqual(final['processed_rows'],0)
        data=self.service.read_measurement_result(final['outputs']['aggregate'])['data']
        self.assertEqual(data['rows'],[])

    def test_unit_unknown_and_mixed_input_branches_rejected_offline(self):
        query=self.service.prepare_measurement_query(fixture.SERVICE,fixture.METHOD,self.request)['data']['query_ref']
        with self.assertRaises(ValueError):self.plan([query])
        with self.assertRaises(ValueError):self.service.prepare_measurement_aggregation([],self.options,query_refs=[self.prepare()])
        self.assertEqual(self.transport.calls,0)

    def test_truncated_source_stops_and_preserves_page_evidence(self):
        import json
        original=self.transport.invoke
        def overflow(service,method,payload,timeout=None):
            raw=original(service,method,payload,timeout)
            packet=json.loads(raw.split(b'\ndubbo>')[0])
            for records in packet['result'].values():records.extend(records[:1])
            return json.dumps(packet).encode()+b'\ndubbo>'
        self.transport.invoke=overflow
        job=self.job();final=self.service.advance_measurement_analysis(job)['data']
        self.assertEqual(final['state'],'failed');self.assertEqual(final['next_step'],0)
        self.assertIn('source_page_ref',final)
        self.service.advance_measurement_analysis(job);self.assertEqual(self.transport.calls,1)

    def test_interruption_after_last_cursor_commit_can_finalize_without_refetch(self):
        job=self.job();self.service.advance_measurement_analysis(job)
        save=self.service._saved
        def fail(kind,data,parents=()):
            if kind=='analysis':raise OSError('fixture final output interrupted')
            return save(kind,data,parents)
        with patch.object(self.service,'_saved',side_effect=fail):
            with self.assertRaises(OSError):self.service.advance_measurement_analysis(job)
        self.assertEqual(self.transport.calls,2)
        with patch('data_gateway.analysis_store._alive',return_value=False):self.service.store.get_job(job)
        final=self.service.advance_measurement_analysis(job)['data']
        self.assertEqual(final['state'],'succeeded');self.assertEqual(self.transport.calls,2)

    def test_expired_batch_deadline_prevents_discovery_and_source_request(self):
        import time
        from epri_service_bus.measurement_batch import query_batch
        with patch.object(self.transport,'discover',wraps=self.transport.discover) as discovery:
            packet=query_batch(self.service.native,fixture.SERVICE,fixture.METHOD,self.request,deadline=time.monotonic()-1)
        self.assertEqual(packet['provenance']['source_access']['attempted_requests'],0)
        self.assertEqual(packet['data']['next_offset'],0)
        discovery.assert_not_called();self.assertEqual(self.transport.calls,0)

    def test_large_source_plan_never_builds_cumulative_raw_dataset(self):
        from datetime import datetime,timedelta,timezone
        self.service.native.limits.max_output_points=5000
        self.service.native.limits.max_scan_points=5000
        self.options={**self.options,'bucket_seconds':86400}
        start=datetime(2026,1,1,tzinfo=timezone.utc);queries=[]
        for index in range(2):
            request={**self.request,'startTime':(start+timedelta(minutes=index*30000)).isoformat(),
                     'endTime':(start+timedelta(minutes=(index+1)*30000)).isoformat()}
            queries.append(self.service.prepare_measurement_query(fixture.SERVICE,fixture.METHOD,request,unit='MW',unit_evidence='synthetic fixture')['data']['query_ref'])
        plan=self.plan(queries,max_total_rows=60000,max_source_requests=12)
        job=self.service.start_measurement_analysis(plan)['data']['job_ref']
        sizes=[];save=self.service._saved
        def measured(kind,data,parents=()):
            if kind=='dataset':sizes.append(len(data['rows']))
            return save(kind,data,parents)
        with patch.object(self.service,'_saved',side_effect=measured):
            for _ in range(3):final=self.service.advance_measurement_analysis(job,max_steps=4)['data']
        self.assertEqual(final['state'],'succeeded');self.assertEqual(final['processed_rows'],60000)
        self.assertEqual((len(sizes),max(sizes),self.transport.calls),(12,5000,12))
        rows=self.service.read_measurement_result(final['outputs']['aggregate'],limit=500)['data']['rows']
        self.assertEqual(sum(row['count'] for row in rows),60000)
        self.assertEqual(sum(row['sum'] for row in rows),12*4999*5000/2)

    def test_crash_before_source_page_save_stops_without_reissuing(self):
        job=self.job();save=self.service._saved
        def fail(kind,data,parents=()):
            if kind=='dataset':raise OSError('fixture source page could not be saved')
            return save(kind,data,parents)
        with patch.object(self.service,'_saved',side_effect=fail):
            with self.assertRaises(OSError):self.service.advance_measurement_analysis(job)
        self.assertEqual(self.transport.calls,1)
        with patch('data_gateway.analysis_store._alive',return_value=False):self.service.store.get_job(job)
        final=self.service.advance_measurement_analysis(job)['data']
        self.assertEqual(final['state'],'failed');self.assertEqual(self.transport.calls,1)

if __name__=='__main__':unittest.main()
