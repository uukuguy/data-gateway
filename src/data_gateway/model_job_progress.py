"""Persist stage and source-table diagnostics without fabricating completion percentages."""
import json
import time


class ModelJobProgress:
    def __init__(self, models, ref):
        self.models = models
        self.path = models.root / (ref + '.job.json')
        self.started = time.monotonic()
        self.stage_started = self.started
        self.stage = None
        self.last_write = 0

    def __call__(self, stage, **details):
        now = time.monotonic()
        # Each table boundary is saved; intermediate page updates are rate-limited.
        if stage == self.stage and details.get('event') == 'page' and now - self.last_write < .5:
            return
        with self.models.lock:
            job = json.loads(self.path.read_text())
            timings = job.setdefault('stage_seconds', {})
            if self.stage:
                timings[self.stage] = timings.get(self.stage, 0) + now - self.stage_started
            self.stage, self.stage_started = stage, now
            job.update(state='running', stage=stage, updated_at=time.time(), elapsed_seconds=now-self.started)
            job.setdefault('started_at', time.time())
            job.setdefault('deadline_at', job['started_at'] + self.models.timeout)
            job['timeout_enforcement'] = 'cooperative; active database query also uses its driver timeout'
            if details:
                job['source_progress'] = details
                if details.get('event') == 'table_complete':
                    job.setdefault('source_reads', []).append(details)
            self.models._save(self.path, job)
            self.last_write = now

    def finish(self, state, **values):
        self('finalizing')
        with self.models.lock:
            job = json.loads(self.path.read_text())
            job.update(state=state, stage='complete' if state == 'succeeded' else 'failed',
                       completed_at=time.time(), **values)
            self.models._save(self.path, job)


def job_response(job):
    now = time.time()
    if job.get('started_at'):
        job['elapsed_seconds'] = max(0, job.get('completed_at', now)-job['started_at'])
    state = job.get('state')
    if state in {'queued', 'running'}:
        job['poll_after_seconds'] = 2
        job['next_action'] = {'tool': 'get_network_model_job', 'arguments': {'job_ref': job['job_ref']}}
        job['updated_seconds_ago'] = max(0, now-job.get('updated_at', job['created_at']))
    elif state == 'succeeded' and job.get('view_ref'):
        arguments = {'view_ref': job['view_ref']}
        if job.get('default_stream'):
            arguments['stream'] = job['default_stream']
        job['next_action'] = {'tool': 'read_network_model_view', 'arguments': arguments}
    elif state == 'succeeded' and job.get('artifact_ref'):
        job['next_action'] = {'tool': 'read_network_model_artifact', 'arguments': {'artifact_ref': job['artifact_ref'], 'offset': 0}}
    return job
