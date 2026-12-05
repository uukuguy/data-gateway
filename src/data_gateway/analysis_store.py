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


class Store:
    def __init__(self, root: Path, namespace: str, max_bytes=32*1024*1024, max_total_bytes=256*1024*1024):
        if not isinstance(namespace, str) or not namespace:
            raise ValueError('namespace required')
        self.namespace = namespace
        self.path = Path(root) / hashlib.sha256(namespace.encode()).hexdigest()
        self.path.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.path, 0o700)
        self.max_bytes, self.max_total_bytes = max_bytes, max_total_bytes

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

    def put(self, kind, data, parents=None):
        for parent in parents or []:
            self.get(parent)
        doc = {'kind': kind, 'data': data, 'parents': list(parents or []), 'created_at': time.time(), 'namespace': self.namespace}
        payload = json.dumps(doc, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
        ref = hashlib.sha256(payload).hexdigest()
        self._write(self._file(ref, '.artifact'), payload)
        return ref

    def get(self, ref, kind=None):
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
