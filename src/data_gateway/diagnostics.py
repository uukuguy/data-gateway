"""Task-correlated, bounded operational events. Never stores request/response payloads."""
import argparse
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re
import time
from threading import Lock
from uuid import uuid4

_sink = ContextVar('gateway_diagnostic_sink', default=None)
_context = ContextVar('gateway_diagnostic_trace', default=None)


SAFE_EXCEPTION_TYPES = frozenset({
    "Exception", "ValueError", "TypeError", "TimeoutError", "OSError", "ConnectionError",
    "CancelledError", "SourceError", "BridgeError", "ToolError", "RuntimeError",
    "HTTPStatusError", "RequestError", "ReadTimeout", "ConnectTimeout", "ValidationError",
    "ExceptionGroup", "BaseExceptionGroup",
})


def exception_kinds(error):
    """Store a bounded cause chain of class categories without messages or stacks."""
    result, seen = [], set()
    while error is not None and len(result) < 4 and id(error) not in seen:
        seen.add(id(error))
        name = type(error).__name__
        result.append(name if name in SAFE_EXCEPTION_TYPES else "Exception")
        cause = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
        if cause is None and isinstance(error, BaseExceptionGroup) and len(error.exceptions) == 1:
            cause = error.exceptions[0]
        error = cause
    return result


def current_trace():
    return dict(_context.get() or {})


def capture_caller():
    """Copy the caller's diagnostic context so another task can restore it."""
    return current_trace(), _sink.get()


@contextmanager
def use_trace(trace, sink):
    """Apply a captured caller context inside the task that performs the work."""
    context_token = _context.set(trace or None)
    sink_token = _sink.set(sink)
    try:
        yield
    finally:
        _context.reset(context_token)
        _sink.reset(sink_token)


def identifier(value):
    return value if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', value) else None


# Native error objects are provider-controlled. Do not log arbitrary strings,
# messages or scopes even when they happen to look like identifiers.
_NATIVE_REASONS = frozenset({
    'source_instance_mismatch', 'service_instance_mismatch',
    'data_environment_mismatch', 'data_environment_unknown',
    'read_constraints_required', 'query_ref_required', 'invalid_request', 'service_busy', 'source_error', 'source_response_limit',
    'source_revision_mismatch', 'source_revision_unavailable', 'schema_unavailable', 'schema_recheck_failed',
    'source_changed', 'source_not_connected', 'query_timeout', 'source_timeout',
    'database_read_error', 'request_cancelled', 'snapshot_incomplete', 'snapshot_mismatch',
    'object_not_found', 'metric_object_binding_unverified', 'relation_field_missing',
    'region_binding_mismatch', 'region_catalog_limit', 'region_hierarchy_cycle',
    'region_identity_ambiguous', 'region_order_unverified', 'region_outside_state_grid',
    'region_root_missing', 'region_scope_changed', 'region_source_changed', 'region_source_missing',
})


_DISCARDED_QUERY_CODES = {
    'source_changed': 'query_rows_discarded_source_changed',
    'schema_recheck_failed': 'query_rows_discarded_schema_unverified',
}


def business_error_code(packet):
    gaps = packet.get('gaps')
    if isinstance(gaps, list) and gaps and isinstance(gaps[0], dict):
        code = identifier(gaps[0].get('reason'))
        # A free-form gap alone cannot establish a completed query.
        return None if code in _DISCARDED_QUERY_CODES.values() or code == "field_context_changed" else code
    error = packet.get('error')
    if packet.get('status') == 'error' and isinstance(error, dict):
        reason = identifier(error.get('reason'))
        scope = error.get('scope')
        if (reason in _DISCARDED_QUERY_CODES and packet.get('data') == {}
                and isinstance(scope, dict) and scope.get('executed') is True
                and scope.get('rows_discarded') is True and scope.get('source_accessed') is not False):
            return _DISCARDED_QUERY_CODES[reason]
        if (reason == 'field_context_changed' and packet.get('data') == {}
                and isinstance(scope, dict) and scope.get('executed') is False
                and scope.get('path') == '/request/expected_field_context_sha256'):
            return reason
        if (reason == 'invalid_request' and isinstance(scope, dict)
                and scope.get('path') == '/expected_query_ref'
                and scope.get('executed') is False
                and scope.get('next_action') == 'prepare_again'):
            return 'query_ref_mismatch'
        if reason in _NATIVE_REASONS:
            return reason
    return None


