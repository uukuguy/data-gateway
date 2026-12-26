"""National RPC fixtures; no production records or fixed intranet expectations."""
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus/src'))
from epri_national_dispatch_bus.measurements import NationalMeasurements, normalize_measurements

class NormalizationTests(unittest.TestCase):
    def packet(self,rows,obj='fixture-grid'):
        return {'code':200,'result':{json.dumps({'sgDevId':obj}):rows}}
    def normalize(self,rows,**kwargs):
        return normalize_measurements(self.packet(rows),['fixture-grid'],'2021-01-01T00:00:00+08:00','2021-01-01T00:02:00+08:00',1,**kwargs)
    def test_flag_one_means_numeric_present_not_null(self):
        r=self.normalize([{'time':1609430400000,'value':12.5,'isNull':1,'collectTime':'2022-04-16 00:00:00'}])
        self.assertEqual(r['points'][0]['value'],'12.5');self.assertEqual(r['points'][0]['quality'],'valid')
        self.assertEqual(r['points'][0]['source_metadata']['collect_time'],'2022-04-16 00:00:00')
        self.assertEqual(r['points'][0]['time'],'2021-01-01T00:00:00+08:00')
        self.assertEqual(r['collection_time_outside_query'],1)
        self.assertEqual(r['business_quality'],'unknown')
    def test_zero_and_unknown_flags_not_silently_valid(self):
        r=self.normalize([{'time':1609430400000,'value':99,'isNull':0},
                          {'time':1609430460000,'value':4,'isNull':7}])
        self.assertEqual([p['quality'] for p in r['points']],['invalid','unknown'])
    def test_half_open_excludes_only_source_inclusive_endpoint(self):
        r=self.normalize([{'time':1609430400000,'value':1,'isNull':1},
                          {'time':1609430520000,'value':2,'isNull':1}])
        self.assertEqual(len(r['points']),1);self.assertEqual(r['excluded_endpoints'],1)
    def test_object_mismatch_and_outside_time_fail(self):
        for packet in [self.packet([{'time':1609430400000,'value':1,'isNull':1}],obj='wrong'),
                       self.packet([{'time':1609420000000,'value':1,'isNull':1}])]:
            with self.assertRaises(ValueError):
                normalize_measurements(packet,['fixture-grid'],'2021-01-01T00:00:00+08:00','2021-01-01T00:02:00+08:00',1)
    def test_flag_one_without_value_or_nonfinite_is_invalid(self):
        r=self.normalize([{'time':1609430400000,'value':None,'isNull':1},
                          {'time':1609430460000,'value':'NaN','isNull':1}])
        self.assertTrue(all(p['quality']=='invalid' for p in r['points']))
    def test_industry_default_unit_is_resolved_when_source_omits_unit(self):
        r=self.normalize([]);self.assertEqual(r['unit'],'MW');self.assertEqual(r['unit_basis'],'grid_industry_default')
        self.assertEqual(r['unit_convention'],{'declared':None,'domain_default':'MW','basis':'grid_industry_default'})

class MeasurementJobTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.calls=[]
        def call(req,timeout):
            self.calls.append(req)
            if req['method']=='getDataListBySQL':
                return {'success':True,'body':json.dumps({'code':'200','data':{'count':1,'values':[{'MEAS_ID':{'value':'metric-fixture'},'NAME_CHN':{'value':'Fixture metric'},'DESCR':{'value':''}}]}})}
            p=req['params'];start=p['startTime'];end=p['endTime'];rows=[]
            for stamp in range(start,end+1,p['timeSpace']*60000):
                rows.append({'time':stamp,'value':1,'isNull':1,'collectTime':'2021-01-01 00:00:00'})
            return {'success':True,'body':{'code':200,'result':{json.dumps({'sgDevId':'fixture-grid'}):rows}}}
        self.service=NationalMeasurements(call,Path(self.tmp.name),'fixture-national-v1')
    def prepare(self,**kwargs):
        return self.service.prepare('PwrgridConMeasure',['fixture-grid'],'metric-fixture','source-fixture',
          '2020-12-31T23:59:00+08:00','2021-01-01T00:02:00+08:00',**kwargs)

    def test_delivery_advances_one_shard_without_building_intermediate_reports(self):
        from unittest.mock import patch
        job = self.prepare()['job_id']
        with (patch.object(self.service, 'status', wraps=self.service.status) as reports,
              patch.object(self.service.engine, 'summary', wraps=self.service.engine.summary) as summaries):
            self.assertEqual(self.service.delivery_progress(job), {'state': 'queued'})
            self.assertEqual(self.service.fetch_delivery_page(job), {'state': 'paused'})
            self.assertEqual(self.service.delivery_progress(job), {'state': 'paused'})
            reports.assert_not_called()
            summaries.assert_not_called()
            final = self.service.fetch_delivery_page(job)
            reports.assert_called_once_with(job, include_hourly_summary=False)
            summaries.assert_called_once_with(job)
            self.assertEqual(self.service.delivery_progress(job), {'state': 'succeeded', 'point_count': 3})
        self.assertEqual(final['aggregates'][0]['count'], 3)
        self.assertEqual(self.service.status(job)['aggregates'], final['aggregates'])
        self.assertEqual(len(self.service.read(job)['points']), 3)

    def test_delivery_cannot_read_or_fetch_another_source_plan(self):
        job = self.prepare()['job_id']
        before = len(self.calls)
        self.service.fingerprint = 'different-source'
        for action in (self.service.delivery_progress, self.service.fetch_delivery_page):
            with self.assertRaisesRegex(ValueError, 'another source'):
                action(job)
        self.assertEqual(len(self.calls), before)

    def test_short_measurement_query_inlines_points_and_full_task_aggregates(self):
        from epri_national_dispatch_bus.implementation import _query_step
        response = _query_step(self.service, 'prepare', {
            'method': 'PwrgridConMeasure', 'object_ids': ['fixture-grid'],
            'metric_id': 'metric-fixture', 'data_source_id': 'source-fixture',
            'start_time': '2020-12-31T23:59:00+08:00', 'end_time': '2021-01-01T00:02:00+08:00',
            'wait_seconds': 2, 'inline_limit': 1,
        }, measurement=True)
        self.assertEqual(response['state'], 'succeeded')
        self.assertEqual(len(response['points']), 1)
        self.assertEqual(response['inline_page_scope'], 'first_page_of_committed_results')
        self.assertTrue(response['inline_page_has_more'])
        self.assertEqual(response['aggregate_result_scope'], 'all_committed_points_not_only_inline_page')
        self.assertEqual(response['aggregates'][0]['count'], 3)
        self.assertEqual(len(self.service.read(response['job_id'], cursor=response['next_cursor'])['points']), 2)

    def test_cross_year_values_and_raw_metadata_are_persisted(self):
        p=self.prepare();job=p['job_id']
        self.assertEqual(p['task']['kind'],'measurement_query')
        self.assertEqual(p['task']['progress']['completed'],0)
        r=self.service.fetch(job,max_calls=5)
        self.assertEqual(r['task']['progress']['completed'],r['total_shards'])
        self.assertTrue(r['task']['execution_complete'])
        self.assertEqual(r['state'],'succeeded');self.assertEqual(r['point_count'],3)
        self.assertEqual(r['aggregates'][0]['count'],3)
        read=self.service.read(job,limit=10);self.assertEqual(len(read['points']),3)
        self.assertEqual(read['points'][0]['source_metadata']['source_flag'],1)
        self.assertEqual(self.calls[-1]['params']['dataType'],0)
        self.assertEqual(r['business_quality'],'unknown')
    def test_raw_sampling_never_claims_hourly_mean(self):
        p=self.prepare(sample_minutes=60)
        expected={'kind':'raw_samples','sample_minutes':60,'aggregation':'none',
                  'hourly_mean_computed':False,'expected_grid_alignment':'Asia/Shanghai clock multiples',
                  'hourly_mean_requirement':'separate aggregation with input cadence, valid count and incomplete buckets disclosed'}
        self.assertEqual(p['temporal_semantics'],expected)
        self.assertEqual(self.service.status(p['job_id'])['temporal_semantics'],expected)
        self.assertEqual(self.service.read(p['job_id'])['temporal_semantics'],expected)
    def test_hourly_read_uses_only_completed_local_exact_series(self):
        p=self.service.prepare('PwrgridConMeasure',['fixture-grid'],'metric-fixture','source-fixture',
          '2021-01-01T00:00:00+08:00','2021-01-01T01:00:00+08:00')
        with self.assertRaises(ValueError):
            self.service.read_hour(p['job_id'],'fixture-grid','2021-01-01T00:00:00+08:00')
        self.service.fetch(p['job_id'])
        before=len(self.calls)
        r=self.service.read_hour(p['job_id'],'fixture-grid','2021-01-01T00:00:00+08:00')
        self.assertEqual(r['mean'],'1')
        self.assertEqual(r['valid_count'],60)
        self.assertTrue(r['sample_coverage_complete'])
        self.assertEqual(len(self.calls),before)
        with self.assertRaises(ValueError):
            self.service.read_hour(p['job_id'],'other-grid','2021-01-01T00:00:00+08:00')
    def test_equal_count_off_grid_samples_do_not_certify_hourly_coverage(self):
        p=self.service.prepare('PwrgridConMeasure',['fixture-grid'],'metric-fixture','source-fixture',
          '2021-01-01T00:01:00+08:00','2021-01-01T02:01:00+08:00',sample_minutes=60)
        r=self.service.fetch(p['job_id'])
        self.assertEqual(r['point_count'],r['expected_point_count'])
        self.assertNotEqual(r['data_coverage'],'verified')
        self.assertEqual(r['gaps'][0]['reason'],'measurement_coverage_unverified')
    def test_background_query_completes_without_client_shard_loop(self):
        p=self.prepare();self.service.fetch(p['job_id'],background=True)
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            r=self.service.status(p['job_id'])
            if r['state']=='succeeded' and not r['background_running']:break
            time.sleep(.01)
        self.assertEqual(r['state'],'succeeded')
        self.assertFalse(r['background_running'])
        with self.service.engine._db() as db:
            self.assertEqual(db.execute('SELECT usage_count FROM observed_metric_atlas').fetchone()[0], 1)
    def test_declared_method_and_sampling_are_validated(self):
        with self.assertRaises(ValueError):self.prepare(sample_minutes=7)
        with self.assertRaises(ValueError):self.service.prepare('writeMethod',['x'],'m','d','2021-01-01T00:00:00Z','2021-01-02T00:00:00Z')
    def test_definition_precedence_and_original_table(self):
        generic = {'MEAS_ID': 'metric-fixture'}
        mismatch = {**generic, 'OBJ_ID': '0101', 'TABLE_NAME_ENG': 'SG_DEV_GENERATOR_B'}
        exact = {**generic, 'TABLE_NAME_ENG': 'SG_CON_PWRGRID_B'}
        foreign = {**generic, 'OBJ_ID': '1101'}
        for rows, basis in (([foreign, generic], 'unscoped_generic'),
                            ([generic, mismatch], 'object_type_match'),
                            ([mismatch, exact], 'table_exact')):
            self.service._metric_def_cache.clear()
            def call(req, timeout):
                self.assertIn("WHERE MEAS_ID='metric-fixture'", req['params']['sql'])
                data = {'count':len(rows), 'values':rows}
                return {'success':True, 'body':json.dumps({'code':'200', 'data':data})}
            self.service.call = call
            result = self.prepare()
            self.assertEqual(result['match_basis'], basis)
            self.assertEqual(result.get('catalog_table_mismatch', False), basis == 'object_type_match')
            if basis == 'object_type_match':
                self.assertEqual(result['metric_definitions'][0]['TABLE_NAME_ENG'], 'SG_DEV_GENERATOR_B')
        self.service._metric_def_cache.clear()
        rows = [foreign, {**exact, 'MEAS_ID':'other'}]
        with self.assertRaisesRegex(Exception, 'metric_not_declared_for_object_type'):
            self.prepare()

    def test_wrong_metric_type_is_rejected_before_business_rpc(self):
        self.service.call=lambda *a:{'success':True,'body':json.dumps({'code':'200','data':{'count':0,'values':[]}})}
        with self.assertRaisesRegex(Exception,'metric_not_declared_for_object_type'):
            self.prepare()

    def test_query_does_not_invent_source_and_applies_default_unit(self):
        p=self.prepare();self.assertEqual(p['unit'],'MW');self.assertEqual(p['unit_basis'],'grid_industry_default')
        self.assertEqual(p['data_source_id'],'source-fixture')
    def test_cancellation_prevents_rpc(self):
        p=self.prepare();self.service.cancel(p['job_id']);before=len(self.calls)
        r=self.service.fetch(p['job_id']);self.assertEqual(r['state'],'cancelled');self.assertEqual(len(self.calls),before)
