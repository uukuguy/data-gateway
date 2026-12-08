"""Resumable CSV partitions from committed source jobs; never fetches source data."""
import csv
import io
import json
import re
from pathlib import Path
from data_gateway.analysis_store import Store
from data_gateway.task_contract import task_status
from data_gateway.file_artifacts import FileArtifacts

FIELDS = ('series', 'time', 'value', 'unit', 'quality', 'source_metadata')


def csv_page(points, fields=FIELDS, numeric_fields=('value',)):
    output = io.StringIO(newline='')
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator='\r\n')
    writer.writeheader()
    for point in points:
        row = {}
        for key in fields:
            value = point.get(key)
            text = json.dumps(value, ensure_ascii=False, sort_keys=True) if isinstance(value, (dict, list)) else '' if value is None else str(value)
            # Normalized measurement values are decimal strings. Preserve their
            # numeric syntax without treating arbitrary spreadsheet expressions as numbers.
            numeric_value = key in numeric_fields and isinstance(value, str) and re.fullmatch(
                r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?', value)
            # CSV escaping does not prevent spreadsheet formula execution.
            row[key] = "'" + text if isinstance(value, str) and not numeric_value and text.lstrip().startswith(('=', '+', '-', '@')) else text
        writer.writerow(row)
    return output.getvalue().encode('utf-8')


class MeasurementExports:
    def __init__(self, root, fingerprint, measurements, *, records=None):
        namespace = 'national-measurement-export:' + fingerprint
        self.jobs = Store(Path(root) / 'export-jobs', namespace)
        self.files = FileArtifacts(Path(root) / 'export-files', namespace)
        self.measurements = measurements
        self.records = records

    def _source(self, kind):
        if kind == 'hourly_mean':
            from .hourly_export_source import HourlyExportSource
            return HourlyExportSource(self.measurements)
        if kind == 'measurement':
            return self.measurements
        if kind == 'records' and self.records is not None:
            from .record_export_source import RecordExportSource
            return RecordExportSource(self.records)
        raise ValueError('Unsupported export source kind')

    def prepare(self, source_job_id, *, source_kind='measurement', max_rows=10000000, max_bytes=256*1024*1024, ttl_seconds=86400, run_sync=False):
        for value in (max_rows, max_bytes, ttl_seconds):
            if type(value) is not int or value <= 0:
                raise ValueError('Positive export budgets required')
        if max_rows > 10000000 or max_bytes > 256*1024*1024 or ttl_seconds > 365*86400:
            raise ValueError('Export budget exceeds supported limit')
        source = self._source(source_kind).status(source_job_id)
        if source['state'] != 'succeeded':
            raise ValueError('Complete the source job before export')
        if source.get('point_count', 0) > max_rows:
            raise ValueError('Source result exceeds export row budget')
        plan = self.jobs.put('plan', {'source_job_id': source_job_id, 'source_kind': source_kind, 'source_status': source,
            'csv_fields': source.get('csv_fields', list(FIELDS)),
            'max_rows': max_rows, 'max_bytes': max_bytes, 'ttl_seconds': ttl_seconds,
            'format': 'csv-partitions/1', 'spreadsheet_escape': 'leading apostrophe for formula prefixes'})
        job_id = self.jobs.create_job(plan)['job_ref']
        status = self.status(job_id)
        count = source.get('point_count')
        if run_sync and count is not None and count <= 100_000:
            while status['state'] in {'queued', 'paused'}:
                status = self.advance(job_id, max_pages=8)
        return status

    def status(self, job_id, *, artifact_offset=0, artifact_limit=50):
        if type(artifact_offset) is not int or artifact_offset < 0 or type(artifact_limit) is not int or not 1 <= artifact_limit <= 100:
            raise ValueError('Invalid artifact page bounds')
        job = self.jobs.get_job(job_id)
        plan = self.jobs.get(job['plan_ref'], 'plan')['data']
        progress = job['outputs']
        gaps = list(plan['source_status'].get('gaps', []))
        deliverables = list(progress.get('artifacts', []))
        if progress.get('report'):
            deliverables.append(progress['report'])
        unavailable = []
        for artifact in deliverables:
            try:
                self.files.describe(artifact['artifact_id'])
            except ValueError:
                unavailable.append(artifact['artifact_id'])
        if unavailable:
            gaps.append({'reason': 'artifact_unavailable', 'message': '导出文件已过期或不可读取；请重新创建导出任务。',
                         'scope': {'count': len(unavailable), 'examples': unavailable[:5]}})
        artifacts = progress.get('artifacts', [])
        end = artifact_offset + artifact_limit
        state = 'unavailable' if job['state'] == 'succeeded' and any(
            gap.get('reason') == 'artifact_unavailable' for gap in gaps) else job['state']
        task = task_status(job_id, 'export', state, completed=progress.get('rows', 0),
                           total=plan['source_status'].get('point_count'), unit='rows',
                           recovery='new_task' if job.get('error') == 'export_budget_exhausted' else None)
        return {'task': task, 'job_ref': job_id, 'state': state, 'source_job_id': plan['source_job_id'], 'source_kind': plan.get('source_kind', 'measurement'),
            'rows': progress.get('rows', 0), 'bytes': progress.get('bytes', 0),
            'artifacts': artifacts[artifact_offset:end], 'artifact_count': len(artifacts),
            'artifact_offset': artifact_offset, 'next_artifact_offset': end if end < len(artifacts) else None,
            'report': progress.get('report'), 'gaps': gaps,
            'data_coverage': plan['source_status'].get('data_coverage', 'unknown'),
            'format': plan['format'], 'spreadsheet_escape': plan['spreadsheet_escape'],
            'error': job.get('error'), 'source_calls': 0}

    def _finalize(self, job_id, job, plan):
        progress = dict(job['outputs'])
        if self.jobs.get_job(job_id)['state'] == 'cancelled':
            return self.jobs.get_job(job_id)
        source = plan['source_status']
        # Export the business evidence, not internal paths, worker state or credentials.
        fields = ('query', 'start_time', 'end_time_exclusive', 'point_count', 'expected_point_count',
                  'data_coverage', 'data_status', 'gaps', 'unit', 'unit_basis', 'business_quality',
                  'time_axis', 'temporal_semantics', 'aggregate_scope', 'execution_complete', 'row_identity_verified', 'transaction_snapshot_verified')
        report = {'format': 'measurement-delivery-report/1' if plan.get('source_kind', 'measurement') == 'measurement' else 'hourly-mean-delivery-report/1' if plan.get('source_kind') == 'hourly_mean' else 'record-delivery-report/1', 'export_job_id': job_id,
                  'source_job_id': plan['source_job_id'], 'rows': progress['rows'],
                  'source': {key: source[key] for key in fields if key in source},
                  'csv_fields': plan.get('csv_fields', list(FIELDS)), 'spreadsheet_escape': plan['spreadsheet_escape'],
                  'partitions': progress['artifacts'], 'export_source_calls': 0,
                  'interpretation': 'Execution completion does not certify data coverage, units or business quality.'}
        payload = json.dumps(report, ensure_ascii=False, sort_keys=True, allow_nan=False).encode('utf-8')
        total = progress['bytes'] + len(payload)
        if total > plan['max_bytes']:
            raise ValueError('Export budget exhausted by delivery report')
        artifact = self.files.put([payload], name='delivery-report.json', media_type='application/json',
                                  ttl_seconds=plan['ttl_seconds'],
                                  provenance={'source_job_id': plan['source_job_id'], 'export_job_id': job_id})
        progress.update(report=artifact, bytes=total)
        committed = self.jobs.update_job(job_id, outputs=progress, state='succeeded')
        if committed['state'] == 'cancelled':
            self.files.discard(artifact['artifact_id'])
        return committed

    def advance(self, job_id, *, max_pages=1, retry_interrupted=False):
        if type(max_pages) is not int or not 1 <= max_pages <= 8:
            raise ValueError('Advance 1–8 export pages')
        with self.jobs.exclusive_job(job_id):
            job = self.jobs.get_job(job_id)
            if job['state'] in {'succeeded', 'cancelled', 'failed'}:
                return self.status(job_id)
            if job['state'] == 'interrupted' and not retry_interrupted:
                return self.status(job_id)
            plan = self.jobs.get(job['plan_ref'], 'plan')['data']
            # Revalidate the bound source identity through the existing task reader.
            source = self._source(plan.get('source_kind', 'measurement'))
            if source.status(plan['source_job_id'])['state'] != 'succeeded':
                raise ValueError('Source job is no longer complete')
            job = self.jobs.update_job(job_id, state='running', error=None)
            try:
                if job['outputs'].get('data_complete'):
                    self._finalize(job_id, job, plan)
                    return self.status(job_id)
                for _ in range(max_pages):
                    if self.jobs.get_job(job_id)['state'] == 'cancelled':
                        break
                    progress = dict(job['outputs'])
                    page = source.read(plan['source_job_id'], cursor=progress.get('cursor'), limit=1000)
                    points = page['points']; payload = csv_page(points, plan.get('csv_fields', FIELDS),
                        numeric_fields=('value',) if plan.get('source_kind', 'measurement') == 'measurement' else ('mean',) if plan.get('source_kind') == 'hourly_mean' else ())
                    rows, size = progress.get('rows', 0) + len(points), progress.get('bytes', 0) + len(payload)
                    if rows > plan['max_rows'] or size > plan['max_bytes']:
                        raise ValueError('Export budget exhausted')
                    cursor = page.get('next_cursor')
                    seen_cursors = list(progress.get('seen_cursors', []))
                    current_cursor = progress.get('cursor')
                    if current_cursor is not None and current_cursor not in seen_cursors:
                        seen_cursors.append(current_cursor)
                    if cursor is not None and cursor in seen_cursors:
                        raise ValueError('Source result cursor repeated')
                    expected_rows = plan['source_status'].get('point_count')
                    if expected_rows is not None and (rows > expected_rows or cursor is None and rows != expected_rows):
                        raise ValueError('Source result count differs from completed job')
                    artifacts = list(progress.get('artifacts', []))
                    artifact = self.files.put([payload], name=f'part-{len(artifacts)+1:06d}.csv', media_type='text/csv; charset=utf-8',
                        ttl_seconds=plan['ttl_seconds'], provenance={'source_job_id': plan['source_job_id'], 'export_job_id': job_id,
                            'row_count': len(points), 'data_coverage': plan['source_status'].get('data_coverage', 'unknown')})
                    artifacts.append(artifact)
                    job = self.jobs.update_job(job_id, outputs={'cursor': cursor, 'seen_cursors': seen_cursors, 'rows': rows, 'bytes': size, 'artifacts': artifacts, 'data_complete': cursor is None},
                                               next_step=job['next_step']+1, state='running')
                    if job['state'] == 'cancelled':
                        self.files.discard(artifact['artifact_id'])
                    if cursor is None and job['state'] != 'cancelled':
                        job = self._finalize(job_id, job, plan)
                    if job['state'] in {'succeeded', 'cancelled'}:
                        break
                if job['state'] == 'running':
                    self.jobs.update_job(job_id, state='queued')
            except Exception as error:
                self.jobs.update_job(job_id, state='interrupted', error='export_budget_exhausted'
                                     if isinstance(error, ValueError) and str(error).startswith('Export budget exhausted')
                                     else type(error).__name__)
                raise
        return self.status(job_id)

    def cancel(self, job_id):
        self.jobs.cancel_job(job_id)
        return self.status(job_id)
