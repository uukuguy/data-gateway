"""Durable multi-query delivery orchestration over prepared source tasks."""
import tempfile
import unittest

from epri_national_dispatch_bus.delivery_runs import DeliveryRuns


class Measurements:
    def __init__(self):
        self.states = {name: 'queued' for name in ('a', 'b')}
        self.calls = {name: 0 for name in self.states}
        self.cancelled = []
    def status(self, job):
        if job not in self.states:raise ValueError('Unknown source task')
        return {'state': self.states[job], 'source_calls': self.calls[job], 'point_count': 1,
                'query': {'object_ids': [job], 'sample_minutes': 60, 'data_source_id': 'explicit'},
                'start_time': '2024-01-01T00:00:00+08:00', 'end_time_exclusive': '2025-01-01T00:00:00+08:00',
                'gaps': [{'reason': 'coverage_unknown', 'message': 'Synthetic sparse annual fixture'}]}
    def fetch(self, job, max_calls=1, **kwargs):
        self.calls[job] += 1
        self.states[job] = 'succeeded'
        return self.status(job)
    def delivery_progress(self, job):
        return self.status(job)
    def fetch_delivery_page(self, job):
        return self.fetch(job, max_calls=1)
    def read(self, job, **kwargs):return {'points': [{'series': job, 'value': 1}], 'next_cursor': None}
    def cancel(self, job):self.cancelled.append(job);self.states[job]='cancelled'


