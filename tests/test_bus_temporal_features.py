"""Deterministic temporal semantics, never a production source claim."""
from copy import deepcopy
import unittest
from test_bus_server_computations import data
from epri_service_bus.features import run

class TemporalFeaturesTests(unittest.TestCase):
    def test_complete_trailing_window_statistics(self):
        result=run([data([1,2,3,4])],{'mode':'rolling','window_seconds':180})
        rows=result['rows'];self.assertFalse(rows[1]['valid'])
        self.assertEqual((rows[2]['mean'],rows[2]['min'],rows[2]['max']),(2,1,3))
        self.assertAlmostEqual(rows[2]['std'],(2/3)**.5)
        self.assertEqual(rows[3]['mean'],3)

    def test_missing_grid_or_invalid_point_never_bridged(self):
        sample=data([1,2,3,4,5]);sample['rows'].pop(2)
        result=run([sample],{'mode':'rolling','window_seconds':120})
        self.assertFalse(result['rows'][2]['valid']);self.assertTrue(result['rows'][3]['valid'])
        result=run([data([1,None,3,4])],{'mode':'rolling','window_seconds':120})
        self.assertFalse(result['rows'][2]['valid']);self.assertTrue(result['rows'][3]['valid'])

    def test_duration_declared_hold_and_censoring(self):
        result=run([data([3,4,None,5,0])],{'mode':'duration','operator':'gt','threshold':2,'sample_semantics':'left_hold'})
        rows=result['rows'];self.assertEqual([r['duration_seconds'] for r in rows],[120,60])
        self.assertTrue(rows[0]['right_censored']);self.assertFalse(rows[1]['right_censored'])

    def test_power_integral_methods_and_partial_coverage(self):
        for method,value,seconds in [('left_hold',3/60,180),('trapezoid',2/60,120)]:
            out=run([data([1,1,1])],{'mode':'integral','method':method})
            row=out['rows'][0];self.assertAlmostEqual(row['integral'],value)
            self.assertEqual(row['covered_seconds'],seconds);self.assertEqual(out['metadata']['output_unit'],'MWh')
        out=run([data([1,None,1])],{'mode':'integral','method':'trapezoid'})
        self.assertIsNone(out['rows'][0]['integral']);self.assertEqual(out['rows'][0]['unknown_seconds'],180)

    def test_finite_large_integral_does_not_overflow_only_due_to_operation_order(self):
        result=run([data([1e308])],{'mode':'integral','method':'left_hold'})
        self.assertAlmostEqual(result['rows'][0]['integral']/1e308,1/60)

    def test_integral_rejects_unknown_or_energy_units(self):
        for unit in [None,'MWh','arbitrary']:
            with self.subTest(unit=unit),self.assertRaises(ValueError):run([data([1],unit=unit)],{'mode':'integral','method':'left_hold'})

    def test_split_equivalence_all_modes(self):
        whole=data([1,3,4,0,5,6]);first=data([1,3,4]);last=data([0,5,6],start='2026-01-01T00:03:00+00:00')
        for options in [{'mode':'rolling','window_seconds':180},
                        {'mode':'duration','operator':'gt','threshold':2,'sample_semantics':'left_hold'},
                        {'mode':'integral','method':'trapezoid'}]:
            with self.subTest(options=options):
                self.assertEqual(run([whole],options)['rows'],run([first,last],options)['rows'])

    def test_overlap_duplicates_and_unknown_options_rejected(self):
        sample=data([1,2]);duplicate=deepcopy(sample);duplicate['rows'].append(duplicate['rows'][0])
        for inputs,opts in [([sample,sample],{'mode':'rolling','window_seconds':60}),
                            ([duplicate],{'mode':'rolling','window_seconds':60}),
                            ([sample],{'mode':'rolling','window_seconds':60,'invented':1}),
                            ([sample],{'mode':'duration','threshold':1,'operator':'gt'})]:
            with self.assertRaises(ValueError):run(inputs,opts)

