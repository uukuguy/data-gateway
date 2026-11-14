import unittest
from test_bus_server_computations import data
from epri_service_bus.features import run

class RampTests(unittest.TestCase):
    spec={'mode':'ramp','rate_period_seconds':60}
    def test_backward_rate_units_and_zero_are_explicit(self):
        result=run([data([10,16,13,13])],self.spec)
        self.assertEqual(result['kind'],'dataset');self.assertEqual(result['metadata']['series_kind'],'series')
        self.assertEqual(result['metadata']['unit'],'MW/min')
        self.assertEqual(result['metadata']['source_measurement_id'],'P')
        self.assertNotEqual(result['metadata']['measurement_id'],'P')
        self.assertEqual([r['value'] for r in result['rows']],[None,6,-3,0])
        self.assertFalse(result['rows'][0]['valid']);self.assertTrue(result['rows'][-1]['valid'])
        self.assertEqual(result['rows'][1]['elapsed_seconds'],60)
    def test_scale_and_missing_points(self):
        sample=data([0,60,None,120,180])
        result=run([sample],{'mode':'ramp','rate_period_seconds':1})
        self.assertEqual([r['value'] for r in result['rows']],[None,1,None,None,1])
        sample=data([0,60,120,180]);sample['rows'].pop(1)
        result=run([sample],self.spec)
        self.assertEqual([r['value'] for r in result['rows']],[None,None,60])
    def test_split_results_and_identity_match_whole(self):
        whole=run([data([1,4,2,5])],self.spec)
        split=run([data([1,4]),data([2,5],start='2026-01-01T00:02:00+00:00')],self.spec)
        self.assertEqual(whole['rows'],split['rows'])
        self.assertEqual(whole['metadata']['measurement_id'],split['metadata']['measurement_id'])
    def test_phase_mismatch_is_rejected(self):
        with self.assertRaises(ValueError):run([data([1]),data([2],start='2026-01-01T00:01:30+00:00')],self.spec)
    def test_composes_with_rolling_and_rejects_power_integral(self):
        ramp=run([data([0,3,9,18])],self.spec)
        rolling=run([ramp],{'mode':'rolling','window_seconds':120})
        self.assertEqual(rolling['rows'][2]['mean'],4.5)
        with self.assertRaises(ValueError):run([ramp],{'mode':'integral','method':'left_hold'})

    def test_invalid_rate_period_and_numeric_overflow_rejected(self):
        for value in [True,1.0,10,'60']:
            with self.subTest(value=value),self.assertRaises(ValueError):run([data([0,1])],{'mode':'ramp','rate_period_seconds':value})
        with self.assertRaises(ValueError):run([data([-1e308,1e308])],self.spec)
        finite=run([data([-1e308,1e308])],{'mode':'ramp','rate_period_seconds':1})
        self.assertAlmostEqual(finite['rows'][1]['value']/1e308,1/30)

class RampTaskTests(unittest.TestCase):
    def setUp(self):
        import test_bus_temporal_features as fixture
        fixture.FeatureJobTests.setUp(self)
    def ref(self,values,start):
        import test_bus_temporal_features as fixture
        return fixture.FeatureJobTests.ref(self,values,start)
    def test_task_pages_compose_and_summary_respects_cross_page_rate(self):
        from epri_service_bus.investigation import Investigation
        refs=[self.ref([0,3],'2026-01-01T00:00:00+00:00'),self.ref([9,18],'2026-01-01T00:02:00+00:00')]
        plan=self.service.prepare_measurement_features(refs,{'mode':'ramp','rate_period_seconds':60})['data']['plan_ref']
        job=self.service.start_measurement_analysis(plan)['data']['job_ref'];self.service.advance_measurement_analysis(job)
        final=Investigation(self.host).advance_measurement_analysis(job)['data']
        self.assertEqual(final['state'],'succeeded')
        pages=self.service.read_measurement_result(final['outputs']['features'])['data']['rows']
        second=self.service.store.get(pages[1]['result_ref'],'dataset')['data']
        self.assertEqual(second['metadata']['start_time'],'2026-01-01T00:02:00+00:00')
        self.assertTrue(second['metadata']['complete']);self.assertEqual(second['metadata']['gaps'],[])
        self.assertEqual([row['value'] for row in second['rows']],[6,9])
        self.service.calculate_measurement_features([pages[1]['result_ref']],{'mode':'rolling','window_seconds':120})
        summary=self.service.read_measurement_result(final['outputs']['summary'])['data']['rows'][0]
        self.assertEqual((summary['valid_rates'],summary['maximum_rate'],summary['minimum_rate']),(3,9,3))
        events=self.service.detect_measurement_events(pages[1]['result_ref'],{'type':'threshold','threshold':5,'min_points':1})
        self.assertGreater(events['data']['row_count'],0)

    def test_checkpoint_retry_does_not_double_count_rate_summary(self):
        from unittest.mock import patch
        refs=[self.ref([0,3],'2026-01-01T00:00:00+00:00'),self.ref([9,18],'2026-01-01T00:02:00+00:00')]
        plan=self.service.prepare_measurement_features(refs,{'mode':'ramp','rate_period_seconds':60})['data']['plan_ref']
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
        self.assertEqual(summary['valid_rates'],3);self.assertEqual(summary['maximum_rate'],9)

if __name__=='__main__':unittest.main()