class DeliveryRunTests(unittest.TestCase):
    def test_cancel_while_reading_source_progress_wins_over_reservation(self):
        with tempfile.TemporaryDirectory() as root:
            source = Measurements()
            runs = DeliveryRuns(root, 's', source)
            run = runs.prepare(['a'])['job_ref']

            def cancel_while_reading(job):
                runs.cancel(run)
                return {'state': 'queued'}

            source.delivery_progress = cancel_while_reading
            result = runs.advance(run)
            self.assertEqual(result['state'], 'cancelled')
            self.assertEqual(result['source_calls'], 0)
            self.assertEqual(source.calls['a'], 0)
            self.assertEqual(source.cancelled, [])

    def test_local_progress_failure_before_debit_is_recoverable_without_fetch(self):
        with tempfile.TemporaryDirectory() as root:
            source = Measurements()
            runs = DeliveryRuns(root, 's', source)
            run = runs.prepare(['a'])['job_ref']

            def fail(job):
                raise ValueError('invalid persisted source')

            source.delivery_progress = fail
            failed = runs.advance(run)
            self.assertEqual(failed['state'], 'interrupted')
            self.assertEqual(failed['source_calls'], 0)
            source.delivery_progress = source.status
            self.assertEqual(runs.advance(run)['state'], 'interrupted')
            self.assertEqual(runs.advance(run, retry_interrupted=True)['state'], 'succeeded')
            self.assertEqual(source.calls['a'], 1)

    def test_worker_reads_only_commit_but_public_result_reports_all_deliveries(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as root:
            source = Measurements()
            runs = DeliveryRuns(root, 's', source)
            run = runs.prepare(['a', 'b'], max_source_calls=2)['job_ref']
            with patch.object(runs, 'status', wraps=runs.status) as reports:
                self.assertEqual(runs._advance(run, worker_step=True), {'state': 'queued'})
                self.assertEqual(runs._advance(run, worker_step=True), {'state': 'succeeded'})
                reports.assert_not_called()
            self.assertEqual(len(runs.status(run)['deliveries']), 2)
            self.assertEqual(source.calls, {'a': 1, 'b': 1})

    def test_export_requires_a_known_nonnegative_row_count(self):
        from unittest.mock import patch
        for count in (None, -1, True, 1.0):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as root:
                source = Measurements()
                runs = DeliveryRuns(root, 's', source)
                run = runs.prepare(['a'])['job_ref']
                source.delivery_progress = lambda job: {'state': 'succeeded', 'point_count': count}
                with patch.object(runs.exports, 'prepare') as export:
                    result = runs.advance(run)
                    self.assertEqual(result['state'], 'interrupted')
                    self.assertEqual(result['error'], 'delivery_budget_exhausted')
                    export.assert_not_called()
                self.assertEqual(source.calls['a'], 0)

    def test_multiple_annual_tasks_resume_through_fetch_and_export(self):
        with tempfile.TemporaryDirectory() as root:
            source=Measurements();runs=DeliveryRuns(root,'synthetic',source)
            run=runs.prepare(['a','b'],max_source_calls=2)['job_ref']
            first=runs.advance(run)
            self.assertEqual(first['state'],'queued')
            self.assertEqual(first['completed_tasks'],1)
            reopened=DeliveryRuns(root,'synthetic',source)
            final=reopened.advance(run)
            self.assertEqual(final['state'],'succeeded')
            self.assertEqual(final['completed_tasks'],2)
            self.assertEqual(final['source_calls'],2)
            self.assertEqual(final['rows'],2)
            self.assertEqual(len(final['deliveries']),2)
            self.assertEqual(source.status('a')['query']['sample_minutes'],60)
            with self.assertRaises(ValueError):DeliveryRuns(root,'other',source).status(run)

    def test_global_budget_stops_before_second_task(self):
        with tempfile.TemporaryDirectory() as root:
            source=Measurements();runs=DeliveryRuns(root,'s',source)
            run=runs.prepare(['a','b'],max_source_calls=1)['job_ref']
            runs.advance(run)
            stopped=runs.advance(run)
            self.assertEqual(stopped['state'],'interrupted')
            self.assertEqual(stopped['error'],'source_budget_exhausted')
            self.assertEqual(source.calls['b'],0)
            runs.advance(run)
            self.assertEqual(source.calls['b'],0)

    def test_cancel_does_not_cancel_shared_source_jobs(self):
        with tempfile.TemporaryDirectory() as root:
            source=Measurements();runs=DeliveryRuns(root,'s',source)
            run=runs.prepare(['a','b'])['job_ref']
            runs.cancel(run)
            self.assertEqual(runs.advance(run)['state'],'cancelled')
            self.assertEqual(sum(source.calls.values()),0)
            self.assertEqual(source.cancelled,[])

    def test_duplicate_or_unknown_tasks_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            runs=DeliveryRuns(root,'s',Measurements())
            for tasks in ([],['a','a'],['missing']):
                with self.assertRaises(ValueError):runs.prepare(tasks)

    def test_real_measurement_engine_cross_year_queries(self):
        import json
        from pathlib import Path
        from epri_national_dispatch_bus.measurements import NationalMeasurements
        with tempfile.TemporaryDirectory() as root:
            def call(request,timeout):
                if request['method']=='getDataListBySQL':
                    return {'success':True,'body':json.dumps({'code':'200','data':{'count':1,'values':[
                        {'MEAS_ID':{'value':'metric'},'NAME_CHN':{'value':'Synthetic'},'DESCR':{'value':''}}]}})}
                params=request['params']
                return {'success':True,'body':{'code':200,'result':{
                    json.dumps({'sgDevId':'fixture'}):[{'time':params['startTime'],'value':1,'isNull':1}]}}}
            source=NationalMeasurements(call,Path(root)/'measurements','synthetic')
            ids=[source.prepare('PwrgridConMeasure',['fixture'],'metric','source',start,end)['job_id']
                 for start,end in [('2020-12-31T23:59:00+08:00','2021-01-01T00:01:00+08:00'),
                                   ('2021-01-01T00:01:00+08:00','2021-01-01T00:02:00+08:00')]]
            runs=DeliveryRuns(root,'synthetic',source)
            run=runs.prepare(ids,max_source_calls=3)['job_ref']
            for _ in range(3):result=runs.advance(run)
            self.assertEqual(result['state'],'succeeded')
            self.assertEqual(result['completed_tasks'],2)
            self.assertEqual(result['source_calls'],3)
            self.assertEqual(result['rows'],3)

    def test_failed_fetch_reservation_survives_restart(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as root:
            source=Measurements();runs=DeliveryRuns(root,'s',source)
            run=runs.prepare(['a'],max_source_calls=1)['job_ref']
            with patch.object(source,'fetch',side_effect=TimeoutError):
                self.assertEqual(runs.advance(run)['state'],'interrupted')
            reopened=DeliveryRuns(root,'s',source)
            result=reopened.advance(run,retry_interrupted=True)
            self.assertEqual(result['error'],'source_budget_exhausted')
            self.assertEqual(source.calls['a'],0)

    def test_background_completes_without_client_step_loop(self):
        with tempfile.TemporaryDirectory() as root:
            source=Measurements();runs=DeliveryRuns(root,'s',source)
            run=runs.prepare(['a','b'])['job_ref']
            runs.advance(run,background=True)
            worker=runs.workers.get(run)
            if worker:worker.join(timeout=3)
            self.assertEqual(runs.status(run)['state'],'succeeded')
            self.assertFalse(runs.status(run)['background_running'])
            self.assertEqual(sum(source.calls.values()),2)

    def test_background_duplicate_start_and_cancel(self):
        import threading
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as root:
            source=Measurements();runs=DeliveryRuns(root,'s',source)
            run=runs.prepare(['a','b'])['job_ref']
            entered=threading.Event();release=threading.Event()
            original=source.fetch
            def fetch(*args,**kwargs):
                entered.set()
                if not release.wait(3):raise TimeoutError()
                return original(*args,**kwargs)
            with patch.object(source,'fetch',side_effect=fetch):
                runs.advance(run,background=True)
                try:
                    self.assertTrue(entered.wait(2))
                    worker=runs.workers[run]
                    duplicate=runs.advance(run,background=True)
                    self.assertTrue(duplicate['background_running'])
                    self.assertIs(runs.workers[run],worker)
                    runs.cancel(run)
                finally:
                    release.set();worker.join(timeout=3)
            self.assertEqual(runs.status(run)['state'],'cancelled')
            self.assertEqual(source.calls['b'],0)
            self.assertFalse(runs.status(run)['background_running'])

    def test_background_concurrency_is_bounded(self):
        import threading
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as root:
            source=Measurements();runs=DeliveryRuns(root,'s',source)
            jobs=[runs.prepare(['a'])['job_ref'] for _ in range(3)]
            release=threading.Event()
            def fetch(*args,**kwargs):
                if not release.wait(3):raise TimeoutError()
                return source.status('a')
            workers=[]
            with patch.object(source,'fetch',side_effect=fetch):
                try:
                    for job in jobs[:2]:
                        runs.advance(job,background=True)
                        workers.append(runs.workers[job])
                    with self.assertRaisesRegex(ValueError,'Two background'):
                        runs.advance(jobs[2],background=True)
                    for job in jobs[:2]:runs.cancel(job)
                finally:
                    release.set()
                    for worker in workers:worker.join(timeout=3)
            self.assertEqual(runs.status(jobs[2])['state'],'queued')
            self.assertFalse(runs.workers)

    def test_delivery_status_pages_keep_total_progress(self):
        with tempfile.TemporaryDirectory() as root:
            runs=DeliveryRuns(root,'s',Measurements())
            run=runs.prepare(['a','b'])['job_ref']
            runs.advance(run);done=runs.advance(run)
            first=runs.status(run,delivery_limit=1)
            second=runs.status(run,delivery_offset=first['next_delivery_offset'],delivery_limit=1)
            self.assertEqual(first['completed_tasks'],2)
            self.assertEqual(first['delivery_count'],2)
            self.assertEqual(first['deliveries']+second['deliveries'],done['deliveries'])
            self.assertIsNone(second['next_delivery_offset'])
            with self.assertRaises(ValueError):runs.status(run,delivery_limit=11)
