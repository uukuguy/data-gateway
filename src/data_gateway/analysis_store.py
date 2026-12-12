"""Bounded private artifact store and explicitly advanced durable jobs.

A running job belongs to the process that set it running. Reading a job whose
owner is gone marks it interrupted, preserving progress. Cancellation is final.
"""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import threading
from functools import wraps
import uuid


class ReferenceError(ValueError):
    """Invalid, unavailable, or corrupt private reference."""


def _token(pid):
    # Linux exposes a stable process start time; macOS reads kinfo_proc via sysctl.
    try:
        return Path('/proc/%d/stat' % pid).read_text().split(') ', 1)[1].split()[19]
    except (OSError, IndexError):
        if sys.platform == 'darwin':
            try:
                import ctypes
                import struct
                libc = ctypes.CDLL('libc.dylib')
                mib = (ctypes.c_int * 4)(1, 14, 1, int(pid))
                size = ctypes.c_size_t(0)
                if libc.sysctl(mib, 4, None, ctypes.byref(size), None, 0) == 0 and size.value >= 16:
                    buf = ctypes.create_string_buffer(size.value)
                    if libc.sysctl(mib, 4, buf, ctypes.byref(size), None, 0) == 0 and size.value >= 16:
                        sec, usec = struct.unpack_from('ql', buf, 0)
                        if sec or usec:
                            return f'{sec}.{usec}'
            except (OSError, ValueError, TypeError, AttributeError):
                pass
            try:
                result = subprocess.run(['ps', '-p', str(pid), '-o', 'lstart='], capture_output=True, text=True, timeout=1, check=False)
                return result.stdout.strip() or None
            except (OSError, subprocess.TimeoutExpired):
                pass
        return None


_self_identity = (None, None)


def _process_token(pid):
    """Only our own process start identity is immutable for this interpreter.

    Foreign PIDs can be reused, and a fork has a different PID. Unknown tokens
    are retried rather than permanently disabling the identity comparison.
    """
    global _self_identity
    if pid != os.getpid():
        return _token(pid)
    if _self_identity[0] == pid:
        return _self_identity[1]
    token = _token(pid)
    if token is not None:
        _self_identity = (pid, token)
    return token


def _alive(pid, token):
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    current = _process_token(pid)
    return not (token is not None and current is not None and token != current)


def _reference_synchronized(function):
    @wraps(function)
    def wrapper(self, *args, **kwargs):
        with self._reference_guard():
            return function(self, *args, **kwargs)
    return wrapper


