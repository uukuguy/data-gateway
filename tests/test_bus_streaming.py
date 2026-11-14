import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from data_gateway.instance_context import InstanceContext
from epri_service_bus.investigation import Investigation
from test_bus_server_computations import data

class StreamingTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        p=patch.dict(os.environ,{'DATA_GATEWAY_STATE_DIR':tmp.name});p.start();self.addCleanup(p.stop)
        cfg=Path(tmp.name)/'gateway.json';cfg.write_text('{"measurement":{"mode":"disabled"},"limits":{"cache_path":null}}')
        self.host=InstanceContext.from_file(cfg);self.service=Investigation(self.host)
        self.opts={'group_map':{'a':'region'},'mapping_evidence':'explicit','bucket_seconds':86400}
    def ref(self,values,start):
        d=data(values,start=start);d['metadata']['source_fingerprint']=self.service.source_fingerprint
        return self.service.store.put('dataset',d)
    def plan(self,refs):return self.service.prepare_measurement_aggregation(refs,self.opts)['data']['plan_ref']
    def test_resume_merge_and_terminal_reuse(self):
        refs=[self.ref([0,6],'2026-01-01T00:00:00+00:00'),self.ref([3,None],'2026-01-01T00:02:00+00:00')]
        job=self.service.start_measurement_analysis(self.plan(refs))['data']['job_ref']
        first=self.service.advance_measurement_analysis(job)['data'];self.assertEqual(first['next_step'],1)
        restarted=Investigation(self.host)
        final=restarted.advance_measurement_analysis(job)['data'];self.assertEqual(final['state'],'succeeded')
        result=restarted.read_measurement_result(final['outputs']['aggregate'])['data']['rows'][0]
        self.assertEqual((result['count'],result['sum'],result['mean'],result['object_count']),(3,9,3,1))
        self.assertEqual(result['invalid_count'],1)
        self.assertEqual(result['max_time'],'2026-01-01T00:01:00+00:00')
        self.assertEqual(result['min_time'],'2026-01-01T00:00:00+00:00')
        self.assertEqual(result['max_object_id'],'a')
        self.assertEqual(restarted.advance_measurement_analysis(job)['data']['outputs'],final['outputs'])
    def test_local_midnight_alignment_matches_direct_across_pages(self):
        self.opts['bucket_origin']='2020-06-01T00:00:00+08:00'
        refs=[self.ref([1],'2020-06-30T23:59:00+08:00'),self.ref([2],'2020-07-01T00:00:00+08:00')]
        job=self.service.start_measurement_analysis(self.plan(refs))['data']['job_ref']
        final=self.service.advance_measurement_analysis(job,max_steps=2)['data']
        self.assertEqual(final['state'],'succeeded',final.get('error'))
        rows=self.service.read_measurement_result(final['outputs']['aggregate'])['data']['rows']
        self.assertEqual([row['count'] for row in rows],[1,1])
        self.assertEqual(rows[1]['time'],'2020-06-30T16:00:00+00:00')
    def test_overlap_and_mixed_plan_rejected(self):
        r=self.ref([1,2],'2026-01-01T00:00:00+00:00')
        with self.assertRaises(ValueError):self.plan([r,r])
        r2=self.ref([3,4],'2026-01-01T00:01:00+00:00')
        with self.assertRaises(ValueError):self.plan([r,r2])
    def test_cancel_and_budget(self):
        r=self.ref([1,2],'2026-01-01T00:00:00+00:00')
        with self.assertRaises(ValueError):self.service.prepare_measurement_aggregation([r],self.opts,max_total_rows=1)
        job=self.service.start_measurement_analysis(self.plan([r]))['data']['job_ref']
        self.service.cancel_measurement_analysis(job)
        self.assertEqual(self.service.advance_measurement_analysis(job)['data']['state'],'cancelled')
    def test_interrupted_checkpoint_resumes_and_cancel_stops_remaining_input(self):
        refs=[self.ref([1],'2026-01-01T00:00:00+00:00'),self.ref([2],'2026-01-01T00:01:00+00:00')]
        job=self.service.start_measurement_analysis(self.plan(refs))['data']['job_ref']
        first=self.service.advance_measurement_analysis(job)['data']
        self.service.store.update_job(job,state='running')
        with patch('data_gateway.analysis_store._alive',return_value=False):
            self.assertEqual(self.service.store.get_job(job)['state'],'interrupted')
        result=Investigation(self.host).advance_measurement_analysis(job)['data']
        rows=self.service.read_measurement_result(result['outputs']['aggregate'])['data']['rows']
        self.assertEqual(rows[0]['sum'],3)
        second=self.service.start_measurement_analysis(self.plan(refs))['data']['job_ref']
        saved=self.service.advance_measurement_analysis(second)['data']
        self.service.cancel_measurement_analysis(second)
        after=self.service.advance_measurement_analysis(second)['data']
        self.assertEqual(after['next_step'],saved['next_step'])
        self.assertNotIn('aggregate',after['outputs'])

    def test_interruption_before_cursor_commit_replays_without_double_count(self):
        refs=[self.ref([1,2],'2026-01-01T00:00:00+00:00'),self.ref([3,4],'2026-01-01T00:02:00+00:00')]
        job=self.service.start_measurement_analysis(self.plan(refs))['data']['job_ref']
        # First chunk is committed; fail the next cursor update after its new
        # immutable checkpoint was written, as if the worker lost its disk.
        self.service.advance_measurement_analysis(job)
        update=self.service.store.update_job
        def fail_commit(ref,**changes):
            if 'aggregation_checkpoint' in changes:raise OSError('injected checkpoint commit failure')
            return update(ref,**changes)
        with patch.object(self.service.store,'update_job',side_effect=fail_commit):
            with self.assertRaises(OSError):self.service.advance_measurement_analysis(job)
        with patch('data_gateway.analysis_store._alive',return_value=False):
            self.assertEqual(self.service.store.get_job(job)['state'],'interrupted')
        restarted=Investigation(self.host)
        final=restarted.advance_measurement_analysis(job)['data']
        self.assertEqual(final['state'],'succeeded')
        rows=restarted.read_measurement_result(final['outputs']['aggregate'])['data']['rows']
        self.assertEqual((rows[0]['sum'],rows[0]['count']),(10,4))
        self.assertEqual(final['processed_rows'],4)

    def test_partitioning_and_advance_batch_size_preserve_statistics(self):
        from datetime import datetime,timedelta
        base=datetime.fromisoformat('2026-01-01T00:00:00+00:00')
        values=[0,None,-3,8,0,4,None,7]
        results=[]
        for cuts,batch in [([8],1),([1,2,3,2],4),([2,2,2,2],1)]:
            refs=[];offset=0
            for width in cuts:
                refs.append(self.ref(values[offset:offset+width],(base+timedelta(minutes=offset)).isoformat()))
                offset+=width
            job=self.service.start_measurement_analysis(self.plan(refs))['data']['job_ref']
            while True:
                status=self.service.advance_measurement_analysis(job,max_steps=batch)['data']
                if status['state']=='succeeded':break
                self.assertEqual(status['state'],'queued')
            rows=self.service.read_measurement_result(status['outputs']['aggregate'])['data']['rows']
            results.append(rows)
        self.assertEqual(results[0],results[1]);self.assertEqual(results[0],results[2])

    def test_over_single_artifact_limit_processed_sequentially(self):
        # Six legal 10k-point artifacts; the planner/advancer never combines raw rows.
        from datetime import datetime,timedelta,timezone
        refs=[];start=datetime(2026,1,1,tzinfo=timezone.utc)
        for i in range(6):refs.append(self.ref([1]*10000,(start+timedelta(minutes=i*10000)).isoformat()))
        job=self.service.start_measurement_analysis(self.plan(refs))['data']['job_ref']
        for i in range(6):
            status=self.service.advance_measurement_analysis(job)['data'];self.assertEqual(status['next_step'],i+1)
        result=self.service.read_measurement_result(status['outputs']['aggregate'])['data']
        self.assertEqual(sum(r['count'] for r in result['rows']),60000)
        self.assertLess(result['row_count'],50)
        self.assertEqual(status['processed_rows'],60000)

if __name__=='__main__':unittest.main()
