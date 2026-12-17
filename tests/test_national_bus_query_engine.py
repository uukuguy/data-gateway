"""Execution correctness tests; fixtures are synthetic, never production records."""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'providers/epri-national-dispatch-bus/src'))
from epri_national_dispatch_bus.planning import plan_query
from epri_national_dispatch_bus.execution import Page, Point, QueryEngine


def plan(start='2020-12-31T23:00:00+08:00', end='2021-01-01T02:00:00+08:00', **kwargs):
    return plan_query(source_fingerprint='national-fixture-v1', start=start, end=end,
                      max_window_seconds=7200, timezone='Asia/Shanghai', query={'metric': 'fixture'}, **kwargs)


def point(time, value, quality='valid', series='fixture', unit='MW'):
    return Point(series_id=series, time=time, value=value, unit=unit, quality=quality)


class PlanningTests(unittest.TestCase):
    def test_year_and_window_boundaries_cover_requested_range(self):
        p = plan()
        self.assertEqual([(s.start, s.end) for s in p.shards], [
            ('2020-12-31T23:00:00+08:00', '2021-01-01T00:00:00+08:00'),
            ('2021-01-01T00:00:00+08:00', '2021-01-01T02:00:00+08:00')])
        self.assertEqual(p.fingerprint, plan().fingerprint)

    def test_naive_or_reversed_range_is_rejected(self):
        for start, end in [('2021-01-01', '2021-01-02'),
                           ('2021-01-02T00:00:00Z', '2021-01-01T00:00:00Z')]:
            with self.assertRaises(ValueError):
                plan(start, end)

    def test_invalid_window_is_rejected(self):
        for window in [0, -1, True]:
            with self.assertRaises(ValueError):
                plan_query('source', '2020-01-01T00:00:00Z', '2020-01-02T00:00:00Z', window, 'UTC', {})

    def test_plan_changes_when_source_or_query_changes(self):
        p = plan_query('a', '2020-01-01T00:00:00Z', '2020-01-02T00:00:00Z', 3600, 'UTC', {})
        q = plan_query('b', '2020-01-01T00:00:00Z', '2020-01-02T00:00:00Z', 3600, 'UTC', {})
        self.assertNotEqual(p.fingerprint, q.fingerprint)


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.engine = QueryEngine(self.root)
        self.plan = plan()
        self.job = self.engine.create(self.plan)

    def tearDown(self):
        self.temp.cleanup()

    def advance(self, fetch, **kwargs):
        return self.engine.advance(self.job, fetch, source_fingerprint='national-fixture-v1', **kwargs)

    def test_advance_reuses_connection_without_holding_transaction_during_fetch(self):
        from unittest.mock import patch
        connections = []
        connect = self.engine._connect
        def observe():
            db = connect()
            connections.append(db)
            return db
        def fetch(shard, cursor, timeout):
            self.assertFalse(connections[-1].in_transaction)
            with connect() as observer:
                state = observer.execute("SELECT state FROM attempts WHERE job=? AND shard=?",
                                         (self.job, shard.index)).fetchone()[0]
            observer.close()
            self.assertEqual(state, 'dispatched')
            return Page([])
        with patch.object(self.engine, '_connect', side_effect=observe):
            self.assertEqual(self.advance(fetch)['state'], 'succeeded')
        # Recovery check, bounded advance and final summary, independent of shard count.
        self.assertEqual(len(connections), 3)

    def test_restored_plan_matches_current_document_and_source(self):
        import json
        from unittest.mock import patch
        from epri_national_dispatch_bus.planning import QueryPlan
        with patch.object(QueryPlan, 'restore', wraps=QueryPlan.restore) as restore:
            with self.engine._db() as db:
                first = self.engine.restored_plan(self.engine._job(db, self.job))
            self.advance(lambda *_: Page([]), max_calls=1)
            self.assertEqual(restore.call_count, 1)
            changed = first.document()
            changed['source_fingerprint'] = 'different'
            with self.engine._db() as db:
                db.execute('UPDATE jobs SET plan=? WHERE id=?', (json.dumps(changed), self.job))
            with self.assertRaisesRegex(ValueError, 'fingerprint'):
                self.advance(lambda *_: self.fail('changed source must not be fetched'))
            self.assertEqual(restore.call_count, 2)

    def test_unequal_shards_use_sum_count_not_average_of_means(self):
        def fetch(shard, cursor, timeout):
            values = [point(shard.start, '1')] if shard.index == 0 else [
                point(shard.start, '9'), point('2021-01-01T01:00:00+08:00', '11')]
            return Page(values)
        result = self.advance(fetch)
        self.assertEqual(result['state'], 'succeeded')
        stats = result['aggregates'][0]
        self.assertEqual((stats['count'], stats['sum'], stats['mean']), (3, '21', '7'))
        self.assertEqual(result['data_coverage'], 'unknown')

    def test_resume_after_failure_keeps_committed_cursor_and_points(self):
        calls = []
        def fetch(shard, cursor, timeout):
            calls.append((shard.index, cursor))
            if shard.index == 0 and cursor is None:
                return Page([point(shard.start, '0.1')], next_cursor='next')
            raise TimeoutError('fixture timeout')
        self.assertEqual(self.advance(fetch)['state'], 'failed')
        self.assertEqual(self.engine.summary(self.job)['point_count'], 1)
        self.engine = QueryEngine(self.root)
        self.assertEqual(self.advance(fetch)['state'], 'failed')
        self.assertEqual(len(calls), 2)
        resumed = []
        def retry(shard, cursor, timeout):
            resumed.append((shard.index, cursor))
            return Page([point('2020-12-31T23:30:00+08:00', '0.2')]) if shard.index == 0 else Page([])
        result = self.advance(retry, retry_failed=True)
        self.assertEqual(resumed[0], (0, 'next'))
        self.assertEqual(result['aggregates'][0]['sum'], '0.3')
        self.assertEqual(result['state'], 'succeeded')

    def test_step_budget_does_not_shrink_plan(self):
        result = self.advance(lambda s, c, t: Page([point(s.start, 1)]), max_calls=1)
        self.assertEqual(result['state'], 'paused')
        self.assertEqual(result['completed_shards'], 1)
        self.assertEqual(result['total_shards'], 2)
        self.assertEqual(self.advance(lambda s, c, t: Page([point(s.start, 1)]))['state'], 'succeeded')

    def test_source_mismatch_never_calls_source(self):
        with self.assertRaises(ValueError):
            self.engine.advance(self.job, lambda *a: self.fail('source called'), source_fingerprint='internal')

    def test_conflicting_duplicate_page_is_atomic(self):
        def fetch(s, c, t):
            return Page([point(s.start, 1), point(s.start, 2)])
        result = self.advance(fetch)
        self.assertEqual(result['state'], 'failed')
        self.assertEqual(result['point_count'], 0)
        self.assertEqual(result['aggregates'], [])

    def test_identical_duplicate_is_not_counted_twice(self):
        result = self.advance(lambda s, c, t: Page([point(s.start, 1), point(s.start, 1)]))
        self.assertEqual(result['point_count'], 2)
        self.assertEqual(result['aggregates'][0]['count'], 2)

    def test_half_open_boundary_rejects_wrong_shard_assignment(self):
        result = self.advance(lambda s, c, t: Page([point(s.end, 1)]))
        self.assertEqual(result['state'], 'failed')
        self.assertEqual(result['point_count'], 0)

    def test_quality_unknown_is_preserved_but_not_validated(self):
        def fetch(s, c, t):
            return Page([point(s.start, 10, quality='unknown')])
        result = self.advance(fetch)
        self.assertEqual(result['aggregates'][0]['count'], 0)
        self.assertEqual(result['aggregates'][0]['unknown_count'], 2)
        self.assertIsNone(result['aggregates'][0]['mean'])
        self.assertEqual(self.engine.read(self.job)['points'][0]['quality'], 'unknown')

    def test_nonfinite_values_and_unknown_quality_codes_rejected(self):
        for value, quality in [('NaN', 'valid'), ('Infinity', 'valid'), ('1', 'isNull=1')]:
            job = self.engine.create(self.plan)
            result = self.engine.advance(job, lambda s, c, t: Page([point(s.start, value, quality)]),
                                         source_fingerprint='national-fixture-v1')
            self.assertEqual(result['state'], 'failed')

    def test_unit_change_cannot_silently_change_a_point(self):
        def fetch(s, c, t):
            return Page([point(s.start, 1, unit='MW'), point(s.start, 1, unit='kW')])
        self.assertEqual(self.advance(fetch)['state'], 'failed')

    def test_different_series_and_units_aggregate_separately(self):
        result = self.advance(lambda s, c, t: Page([
            point(s.start, 1, series='a', unit='MW'), point(s.start, 2, series='b', unit='kW')]))
        self.assertEqual(len(result['aggregates']), 2)

    def test_cursor_cycle_fails_without_recounting_page(self):
        def fetch(s, c, t):
            return Page([point(s.start, 1)], next_cursor='same')
        result = self.advance(fetch)
        self.assertEqual(result['state'], 'failed')
        self.assertEqual(result['point_count'], 1)
        self.assertEqual(result['source_calls'], 2)

    def test_page_size_and_byte_limits(self):
        for engine, page in [(QueryEngine(self.root / 'rows', max_page_rows=1),
                              Page([point(self.plan.shards[0].start, 1), point(self.plan.shards[0].start, 2)])),
                             (QueryEngine(self.root / 'bytes', max_page_bytes=100),
                              Page([], response_bytes=101))]:
            job = engine.create(self.plan)
            result = engine.advance(job, lambda *a: page, source_fingerprint='national-fixture-v1')
            self.assertEqual(result['state'], 'failed')
            self.assertEqual(result['point_count'], 0)

    def test_total_request_budget_is_persistent(self):
        job = self.engine.create(self.plan, max_source_calls=1)
        result = self.engine.advance(job, lambda s, c, t: Page([]), source_fingerprint='national-fixture-v1')
        self.assertEqual(result['state'], 'budget_exhausted')
        calls = []
        self.engine.advance(job, lambda *a: calls.append(a), source_fingerprint='national-fixture-v1')
        self.assertEqual(calls, [])

    def test_result_pagination_is_stable_and_bounded(self):
        self.advance(lambda s, c, t: Page([point(s.start, 1)]))
        first = self.engine.read(self.job, limit=1)
        second = self.engine.read(self.job, cursor=first['next_cursor'], limit=1)
        self.assertNotEqual(first['points'][0]['time'], second['points'][0]['time'])
        self.assertIsNone(second['next_cursor'])
        with self.assertRaises(ValueError):
            self.engine.read(self.job, limit=10001)

    def test_cancel_is_durable_and_stops_source_access(self):
        self.assertEqual(self.engine.cancel(self.job)['state'], 'cancelled')
        self.engine = QueryEngine(self.root)
        self.assertEqual(self.advance(lambda *a: self.fail('cancelled source called'))['state'], 'cancelled')

    def test_only_one_worker_can_advance_a_job(self):
        def fetch(shard, cursor, timeout):
            with self.assertRaises(RuntimeError):
                self.advance(lambda *a: self.fail('second worker called'))
            return Page([])
        self.assertEqual(self.advance(fetch)['state'], 'succeeded')

    def test_failure_has_stage_and_retry_evidence_without_source_text(self):
        def fetch(*args):
            raise TimeoutError('secret fixture payload')
        result = self.advance(fetch)
        self.assertEqual(result['failure']['stage'], 'source_fetch')
        self.assertEqual(result['failure']['reason'], 'TimeoutError')
        self.assertFalse(result['failure']['remote_cancellation_confirmed'])
        self.assertTrue(result['failure']['explicit_retry_required'])
        self.assertNotIn('secret', str(result))

    def test_dst_range_uses_elapsed_seconds(self):
        p = plan_query('fixture', '2021-11-07T01:30:00-04:00',
                       '2021-11-07T01:30:00-05:00', 1800, 'America/New_York', {})
        self.assertEqual(len(p.shards), 2)
        for shard in p.shards:
            self.assertEqual((datetime.fromisoformat(shard.end).timestamp() -
                              datetime.fromisoformat(shard.start).timestamp()), 1800)

    def test_result_cursor_survives_new_series_arriving(self):
        self.advance(lambda s, c, t: Page([point(s.start, 1, series='z')]), max_calls=1)
        first = self.engine.read(self.job, limit=1)
        self.advance(lambda s, c, t: Page([point(s.start, 2, series='a')]))
        second = self.engine.read(self.job, cursor=first['next_cursor'], limit=1)
        self.assertEqual(second['points'][0]['series'], 'a')
        other = self.engine.create(self.plan)
        with self.assertRaises(ValueError):
            self.engine.read(other, cursor=first['next_cursor'])

    def test_extrema_times_are_merged_across_shards(self):
        result = self.advance(lambda s, c, t: Page([point(s.start, 2 if s.index == 0 else 9)]))
        stats = result['aggregates'][0]
        self.assertEqual(stats['min_time'], '2020-12-31T15:00:00+00:00')
        self.assertEqual(stats['max_time'], '2020-12-31T16:00:00+00:00')

    def test_cancel_during_fetch_does_not_commit_returned_page(self):
        def fetch(s, c, t):
            self.engine.cancel(self.job)
            return Page([point(s.start, 1)])
        result = self.advance(fetch)
        self.assertEqual(result['state'], 'cancelled')
        self.assertEqual(result['point_count'], 0)

    def test_interruption_after_committed_page_resumes_from_checkpoint(self):
        def fetch(s, c, t):
            if c is None:
                return Page([point(s.start, 1)], next_cursor='committed')
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.advance(fetch)
        self.engine = QueryEngine(self.root)
        cursors = []
        def resume(s, c, t):
            cursors.append(c)
            return Page([])
        self.assertEqual(self.advance(resume)['state'], 'failed')
        self.assertEqual(cursors, [])
        result = self.advance(resume, retry_failed=True)
        self.assertEqual(cursors[0], 'committed')
        self.assertEqual(result['state'], 'succeeded')
        self.assertEqual(result['point_count'], 1)

    def test_budget_exhaustion_is_visible_at_the_step_boundary(self):
        job = self.engine.create(self.plan, max_source_calls=1)
        result = self.engine.advance(job, lambda s, c, t: Page([]),
                                     source_fingerprint='national-fixture-v1', max_calls=1)
        self.assertEqual(result['state'], 'budget_exhausted')

    def test_many_series_have_bounded_aggregate_pages(self):
        self.advance(lambda s, c, t: Page([point(s.start, 1, series=str(i)) for i in range(5)]))
        first = self.engine.summary(self.job, aggregate_limit=2)
        self.assertEqual(len(first['aggregates']), 2)
        self.assertEqual(first['aggregate_groups'], 5)
        second = self.engine.summary(self.job, aggregate_limit=2, aggregate_cursor=first['next_aggregate_cursor'])
        self.assertNotEqual(first['aggregates'][0]['series_id'], second['aggregates'][0]['series_id'])
        other = self.engine.create(self.plan)
        with self.assertRaises(ValueError):
            self.engine.summary(other, aggregate_cursor=first['next_aggregate_cursor'])

    def test_completed_job_is_not_refetched(self):
        self.advance(lambda s, c, t: Page([]))
        self.assertEqual(self.advance(lambda *a: self.fail('refetched'))['state'], 'succeeded')


