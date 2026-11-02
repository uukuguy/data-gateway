import json
from pathlib import Path
import tempfile
import unittest

import anyio
from data_gateway.diagnostics import Diagnostics
from data_gateway.execution_budget import run_with_budget
from data_gateway.measurement import SourceError


class BudgetDiagnosticsTests(unittest.TestCase):
    def test_queue_timeout_is_correlated_and_does_not_claim_source_execution(self):
        async def scenario(sink):
            limiter = anyio.CapacityLimiter(1)
            holder = object()
            await limiter.acquire_on_behalf_of(holder)
            try:
                with sink.call('query_source_records', {'task_id':'task-1','run_id':'run-1'}) as trace:
                    with self.assertRaises(SourceError):
                        await run_with_budget(lambda: self.fail('must not execute'), .01, limiter)
                    sink.finish(trace, 'error')
            finally:
                limiter.release_on_behalf_of(holder)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'trace.jsonl'
            sink = Diagnostics(path)
            anyio.run(scenario, sink)
            sink.close()
            rows = [json.loads(line) for line in path.read_text().splitlines()]
        end = next(r for r in rows if r.get('stage')=='execution.budget' and r['event']=='finished')
        self.assertEqual(end['error_code'], 'query_timeout')
        self.assertFalse(end['worker_started'])
        self.assertGreater(end['queue_wait_ms'], 0)
        self.assertEqual(end['task_id'], 'task-1')
        self.assertEqual(end['run_id'], 'run-1')

    def test_provider_identified_without_arguments_or_response(self):
        from data_gateway.contracts import result
        from data_gateway.providers import ProviderDescriptor, ProviderRegistry
        registry = ProviderRegistry()
        registry.register(ProviderDescriptor('fixture', 'Fixture', 'synthetic', 'database'),
                          {'read':lambda:result('ok', {'private':'never-log-payload'})})
        async def scenario(sink):
            with sink.call('query_source_records') as trace:
                await run_with_budget(lambda: registry.execute('fixture','read'), 1, anyio.CapacityLimiter(1))
                sink.finish(trace, 'ok')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'trace.jsonl'
            sink = Diagnostics(path)
            anyio.run(scenario, sink)
            sink.close()
            raw = path.read_text()
            rows = [json.loads(line) for line in raw.splitlines()]
        budget = next(r for r in rows if r.get('stage')=='execution.budget' and r['event']=='finished')
        provider = next(r for r in rows if r.get('stage')=='provider.execute' and r['event']=='finished')
        self.assertTrue(budget['worker_started'])
        self.assertEqual(provider['provider_id'], 'fixture')
        self.assertEqual(provider['operation'], 'read')
        self.assertEqual(provider['parent_span_id'], budget['span_id'])
        self.assertNotIn('never-log-payload', raw)

    def test_cancelled_worker_retains_budget_and_cancel_status(self):
        import threading
        from data_gateway.execution_budget import checkpoint
        started = threading.Event()
        finished = threading.Event()
        def worker():
            started.set()
            try:
                while True:
                    checkpoint()
                    finished.wait(.001)
            finally:
                finished.set()
        async def scenario(sink):
            async def invoke():
                with sink.call('query_source_records'):
                    await run_with_budget(worker, 5, anyio.CapacityLimiter(1))
            async with anyio.create_task_group() as group:
                group.start_soon(invoke)
                while not started.is_set():
                    await anyio.sleep(.001)
                group.cancel_scope.cancel()
            self.assertTrue(finished.is_set())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'trace.jsonl'
            sink = Diagnostics(path)
            anyio.run(scenario, sink)
            sink.close()
            rows = [json.loads(line) for line in path.read_text().splitlines()]
        end = next(r for r in rows if r.get('stage')=='execution.budget' and r['event']=='finished')
        self.assertEqual(end['status'], 'cancelled')
        self.assertEqual(end['error_code'], 'request_cancelled')
        self.assertTrue(end['worker_started'])
        self.assertTrue(end['cancellation_requested'])
        self.assertGreater(end['remaining_budget_ms'], 0)
