"""Bounded optional process isolation for one Linux dmPython transaction."""
import multiprocessing
import threading
from contextlib import contextmanager
from time import monotonic

from data_gateway.source_errors import SourceError
from data_gateway.execution_budget import remaining_timeout

_CAPACITY = threading.BoundedSemaphore(16)


def _worker(pipe, config, connect_timeout):
    connection = None
    try:
        import dmPython
        connection = dmPython.connect(**config, autoCommit=False, connection_timeout=max(1, int(connect_timeout)))
        cursor = connection.cursor()
        try:
            cursor.execute('SET TRANSACTION READ ONLY')
        finally:
            cursor.close()
        pipe.send(('ready', None))
        from grid_database.database.drivers import DBAPISession
        session = DBAPISession(connection)
        while True:
            method, arguments = pipe.recv()
            if method == 'close':
                connection.rollback()
                connection.close()
                connection = None
                pipe.send(('closed', None))
                break
            try:
                pipe.send(('result', session.read(*arguments)))
            except Exception as exc:
                if isinstance(exc, SourceError):
                    pipe.send(('source_error', (exc.reason, 'Database source operation failed')))
                elif isinstance(exc, ValueError):
                    pipe.send(('value_error', str(exc)))
                else:
                    pipe.send(('error', None))
    except BaseException:
        try:
            pipe.send(('error', None))
        except (BrokenPipeError, EOFError, OSError):
            pass
    finally:
        if connection is not None:
            try:
                connection.rollback()
            finally:
                connection.close()
        pipe.close()


class IsolatedSession:
    def __init__(self, process, pipe, timeout):
        self.process, self.pipe, self.timeout = process, pipe, timeout

    def _receive(self):
        if not self.pipe.poll(remaining_timeout(self.timeout)):
            raise SourceError('query_timeout', 'Database worker timed out; remote cancellation is unverified')
        try:
            kind, data = self.pipe.recv()
        except (EOFError, OSError):
            raise SourceError('source_not_connected', 'Database worker exited unexpectedly') from None
        if kind == 'source_error':
            raise SourceError(*data)
        if kind == 'value_error':
            raise ValueError(data)
        if kind == 'error':
            raise SourceError('database_read_error', 'Database worker operation failed')
        return kind, data

    def read(self, sql, parameters=(), max_rows=1000):
        if not sql.lstrip().upper().startswith('SELECT '):
            raise ValueError('Only generated SELECT statements are supported')
        from data_gateway.platform_execution import source_read
        source_read()
        try:
            self.pipe.send(('read', (sql, tuple(parameters), max_rows)))
        except (BrokenPipeError, EOFError, OSError):
            raise SourceError('source_not_connected', 'Database worker exited unexpectedly') from None
        kind, data = self._receive()
        if kind != 'result':
            raise SourceError('database_read_error', 'Unexpected database worker response')
        return data


@contextmanager
def isolated_session(config, timeout):
    started = monotonic()
    if not _CAPACITY.acquire(timeout=remaining_timeout(timeout)):
        raise SourceError('query_timeout', 'Database worker capacity wait exceeded budget')
    process = pipe = None
    session = None
    closed = False
    try:
        context = multiprocessing.get_context('spawn')
        pipe, child = context.Pipe()
        try:
            process = context.Process(target=_worker, args=(child, config, remaining_timeout(timeout)))
            process.start()
        finally:
            child.close()
        session = IsolatedSession(process, pipe, max(0.001, timeout - (monotonic() - started)))
        kind, _ = session._receive()
        if kind != 'ready':
            raise SourceError('database_read_error', 'Database worker initialization failed')
        yield session
        if process.is_alive():
            pipe.send(('close', ()))
            kind, _ = session._receive()
            if kind != 'closed':
                raise SourceError('database_read_error', 'Database worker cleanup failed')
            closed = True
    finally:
        if not closed and pipe is not None and process is not None and process.pid is not None and process.is_alive():
            try:
                pipe.send(('close', ()))
                if pipe.poll(0.1):
                    pipe.recv()
            except (BrokenPipeError, EOFError, OSError):
                pass
        if pipe is not None:
            pipe.close()
        if process is not None and process.pid is not None:
            if process.is_alive():
                process.terminate()
            process.join(timeout=1)
            if process.is_alive():
                process.kill()
                process.join(timeout=1)
            process.close()
        _CAPACITY.release()
