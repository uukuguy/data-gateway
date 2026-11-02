"""Bounded inspection submission; expensive work uses the existing model job queue."""
import json
import os
import time
import uuid

from .electrical_structure import digest
from .measurement import SourceError
from .model_job_progress import ModelJobProgress, job_response
from .model_source_cache import file_lock


class ModelInspections:
    def __init__(self, models):
        self.models = models

    def submit(self, args):
        m = self.models
        key = digest({'type': 'inspection-v1', 'capture': m.source_captures.key(args), 'request': args,
                      'profile': m._demo_profile()})
        index = m.root / (key + '.inspection.json')
        with file_lock(m.root / (key + '.inspection.lock')), m.lock:
            if index.exists():
                ref = json.loads(index.read_text())['job_ref']
                previous = m.job(ref)
                if previous['state'] in {'queued', 'running'} or previous['expires_at'] > time.time():
                    return {**previous, 'cache_hit': previous['state'] == 'succeeded'}
            if len(m.pending) >= 4:
                raise SourceError('model_queue_full', 'Model queue is full; inspect active jobs before submitting more work')
            ref = digest([key, uuid.uuid4().hex])
            scope = args['scope_id']
            scope_key = 'source-grid:' + scope['object_id'] if isinstance(scope, dict) else scope
            job = {'job_ref': ref, 'task_type': 'model_inspection', 'model_ref': 'grid:' + scope_key,
                   'owner_pid': os.getpid(), 'state': 'queued', 'stage': 'queued', 'request': args,
                   'created_at': time.time(), 'expires_at': time.time()+m.ttl_seconds, 'cache_hit': False}
            m._save(m.root / (ref + '.job.json'), job)
            m._save(index, {'job_ref': ref})
            m.pending.add(ref)
            m.executor.submit(self._run, ref, args)
            return job_response(job)

    def _run(self, ref, args):
        m = self.models
        progress = ModelJobProgress(m, ref)
        try:
            source = m._extract(args, progress=progress)
            baseline, cached = source['baseline'], source['source_cache']
            progress('checking_readiness')
            data = m._prepare(source, args)
            if time.monotonic()-progress.started > m.timeout:
                raise SourceError('model_inspection_timeout', 'Inspection exceeded its cooperative time budget')
            inspection = {k: data[k] for k in ['scope', 'scope_ref', 'source_snapshot', 'selection', 'counts', 'quality'] if k in data}
            inspection.update(**baseline, source_cache=cached)
            progress.finish('succeeded', inspection=inspection)
        except Exception as exc:
            progress.finish('failed', failed_stage=progress.stage,
                            error={'reason': getattr(exc, 'reason', 'model_inspection_failed'),
                                   'message': str(exc)[:500] if isinstance(exc, (SourceError, ValueError)) else 'Model inspection failed'})
        finally:
            with m.lock:
                m.pending.discard(ref)
