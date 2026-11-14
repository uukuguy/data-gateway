"""Adapt committed structured results to the shared paged file exporter."""


class RecordExportSource:
    def __init__(self, records):
        self.records = records

    def status(self, job_id):
        status = self.records.status(job_id)
        plan = status['plan']
        columns = list(plan['columns'])
        if '__source_codes' in columns:
            raise ValueError('Reserved export provenance column')
        return {'state': status['state'], 'point_count': status['stored_rows'],
                'csv_fields': columns + ['__source_codes'],
                'query': {key: plan[key] for key in ('table', 'columns', 'filters', 'group_by', 'aggregate') if key in plan},
                'data_coverage': status['data_coverage'], 'gaps': status['gaps'],
                'execution_complete': status['state'] == 'succeeded',
                'row_identity_verified': plan.get('row_identity_verified', False),
                'transaction_snapshot_verified': status.get('transaction_snapshot_verified', False)}

    def read(self, job_id, *, cursor=None, limit=1000):
        page = self.records.read(job_id, cursor=cursor, limit=min(limit, 200))
        if len(page['rows']) != len(page['source_codes']):
            raise ValueError('Source codes do not align with exported records')
        points = [{**row, '__source_codes': codes} for row, codes in zip(page['rows'], page['source_codes'])]
        return {'points': points, 'next_cursor': page['next_cursor']}