class Diagnostics:
    def __init__(self, path, max_bytes=10_000_000, backups=5):
        self.path = Path(path)
        self.handler = None
        self.write_failures = 0
        self.active = 0
        self.counter_lock = Lock()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.handler = RotatingFileHandler(self.path, maxBytes=max_bytes, backupCount=backups, encoding='utf-8')
            self.path.chmod(0o600)
        except OSError:
            self.write_failures += 1
            logging.getLogger('data_gateway').error('Diagnostic file unavailable')

    def close(self):
        if self.handler is not None:
            self.handler.close()

    def __del__(self):
        self.close()

    def emit(self, trace, event, **fields):
        if self.handler is None:
            return
        row = {**trace, 'event': event, 'at': datetime.now(timezone.utc).isoformat(), **fields}
        record = logging.LogRecord('diagnostics', logging.INFO, '', 0,
                                   json.dumps(row, ensure_ascii=False), (), None)
        # Handler lock serializes rotation and writes across request threads.
        self.handler.acquire()
        try:
            if self.handler.shouldRollover(record):
                self.handler.doRollover()
            self.handler.stream.write(record.getMessage() + '\n')
            self.handler.flush()
            self.path.chmod(0o600)
        except OSError:
            self.write_failures += 1
            logging.getLogger('data_gateway').error('Diagnostic write failed; count=%d', self.write_failures)
        finally:
            self.handler.release()

    @contextmanager
    def call(self, tool, metadata=None):
        metadata = metadata or {}
        task = identifier(metadata.get('task_id'))
        run = identifier(metadata.get('run_id'))
        trace = {'request_id': uuid4().hex, 'span_id': uuid4().hex,
                 'task_id': task, 'run_id': run,
                 'parent_span_id': identifier(metadata.get('parent_span_id')),
                 'trace_id': identifier(metadata.get('trace_id')) or task or uuid4().hex,
                 'chain_scope': 'task_correlated' if task and run else 'gateway_only', 'tool': tool}
        client_call = identifier(metadata.get('client_call_id') or metadata.get('call_id'))
        if client_call:trace['client_call_id']=client_call
        token = _context.set(trace)
        sink_token = _sink.set(self)
        started = time.monotonic()
        self.emit(trace, 'started')
        with self.counter_lock:
            self.active += 1
        try:
            yield trace
        except BaseException as exc:
            self.emit(trace, 'finished', status='cancelled' if type(exc).__name__ in {'CancelledError','Cancelled'} else 'failed',
                      error_code=getattr(exc,'reason',None), error_type=type(exc).__name__,
                      exception_chain=exception_kinds(exc), elapsed_ms=round((time.monotonic()-started)*1000, 3))
            raise
        finally:
            with self.counter_lock:
                self.active -= 1
            _context.reset(token)
            _sink.reset(sink_token)

    def finish(self, trace, status, elapsed_ms=None, *, error_code=None):
        self.emit(trace, 'finished', status=status, elapsed_ms=elapsed_ms, error_code=error_code)



@contextmanager
def span(stage):
    if stage in {"database.read", "source.read"}:
        from .platform_execution import source_read
        source_read()
    sink = _sink.get()
    parent = current_trace()
    fields = {}
    if sink is None or not parent:
        yield fields
        return
    trace = {**parent, 'parent_span_id': parent['span_id'], 'span_id': uuid4().hex, 'stage': stage}
    token = _context.set(trace)
    started = time.monotonic()
    sink.emit(trace, 'started')
    try:
        yield fields
    except BaseException as exc:
        reason = getattr(exc, 'reason', None)
        cancelled = reason == 'request_cancelled' or type(exc).__name__ in {'CancelledError', 'Cancelled'}
        # An exception replaces a business status recorded before the failure.
        fields.pop('status', None)
        fields.pop('error_code', None)
        sink.emit(trace, 'finished', status='cancelled' if cancelled else 'failed', error_type=type(exc).__name__,
                  exception_chain=exception_kinds(exc),
                  error_code=reason or ('request_cancelled' if cancelled else None),
                  elapsed_ms=round((time.monotonic()-started)*1000, 3), **fields)
        raise
    else:
        # status ok means the block returned. Callers set status when the packet is a business error.
        status = fields.pop('status', 'ok')
        sink.emit(trace, 'finished', status=status, elapsed_ms=round((time.monotonic()-started)*1000, 3), **fields)
    finally:
        _context.reset(token)


def traced_read(function):
    from functools import wraps
    @wraps(function)
    def wrapped(self, sql, parameters=(), max_rows=1000):
        from .execution_budget import checkpoint
        with span('database.read') as details:
            checkpoint()
            rows = function(self, sql, parameters, max_rows)
            checkpoint()
            details['row_count'] = len(rows)
            return rows
    return wrapped


def main():
    parser = argparse.ArgumentParser(description='Read bounded gateway task timelines; no payloads.')
    parser.add_argument('--path', type=Path, required=True)
    parser.add_argument('--task-id', required=True)
    parser.add_argument('--run-id')
    parser.add_argument('--summary-only', action='store_true', help='Show task diagnostics without individual span records')
    args = parser.parse_args()
    rows = []
    files = sorted(args.path.parent.glob(args.path.name + '.*'), reverse=True) + [args.path]
    for path in files[:6]:
        if not path.is_file():
            continue
        with path.open() as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict):
                    continue
                if row.get('task_id') == args.task_id and (not args.run_id or row.get('run_id') == args.run_id):
                    rows.append(row)
                    if len(rows) >= 10000:
                        break
        if len(rows) >= 10000:
            break
    from .diagnostic_summary import summarize
    rows.sort(key=lambda r: str(r.get('at', '')))
    summary = summarize(rows, limit_reached=len(rows) >= 10000)
    if args.summary_only:
        print(json.dumps({'task_id': args.task_id, 'run_id': args.run_id, 'summary': summary}, ensure_ascii=False, indent=2))
        return
    calls = {}
    for row in rows:
        calls.setdefault(row.get('span_id', row['request_id']), {}).update(row)
    for row in calls.values():
        if row['event'] != 'finished':
            row['status'] = 'incomplete'
    print(json.dumps({'task_id': args.task_id, 'calls': list(calls.values()),
                      'scope': 'gateway_observed_calls_only', 'summary': summary, 'limit_reached': len(rows) >= 10000}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
