"""Durable delivery of explicit prepared queries, without inventing source bindings."""
import contextvars
import logging
import threading
from pathlib import Path

from data_gateway.analysis_store import Store
from data_gateway.task_contract import task_status
from .execution import next_reservation
from .exports import MeasurementExports


def delivery_step(cancelled, complete, resumable, remaining):
    """Only a live, resumable source with a free reservation can dispatch."""
    if cancelled:
        return 'stop'
    if complete:
        return 'export'
    if not resumable:
        return 'source_task_requires_attention'
    return 'reserve' if remaining else 'source_budget_exhausted'


class DeliveryRuns:
    def __init__(self, root, fingerprint, measurements):
        self.jobs = Store(Path(root) / 'delivery-runs', 'national-delivery-run:' + fingerprint)
        self.measurements = measurements
        self.exports = MeasurementExports(root, fingerprint, measurements)
        self.workers = {}
        self.worker_lock = threading.RLock()

    def prepare(self, source_job_ids, *, max_source_calls=10000, max_rows=10000000,
                max_bytes=256*1024*1024, ttl_seconds=86400):
        if not isinstance(source_job_ids, list) or not 1 <= len(source_job_ids) <= 100:
            raise ValueError('Select 1–100 prepared source tasks')
        if any(not isinstance(job, str) for job in source_job_ids) or len(set(source_job_ids)) != len(source_job_ids):
            raise ValueError('Source tasks must be unique references')
        for value, maximum in ((max_source_calls, 10000), (max_rows, 10000000),
                               (max_bytes, 256*1024*1024), (ttl_seconds, 365*86400)):
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError('Invalid delivery budget')
        # Source status revalidates the provider fingerprint and preserves each exact query.
        sources = [self.measurements.status(job) for job in source_job_ids]
        if any(source['state'] in {'cancelled', 'failed'} for source in sources):
            raise ValueError('Resolve failed or cancelled source tasks before delivery')
        plan = self.jobs.put('plan', {'source_job_ids': source_job_ids, 'sources': sources,
            'max_source_calls': max_source_calls, 'max_rows': max_rows,
            'max_bytes': max_bytes, 'ttl_seconds': ttl_seconds})
        return self.status(self.jobs.create_job(plan)['job_ref'])

    def monitor_state(self):
        """Observe local job files without calling the recovery or delivery APIs."""
        workers = self.workers.copy()
        paths = [p for p in self.jobs.path.glob('*.job') if not p.is_symlink()]
        paths.sort(key=lambda p: (p.stem in workers, p.stat().st_mtime_ns), reverse=True)
        rows = []
        for path in paths[:51]:
            job = self.jobs._load_job(path.stem)
            worker = workers.get(path.stem)
            progress = job['outputs']
            row = dict(job_id=path.stem, type='delivery', state=job['state'],
                       background_running=bool(worker and worker.is_alive()),
                       completed_tasks=job['next_step'], stored_rows=progress.get('rows', 0),
                       reserved_calls=progress.get('reserved_calls', 0))
            # Old plans may embed large source status documents. Skip those rather
            # than decoding megabytes per job on every sampling tick.
            ref = job['plan_ref']
            artifact = self.jobs._file(ref, '.artifact')
            if not artifact.is_symlink() and artifact.is_file() and artifact.stat().st_size <= 65536:
                plan = self.jobs._get_artifact(ref, 'plan')['data']
                row.update(total_tasks=len(plan['source_job_ids']), max_source_calls=plan['max_source_calls'])
            rows.append(row)
        return rows

    def status(self, job_id, *, delivery_offset=0, delivery_limit=10):
        if type(delivery_offset) is not int or delivery_offset < 0 or type(delivery_limit) is not int or not 1 <= delivery_limit <= 10:
            raise ValueError('Invalid delivery page bounds')
        job = self.jobs.get_job(job_id)
        plan = self.jobs.get(job['plan_ref'], 'plan')['data']
        progress = job['outputs']
        deliveries = [self.exports.status(ref) for ref in progress.get('deliveries', [])]
        end = delivery_offset + delivery_limit
        state = job['state']
        if state == 'succeeded' and any(delivery['state'] != 'succeeded' for delivery in deliveries):
            state = 'unavailable'
        with self.worker_lock:
            worker = self.workers.get(job_id)
            background_running = bool(worker and worker.is_alive())
        task = task_status(job_id, 'delivery', state, completed=job['next_step'],
                           total=len(plan['source_job_ids']), unit='tasks',
                           recovery='new_task' if job.get('error') in {'source_budget_exhausted', 'delivery_budget_exhausted'} else None)
        return {'task': task, 'background_running': background_running, 'job_ref': job_id, 'state': state, 'task_count': len(plan['source_job_ids']),
                'completed_tasks': job['next_step'], 'source_job_ids': plan['source_job_ids'],
                'source_calls': progress.get('reserved_calls', 0),
                'source_call_basis': 'reserved single-call fetch attempts; may include calls not sent after interruption',
                'rows': progress.get('rows', 0), 'bytes': progress.get('bytes', 0),
                'deliveries': deliveries[delivery_offset:end], 'delivery_count': len(deliveries),
                'delivery_offset': delivery_offset, 'next_delivery_offset': end if end < len(deliveries) else None,
                'active_export': progress.get('active_export'),
                'error': job.get('error'), 'gaps': [gap for delivery in deliveries for gap in delivery['gaps']]}

    def advance(self, job_id, *, retry_interrupted=False, background=False):
        if not background:
            with self.worker_lock:
                if job_id in self.workers:
                    return self.status(job_id)
            return self._advance(job_id, retry_interrupted=retry_interrupted)
        self.jobs.get_job(job_id)  # Reject invalid/cross-source references before creating threads.
        with self.worker_lock:
            if job_id in self.workers:
                return self.status(job_id)
            current = self.status(job_id)
            if current['state'] in {'succeeded', 'unavailable', 'cancelled', 'failed'} or (
                    current['state'] == 'interrupted' and not retry_interrupted):
                return current
            if len(self.workers) >= 2:
                raise ValueError('Two background delivery jobs already active')
            context = contextvars.copy_context()
            def work():
                from .operations import SOURCE_CALLS
                token = SOURCE_CALLS.set(None)
                retry = retry_interrupted
                try:
                    while True:
                        result = self._advance(job_id, retry_interrupted=retry, worker_step=True)
                        retry = False
                        if result['state'] != 'queued':
                            break
                except Exception as error:
                    # _advance persists execution failures. Lock/storage failures may
                    # occur outside that boundary; never replay them automatically.
                    logging.getLogger(__name__).warning('Delivery worker stopped: %s', type(error).__name__)
                finally:
                    SOURCE_CALLS.reset(token)
                    with self.worker_lock:
                        self.workers.pop(job_id, None)
            worker = threading.Thread(target=lambda: context.run(work),
                                      name='national-delivery-' + job_id[:8], daemon=True)
            self.workers[job_id] = worker
            try:
                worker.start()
            except BaseException:
                self.workers.pop(job_id, None)
                raise
            return self.status(job_id)

    def _advance(self, job_id, *, retry_interrupted=False, worker_step=False):
        # One source fetch (itself <=30 seconds) and at most one CSV page per step.
        with self.jobs.exclusive_job(job_id):
            job = self.jobs.get_job(job_id)
            if job['state'] in {'succeeded', 'cancelled', 'failed'} or (
                    job['state'] == 'interrupted' and not retry_interrupted):
                return self.status(job_id)
            plan = self.jobs.get(job['plan_ref'], 'plan')['data']
            try:
                progress = dict(job['outputs'])
                source_id = plan['source_job_ids'][job['next_step']]
                source = self.measurements.delivery_progress(source_id)
                charged = next_reservation(progress.get('reserved_calls', 0), plan['max_source_calls'])
                step = delivery_step(job['state'] == 'cancelled', source['state'] == 'succeeded',
                                     source['state'] in {'queued', 'paused'}, charged is not None)
                if step == 'reserve':
                    progress['reserved_calls'] = charged
                # Commit the owner and any debit together. A cancellation during
                # the local progress read wins before any call is admitted.
                job = self.jobs.update_job(job_id, state='running', error=None, outputs=progress)
                if job['state'] == 'cancelled' or step == 'stop':
                    return self.status(job_id)
                if step == 'reserve':
                    if self.jobs.get_job(job_id)['state'] == 'cancelled':
                        return self.status(job_id)
                    source = self.measurements.fetch_delivery_page(source_id)
                elif step != 'export':
                    raise ValueError(step)
                if self.jobs.get_job(job_id)['state'] == 'cancelled':
                    return self.status(job_id)
                if source['state'] == 'succeeded':
                    remaining_rows = plan['max_rows'] - progress.get('rows', 0)
                    remaining_bytes = plan['max_bytes'] - progress.get('bytes', 0)
                    if (type(source.get('point_count')) is not int or not 0 <= source['point_count'] <= remaining_rows
                            or remaining_bytes <= 0):
                        raise ValueError('delivery_budget_exhausted')
                    if not progress.get('active_export'):
                        export = self.exports.prepare(source_id, max_rows=max(1, remaining_rows),
                            max_bytes=remaining_bytes, ttl_seconds=plan['ttl_seconds'])
                        progress['active_export'] = export['job_ref']
                        job = self.jobs.update_job(job_id, outputs=progress)
                        if job['state'] == 'cancelled':
                            return self.status(job_id)
                    export = self.exports.advance(progress['active_export'], retry_interrupted=retry_interrupted)
                    if export['state'] == 'succeeded':
                        progress['deliveries'] = progress.get('deliveries', []) + [export['job_ref']]
                        progress['rows'] = progress.get('rows', 0) + export['rows']
                        progress['bytes'] = progress.get('bytes', 0) + export['bytes']
                        progress.pop('active_export')
                        job = self.jobs.update_job(job_id, outputs=progress, next_step=job['next_step']+1)
                    elif export['state'] not in {'queued', 'running'}:
                        raise ValueError('export_task_requires_attention')
                elif source['state'] not in {'queued', 'paused'}:
                    raise ValueError('source_task_requires_attention')
                saved = self.jobs.update_job(job_id, state='succeeded' if job['next_step'] == len(plan['source_job_ids']) else 'queued')
                if worker_step:
                    # The worker needs just the persisted state. Public polling
                    # still verifies all published files, gaps and availability.
                    return {'state': saved['state']}
            except Exception as error:
                reason = str(error) if isinstance(error, ValueError) and str(error) in {
                    'source_budget_exhausted', 'delivery_budget_exhausted', 'source_task_requires_attention',
                    'export_task_requires_attention'} else type(error).__name__
                if job['state'] == 'queued':
                    # Local validation may have failed before the worker claimed
                    # the job. Preserve the legal queued → running → interrupted path.
                    self.jobs.update_job(job_id, state='running')
                self.jobs.update_job(job_id, state='interrupted', error=reason)
        return self.status(job_id)

    def cancel(self, job_id):
        # Inputs are shared source tasks. Do not propagate destructive cancellation.
        self.jobs.cancel_job(job_id)
        return self.status(job_id)