if __name__ == '__main__':
    unittest.main()

class InterruptedMeasurementTests(unittest.TestCase):
    def test_interrupted_dispatch_requires_explicit_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            engine = QueryEngine(directory)
            job = engine.create(plan())
            calls = []
            def fetch(shard, cursor, timeout):
                calls.append(shard.index)
                if len(calls) == 1:
                    raise SystemExit('interrupted during source request')
                return Page([])
            with self.assertRaises(SystemExit):
                engine.advance(job, fetch, source_fingerprint='national-fixture-v1')
            engine = QueryEngine(directory)
            state = engine.summary(job)
            self.assertEqual(state['state'], 'failed')
            self.assertEqual(state['failure']['reason'], 'process_interrupted_outcome_unknown')
            self.assertEqual(state['recent_attempts'][0]['state'], 'unknown')
            self.assertEqual(state['recent_attempts'][0]['shard'], 0)
            self.assertEqual(engine.advance(job, fetch, source_fingerprint='national-fixture-v1')['state'], 'failed')
            self.assertEqual(calls, [0])
            self.assertEqual(engine.advance(job, fetch, source_fingerprint='national-fixture-v1', retry_failed=True)['state'], 'succeeded')
            self.assertEqual(calls, [0, 0, 1])
            self.assertEqual([a['state'] for a in engine.summary(job)['recent_attempts']], ['committed','committed','unknown'])

    def test_recovery_after_commit_does_not_require_a_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            engine = QueryEngine(directory)
            job = engine.create(plan())
            engine.advance(job, lambda *args: Page([]), source_fingerprint='national-fixture-v1')
            with engine._db() as db:
                db.execute("UPDATE jobs SET state='running' WHERE id=?", (job,))
            self.assertEqual(QueryEngine(directory).summary(job)['state'], 'succeeded')

    def test_reserved_but_undispatched_preserves_call_accounting(self):
        with tempfile.TemporaryDirectory() as directory:
            engine = QueryEngine(directory)
            job = engine.create(plan())
            with engine._db() as db:
                db.execute("UPDATE jobs SET state='running',source_calls=1 WHERE id=?", (job,))
                db.execute("INSERT INTO attempts(id,job,shard,state,created,updated) VALUES('a',?,0,'reserved',0,0)", (job,))
            recovered = QueryEngine(directory).summary(job)
            self.assertEqual(recovered['state'], 'paused')
            self.assertEqual(recovered['source_calls'], 1)
            self.assertEqual(recovered['recent_attempts'][0]['state'], 'not_dispatched')

    def test_recovery_does_not_interrupt_live_lock_owner(self):
        import threading
        with tempfile.TemporaryDirectory() as directory:
            engine = QueryEngine(directory)
            job = engine.create(plan())
            started, release = threading.Event(), threading.Event()
            def fetch(shard, cursor, timeout):
                started.set()
                release.wait(5)
                return Page([])
            worker = threading.Thread(target=lambda: engine.advance(job, fetch, source_fingerprint='national-fixture-v1'))
            worker.start()
            try:
                self.assertTrue(started.wait(2))
                other = QueryEngine(directory)
                self.assertEqual(other.summary(job)['state'], 'running')
            finally:
                release.set()
                worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(engine.summary(job)['state'], 'succeeded')

    def test_batched_page_aggregates_and_shard_bindings_persist(self):
        import hashlib, json
        with tempfile.TemporaryDirectory() as directory:
            engine = QueryEngine(directory)
            p = plan()
            job = engine.create(p)
            digest = hashlib.sha256(b'fixture').hexdigest()
            def fetch(shard, cursor, timeout):
                if shard.index == 0:
                    return Page(
                        [
                            Point('s1', shard.start, '3', 'MW', 'valid', {'object_id': 'obj-1'}),
                            Point('s1', '2020-12-31T23:05:00+08:00', '7', 'MW', 'valid', {'object_id': 'obj-2'}),
                            Point('s1', '2020-12-31T23:10:00+08:00', None, 'MW', 'invalid', {'object_id': 'obj-1'}),
                            Point('s2', shard.start, '5', 'kW', 'unknown', {'object_id': 'obj-3'}),
                        ],
                        evidence_id=f'{shard.index}-' + 'a' * 32,
                        evidence_sha256=digest,
                    )
                return Page([Point('s1', shard.start, '10', 'MW', 'valid', {'object_id': 'obj-1'})])
            summary = engine.advance(job, fetch, source_fingerprint='national-fixture-v1')
            self.assertEqual(summary['state'], 'succeeded')
            aggs = {a['series_id']: a for a in summary['aggregates']}
            from decimal import Decimal, localcontext
            with localcontext() as ctx:
                ctx.prec = 50
                expected_mean = str(Decimal('20') / Decimal('3'))
            self.assertEqual((aggs['s1']['count'], aggs['s1']['invalid_count'], aggs['s1']['sum'], aggs['s1']['mean']), (3, 1, '20', expected_mean))
            self.assertEqual((aggs['s1']['min'], aggs['s1']['max']), ('3', '10'))
            self.assertEqual(aggs['s2']['unknown_count'], 1)
            with engine._db() as db:
                row = db.execute('SELECT observed_objects,evidence_sha256 FROM shard_bindings WHERE job=? AND idx=0', (job,)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(json.loads(row['observed_objects']), ['obj-1', 'obj-2'])
            self.assertEqual(row['evidence_sha256'], digest)