class FeatureJobTests(unittest.TestCase):
    def setUp(self):
        import os,tempfile
        from pathlib import Path
        from unittest.mock import patch
        from data_gateway.instance_context import InstanceContext
        from epri_service_bus.investigation import Investigation
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        env=patch.dict(os.environ,{'DATA_GATEWAY_STATE_DIR':temp.name});env.start();self.addCleanup(env.stop)
        path=Path(temp.name)/'gateway.json';path.write_text('{"limits":{"cache_path":null}}')
        self.host=InstanceContext.from_file(path);self.service=Investigation(self.host)
    def ref(self,values,start):
        sample=data(values,start=start);sample['metadata']['source_fingerprint']=self.service.source_fingerprint
        return self.service.store.put('dataset',sample)
    def test_checkpoint_restores_cross_chunk_rolling_window(self):
        from epri_service_bus.investigation import Investigation
        refs=[self.ref([1,2],'2026-01-01T00:00:00+00:00'),self.ref([3,4],'2026-01-01T00:02:00+00:00')]
        plan=self.service.prepare_measurement_features(refs,{'mode':'rolling','window_seconds':180})['data']['plan_ref']
        job=self.service.start_measurement_analysis(plan)['data']['job_ref']
        first=self.service.advance_measurement_analysis(job)['data'];self.assertEqual(first['next_step'],1)
        final=Investigation(self.host).advance_measurement_analysis(job)['data'];self.assertEqual(final['state'],'succeeded')
        index=self.service.read_measurement_result(final['outputs']['features'])['data']['rows']
        rows=[]
        for item in index:rows.extend(self.service.read_measurement_result(item['result_ref'])['data']['rows'])
        self.assertEqual([r['mean'] for r in rows],[None,None,2,3])
        self.assertEqual(self.service.advance_measurement_analysis(job)['data']['outputs'],final['outputs'])
    def test_duration_and_integral_cross_chunk_equivalent(self):
        refs=[self.ref([3,4],'2026-01-01T00:00:00+00:00'),self.ref([5,0],'2026-01-01T00:02:00+00:00')]
        for spec in [{'mode':'duration','operator':'gt','threshold':2,'sample_semantics':'left_hold'}, {'mode':'integral','method':'trapezoid'}]:
            with self.subTest(spec=spec):
                plan=self.service.prepare_measurement_features(refs,spec)['data']['plan_ref']
                job=self.service.start_measurement_analysis(plan)['data']['job_ref']
                final=self.service.advance_measurement_analysis(job,max_steps=2)['data'];self.assertEqual(final['state'],'succeeded')
                summary=self.service.read_measurement_result(final['outputs']['summary'])['data']['rows'][0]
                if spec['mode']=='duration':self.assertEqual(summary['longest_run_seconds'],180)
                else:self.assertAlmostEqual(summary['integral'],(3.5+4.5+2.5)/60)
    def test_cancel_and_budget(self):
        refs=[self.ref([1,2],'2026-01-01T00:00:00+00:00')];spec={'mode':'integral','method':'left_hold'}
        with self.assertRaises(ValueError):self.service.prepare_measurement_features(refs,spec,max_total_rows=1)
        plan=self.service.prepare_measurement_features(refs,spec)['data']['plan_ref']
        job=self.service.start_measurement_analysis(plan)['data']['job_ref'];self.service.cancel_measurement_analysis(job)
        self.assertEqual(self.service.advance_measurement_analysis(job)['data']['state'],'cancelled')

    def test_uncommitted_checkpoint_replays_without_duplicate_events_or_integral(self):
        from unittest.mock import patch
        refs=[self.ref([3,4],'2026-01-01T00:00:00+00:00'),self.ref([5,0],'2026-01-01T00:02:00+00:00')]
        plan=self.service.prepare_measurement_features(refs,{'mode':'duration','operator':'gt','threshold':2,'sample_semantics':'left_hold'})['data']['plan_ref']
        job=self.service.start_measurement_analysis(plan)['data']['job_ref'];self.service.advance_measurement_analysis(job)
        update=self.service.store.update_job
        def fail(ref,**changes):
            if 'feature_checkpoint' in changes:raise OSError('fixture checkpoint commit failure')
            return update(ref,**changes)
        with patch.object(self.service.store,'update_job',side_effect=fail):
            with self.assertRaises(OSError):self.service.advance_measurement_analysis(job)
        with patch('data_gateway.analysis_store._alive',return_value=False):self.service.store.get_job(job)
        final=self.service.advance_measurement_analysis(job)['data']
        summary=self.service.read_measurement_result(final['outputs']['summary'])['data']['rows'][0]
        self.assertEqual(summary['episodes'],1);self.assertEqual(summary['qualifying_seconds'],180)

    def test_large_rolling_task_outputs_pages_without_a_full_raw_union(self):
        from datetime import datetime,timedelta,timezone
        start=datetime(2026,1,1,tzinfo=timezone.utc);refs=[]
        for index in range(6):refs.append(self.ref([2]*10000,(start+timedelta(minutes=index*10000)).isoformat()))
        plan=self.service.prepare_measurement_features(refs,{'mode':'rolling','window_seconds':600000})['data']['plan_ref']
        job=self.service.start_measurement_analysis(plan)['data']['job_ref']
        for _ in range(6):final=self.service.advance_measurement_analysis(job)['data']
        self.assertEqual(final['state'],'succeeded');self.assertEqual(final['processed_rows'],60000)
        pages=self.service.read_measurement_result(final['outputs']['features'])['data']['rows']
        self.assertEqual(len(pages),6)
        second=self.service.read_measurement_result(pages[1]['result_ref'])['data']['rows'][0]
        self.assertTrue(second['valid']);self.assertEqual(second['mean'],2);self.assertEqual(second['std'],0)
        summary=self.service.read_measurement_result(final['outputs']['summary'])['data']['rows'][0]
        self.assertEqual(summary['valid_windows'],50001);self.assertEqual(summary['peak_mean'],2)

    def test_final_output_interruption_does_not_process_last_input_twice(self):
        from unittest.mock import patch
        refs=[self.ref([1,1],'2026-01-01T00:00:00+00:00')]
        plan=self.service.prepare_measurement_features(refs,{'mode':'integral','method':'left_hold'})['data']['plan_ref']
        job=self.service.start_measurement_analysis(plan)['data']['job_ref'];save=self.service._saved
        def fail(kind,data,parents=()):
            if data['metadata']['series_kind']=='feature_page_index':raise OSError('fixture publication interruption')
            return save(kind,data,parents)
        with patch.object(self.service,'_saved',side_effect=fail):
            with self.assertRaises(OSError):self.service.advance_measurement_analysis(job)
        with patch('data_gateway.analysis_store._alive',return_value=False):self.service.store.get_job(job)
        final=self.service.advance_measurement_analysis(job)['data']
        self.assertEqual(final['processed_rows'],2)
        row=self.service.read_measurement_result(final['outputs']['summary'])['data']['rows'][0]
        self.assertAlmostEqual(row['integral'],2/60)

if __name__=='__main__':unittest.main()
