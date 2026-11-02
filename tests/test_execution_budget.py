import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from data_gateway.execution_budget import request_budget, checkpoint, remaining_timeout, run_with_budget
from data_gateway.measurement import SourceError


class ExecutionBudgetTests(unittest.TestCase):
    def test_nested_budget_cannot_extend_deadline_or_hide_cancellation(self):
        with patch('data_gateway.execution_budget.time.monotonic', return_value=10):
            with request_budget(5) as parent:
                with request_budget(100):
                    self.assertEqual(remaining_timeout(200), 5)
                    parent.cancel()
                    with self.assertRaises(SourceError) as error:
                        checkpoint()
                    self.assertEqual(error.exception.reason, 'request_cancelled')
        checkpoint()  # context restored

    def test_expired_budget_never_dispatches_provider(self):
        from data_gateway.providers import ProviderDescriptor, ProviderRegistry
        registry = ProviderRegistry()
        handler = Mock()
        registry.register(ProviderDescriptor('test', 'Test', 'synthetic', 'database'), {'read': handler})
        with patch('data_gateway.execution_budget.time.monotonic', return_value=10) as clock:
            with request_budget(1):
                clock.return_value = 12
                with self.assertRaises(SourceError) as error:
                    registry.execute('test', 'read')
                self.assertEqual(error.exception.reason, 'query_timeout')
        handler.assert_not_called()

    def test_sqlite_interrupts_running_query_with_shared_budget(self):
        from data_gateway.database.drivers import SQLiteDriver
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'synthetic.sqlite'
            sqlite3.connect(path).close()
            with request_budget(.02):
                with self.assertRaises(SourceError) as error:
                    with SQLiteDriver(data_path=path, timeout=20).session() as session:
                        session.read('SELECT sum(x) FROM (WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM n WHERE x<100000000) SELECT x FROM n)')
                self.assertEqual(error.exception.reason, 'query_timeout')

    def test_anyio_cancel_waits_for_cooperative_worker_cleanup(self):
        import anyio
        import threading
        finished = threading.Event()
        started = threading.Event()
        def worker():
            started.set()
            try:
                while True:
                    checkpoint()
                    finished.wait(.001)
            finally:
                finished.set()
        async def main():
            limiter = anyio.CapacityLimiter(1)
            async def invoke():
                await run_with_budget(worker, 5, limiter)
            async with anyio.create_task_group() as group:
                group.start_soon(invoke)
                while not started.is_set():
                    await anyio.sleep(.001)
                group.cancel_scope.cancel()
            self.assertTrue(finished.is_set())
            self.assertEqual(limiter.borrowed_tokens, 0)
        anyio.run(main)

    def test_capacity_queue_expires_without_dispatch(self):
        import anyio
        handler = Mock()
        async def main():
            limiter = anyio.CapacityLimiter(1)
            borrower = object()
            await limiter.acquire_on_behalf_of(borrower)
            try:
                with self.assertRaises(SourceError) as error:
                    await run_with_budget(handler, .02, limiter)
                self.assertEqual(error.exception.reason, 'query_timeout')
                handler.assert_not_called()
            finally:
                limiter.release_on_behalf_of(borrower)
        anyio.run(main)

    def test_jdbc_uses_remaining_budget_and_closes_on_cancel_during_fetch(self):
        from data_gateway.database.drivers import JDBCSession
        connection = Mock()
        statement = connection.prepareStatement.return_value
        rows = statement.executeQuery.return_value
        rows.getMetaData.return_value.getColumnCount.return_value = 0
        with patch('data_gateway.execution_budget.time.monotonic', return_value=10) as clock:
            with request_budget(10) as budget:
                clock.return_value = 17
                def next_row():
                    budget.cancel()
                    return True
                rows.next.side_effect = next_row
                with self.assertRaises(SourceError) as error:
                    JDBCSession(connection, 20).read('SELECT value FROM synthetic')
                self.assertEqual(error.exception.reason, 'request_cancelled')
        statement.setQueryTimeout.assert_called_once_with(3)
        rows.close.assert_called_once()
        statement.close.assert_called_once()

    def test_dmpython_caps_connect_timeout_and_cleans_up_expired_connection(self):
        import json
        from data_gateway.database.drivers import DamengDriver
        module = Mock()
        connection = Mock()
        with tempfile.TemporaryDirectory() as directory:
            credentials = Path(directory) / 'fixture.json'
            credentials.write_text(json.dumps({'server':'synthetic.invalid','port':5236,'user':'test','password':'fake'}))
            with patch.dict('sys.modules', {'dmPython':module}), patch('sys.platform', 'linux'):
                with patch('data_gateway.execution_budget.time.monotonic', return_value=10) as clock:
                    with request_budget(10):
                        clock.return_value = 17
                        def connect(**kwargs):
                            clock.return_value = 21
                            return connection
                        module.connect.side_effect = connect
                        with self.assertRaises(SourceError) as error:
                            with DamengDriver(credentials, timeout=20).session():
                                self.fail('Expired connection must not be handed to query code')
                        self.assertEqual(error.exception.reason, 'query_timeout')
        self.assertEqual(module.connect.call_args.kwargs['connection_timeout'], 3)
        connection.rollback.assert_called_once()
        connection.close.assert_called_once()


    def test_deadline_crossed_during_timeout_read_never_returns_negative(self):
        with patch('data_gateway.execution_budget.time.monotonic',side_effect=[0,.99,1.01]):
            with request_budget(1):
                with self.assertRaises(SourceError) as error:remaining_timeout(30)
                self.assertEqual(error.exception.reason,'query_timeout')