class Store:
    def __init__(self, root: Path, namespace: str, max_bytes=32*1024*1024, max_total_bytes=256*1024*1024):
        if not isinstance(namespace, str) or not namespace:
            raise ValueError('namespace required')
        self.namespace = namespace
        self.path = Path(root) / hashlib.sha256(namespace.encode()).hexdigest()
        self.path.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.path, 0o700)
        self.max_bytes, self.max_total_bytes = max_bytes, max_total_bytes
        self._reference_mutex = threading.RLock()
        self._reference_local = threading.local()

    @contextlib.contextmanager
    def _lock(self, name, blocking=True):
        fd = os.open(self.path / (name + '.lock'), os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            except BlockingIOError as exc:
                raise RuntimeError('job is locked') from exc
            yield
        finally:
            os.close(fd)

    @contextlib.contextmanager
    def _reference_guard(self):
        with self._reference_mutex:
            depth = getattr(self._reference_local, 'depth', 0)
            if depth:
                self._reference_local.depth = depth + 1
                try:
                    yield
                finally:
                    self._reference_local.depth -= 1
            else:
                with self._lock('references'):
                    self._reference_local.depth = 1
                    try:
                        yield
                    finally:
                        self._reference_local.depth = 0

    @contextlib.contextmanager
    def pin_dataset(self, ref):
        """Protect a continuation and its ancestors without holding the store across I/O."""
        if ref is None:
            yield
            return
        with self._reference_guard():
            try:
                handle = self._file(ref, '.artifact').open('rb')
            except FileNotFoundError as exc:
                raise ReferenceError('reference unavailable') from exc
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_SH)
            except BaseException:
                handle.close()
                raise
        with handle:
            yield

    @_reference_synchronized
    def collect_expired_production_pages(self, ttl_seconds, *, now=None, protected_refs=()):
        """Collect expired unreferenced page artifacts. All other files are roots."""
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, (int, float)) or ttl_seconds <= 0:
            raise ValueError('positive retention required')
        now = time.time() if now is None else now
        files = [p for p in self.path.iterdir() if p.suffix in ('.artifact', '.job', '.exploration')]
        documents = {}
        candidates = set()
        for path in files:
            try:
                data = json.loads(self._read(path))
                if not isinstance(data, dict) or data.get('namespace') != self.namespace:
                    raise ValueError('namespace mismatch')
                if path.suffix == '.artifact':
                    if hashlib.sha256(self._read(path)).hexdigest() != path.stem:
                        raise ValueError('artifact digest mismatch')
                    if (data.get('kind') == 'dataset' and isinstance(data.get('data'), dict)
                            and data['data'].get('_format') == 'production-delta/1'
                            and isinstance(data.get('created_at'), (int, float))
                            and data['created_at'] + ttl_seconds <= now):
                        with path.open('rb') as page:
                            try:
                                fcntl.flock(page.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                            except BlockingIOError:
                                pass  # In flight. Treat this document as a root.
                            else:
                                candidates.add(path.stem)
                documents[path] = data
            except (ValueError, OSError, TypeError) as exc:
                raise ReferenceError('cannot safely collect with unreadable store documents') from exc
        def refs(value):
            if isinstance(value, dict):
                for item in value.values():
                    yield from refs(item)
            elif isinstance(value, list):
                for item in value:
                    yield from refs(item)
            elif isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value):
                yield value
        reachable = set()
        pending = list(protected_refs)
        by_ref = {p.stem: doc for p, doc in documents.items() if p.suffix == '.artifact'}
        for path, doc in documents.items():
            if path.suffix != '.artifact' or path.stem not in candidates:
                pending.extend(refs(doc))
        while pending:
            ref = pending.pop()
            if ref in reachable:
                continue
            reachable.add(ref)
            if ref in by_ref:
                pending.extend(refs(by_ref[ref]))
        removed = []
        for ref in candidates - reachable:
            self._file(ref, '.artifact').unlink()
            removed.append(ref)
        return {'removed': len(removed), 'references': sorted(removed)}

    def _file(self, ref, suffix):
        if not isinstance(ref, str) or not re.fullmatch(r'[0-9a-f]{64}', ref):
            raise ReferenceError('invalid reference')
        return self.path / (ref + suffix)

    def _read(self, path):
        try:
            with path.open('rb') as f:
                data = f.read(self.max_bytes + 1)
        except FileNotFoundError as exc:
            raise ReferenceError('reference unavailable') from exc
        if len(data) > self.max_bytes:
            raise ReferenceError('stored document exceeds size limit')
        return data

    @_reference_synchronized
    def _write(self, path, payload, job_limit=False):
        if len(payload) > self.max_bytes:
            raise ValueError('document exceeds size limit')
        with self._lock('budget'):
            files = [p for p in self.path.iterdir() if p.suffix in ('.artifact', '.job', '.exploration')]
            if job_limit and sum(p.suffix == '.job' for p in files) >= 1000:
                raise ValueError('job limit exceeded')
            total = sum(p.stat().st_size for p in files)
            previous = path.stat().st_size if path.exists() else 0
            if total - previous + len(payload) > self.max_total_bytes:
                raise ValueError('storage budget exceeded')
            fd, name = tempfile.mkstemp(dir=self.path)
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, 'wb') as f:
                    f.write(payload); f.flush(); os.fsync(f.fileno())
                os.replace(name, path)
            finally:
                if os.path.exists(name): os.unlink(name)

    @_reference_synchronized
    def put(self, kind, data, parents=None):
        for parent in parents or []:
            self.get(parent)
        doc = {'kind': kind, 'data': data, 'parents': list(parents or []), 'created_at': time.time(), 'namespace': self.namespace}
        payload = json.dumps(doc, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
        ref = hashlib.sha256(payload).hexdigest()
        self._write(self._file(ref, '.artifact'), payload)
        return ref

    def _get_artifact(self, ref, kind=None):
        payload = self._read(self._file(ref, '.artifact'))
        if hashlib.sha256(payload).hexdigest() != ref:
            raise ReferenceError('corrupt artifact')
        try:
            doc = json.loads(payload)
        except (ValueError, UnicodeError) as exc:
            raise ReferenceError('corrupt artifact') from exc
        if doc.get('namespace') != self.namespace or (kind is not None and doc.get('kind') != kind):
            raise ReferenceError('artifact mismatch')
        return dict(doc, ref=ref)

    @_reference_synchronized
    def get(self, ref, kind=None):
        doc = self._get_artifact(ref, kind)
        data = doc.get('data')
        if doc.get('kind') != 'dataset' or not isinstance(data, dict) or data.get('_format') != 'production-delta/1':
            return doc
        metadata = data['metadata']
        chunks, seen = [], set()
        current = doc
        while current['data'].get('_format') == 'production-delta/1':
            current_ref = current['ref']
            if current_ref in seen or len(seen) >= 50001:
                raise ReferenceError('invalid dataset chain')
            seen.add(current_ref)
            chunks.append(current['data']['rows'])
            previous = current['data'].get('previous')
            if previous is None:
                current = None
                break
            current = self._get_artifact(previous, 'dataset')
        rows = [] if current is None else list(current['data']['rows'])
        for chunk in reversed(chunks):
            rows.extend(chunk)
        if len(rows) != data['row_count'] or len(rows) > 50000:
            raise ReferenceError('invalid dataset row count')
        return dict(doc, data={'rows': rows, 'metadata': metadata})

    @_reference_synchronized
    def get_dataset_head(self, ref):
        doc = self._get_artifact(ref, 'dataset')
        data = doc['data']
        if data.get('_format') == 'production-delta/1':
            return {'metadata': data['metadata'], 'row_count': data['row_count'],
                    'valid_count': data['valid_count']}
        rows = data['rows']
        return {'metadata': data['metadata'], 'row_count': len(rows),
                'valid_count': sum(bool(row.get('valid')) for row in rows)}

    @_reference_synchronized
    def put_dataset_page(self, rows, metadata, previous, query_ref):
        # One immutable document is both the page and its manifest. os.replace
        # publishes the complete page and continuation atomically.
        self._get_artifact(query_ref, 'production_query')
        head = self.get_dataset_head(previous) if previous else {'row_count': 0, 'valid_count': 0}
        count = head['row_count'] + len(rows)
        if count > 50000:
            raise ValueError('Production artifact budget exceeded')
        data = {'_format': 'production-delta/1', 'previous': previous, 'rows': rows,
                'row_count': count, 'valid_count': head['valid_count'] + sum(bool(r.get('valid')) for r in rows),
                'metadata': metadata}
        doc = {'kind': 'dataset', 'data': data, 'parents': [query_ref] + ([previous] if previous else []),
               'created_at': time.time(), 'namespace': self.namespace}
        payload = json.dumps(doc, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
        ref = hashlib.sha256(payload).hexdigest()
        try:
            self._write(self._file(ref, '.artifact'), payload)
        except ValueError as exc:
            if str(exc) != 'storage budget exceeded':
                raise
            # Retry once after reclaiming pages older than seven days. The
            # branch being extended is pinned even when its TTL has elapsed.
            self.collect_expired_production_pages(7 * 86400, protected_refs=[previous] if previous else [])
            self._write(self._file(ref, '.artifact'), payload)
        return ref, data

    def create_job(self, plan_ref):
        self.get(plan_ref, kind='plan')
        ref = uuid.uuid4().hex + uuid.uuid4().hex
        job = {'job_ref': ref, 'plan_ref': plan_ref, 'state': 'queued', 'next_step': 0, 'outputs': {}, 'created_at': time.time(), 'namespace': self.namespace}
        self._save_job(job, job_limit=True)
        return job

    def _save_job(self, job, job_limit=False):
        self._write(self._file(job['job_ref'], '.job'), json.dumps(job, sort_keys=True, allow_nan=False).encode(), job_limit)

    def _load_job(self, ref):
        try:
            job = json.loads(self._read(self._file(ref, '.job')))
            if job.get('job_ref') != ref or job.get('namespace') != self.namespace:
                raise ReferenceError('job mismatch')
            return job
        except (ValueError, UnicodeError, AttributeError) as exc:
            if isinstance(exc, ReferenceError): raise
            raise ReferenceError('corrupt job') from exc

    def _recover(self, job):
        if job['state'] == 'running' and not _alive(job.get('owner_pid'), job.get('owner_token')):
            job['state'] = 'interrupted'
            self._save_job(job)
        return job

    def get_job(self, ref):
        self._load_job(ref)
        with self._lock('update-' + ref):
            return self._recover(self._load_job(ref))

    def update_job(self, ref, **changes):
        self._load_job(ref)
        with self._lock('update-' + ref):
            job = self._recover(self._load_job(ref))
            if any(k in changes for k in ('job_ref', 'namespace', 'plan_ref', 'created_at', 'owner_pid', 'owner_token')):
                raise ValueError('immutable job field')
            old, new = job['state'], changes.get('state', job['state'])
            if old == 'cancelled': return job
            allowed = {'queued': {'queued', 'running', 'cancelled', 'failed'}, 'running': {'running', 'queued', 'succeeded', 'failed', 'cancelled', 'interrupted'}, 'interrupted': {'interrupted', 'running', 'cancelled'}, 'succeeded': {'succeeded'}, 'failed': {'failed'}}
            if new not in allowed.get(old, set()): raise ValueError('invalid job state transition')
            if old in ('succeeded', 'failed') and changes: raise ValueError('terminal job')
            if new == 'running' and old != 'running':
                job['owner_pid'], job['owner_token'] = os.getpid(), _process_token(os.getpid())
            job.update(changes)
            self._save_job(job)
            return job

    def cancel_job(self, ref):
        self._load_job(ref)
        with self._lock('update-' + ref):
            job = self._recover(self._load_job(ref))
            if job['state'] not in ('succeeded', 'failed', 'cancelled'):
                job['state'] = 'cancelled'
                self._save_job(job)
            return job

    @contextlib.contextmanager
    def exclusive_job(self, ref):
        self.get_job(ref)
        with self._lock('job-' + ref, blocking=False):
            yield
