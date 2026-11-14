"""Deterministic local hourly buckets, paged by task-bound object/hour offset."""
import json
import math
from datetime import timedelta
from zoneinfo import ZoneInfo
from .planning import aware
from .hourly_mean import summarize_hour

FIELDS = ['series','hour_start','hour_end_exclusive','mean','unit','aggregation','sample_minutes',
          'expected_count','observed_count','valid_count','invalid_count','unknown_count',
          'off_grid_count','window_complete','sample_coverage_complete','business_quality']

class HourlyExportSource:
    def __init__(self, measurements):
        self.measurements = measurements

    def _layout(self, job):
        status = self.measurements.status(job)
        if status['state'] != 'succeeded':
            raise ValueError('Complete the source task before hourly export')
        start = aware(status['start_time']).astimezone(ZoneInfo('Asia/Shanghai')).replace(minute=0,second=0,microsecond=0)
        summarize_hour([], start.isoformat(), status['query']['sample_minutes'])
        hours = math.ceil((aware(status['end_time_exclusive'])-start).total_seconds()/3600)
        return status, start, hours

    def status(self, job):
        source, start, hours = self._layout(job)
        count = hours*len(source['query']['object_ids'])
        return {**source, 'point_count':count, 'expected_point_count':count, 'csv_fields':FIELDS,
                'data_coverage':'per_bucket; consult sample_coverage_complete',
                'temporal_semantics':{'kind':'hourly_sample_mean','aggregation':'arithmetic_mean_of_valid_samples',
                    'hourly_mean_computed':True,'sample_minutes':source['query']['sample_minutes'],
                    'empty_bucket':'null_mean; never zero filled','incomplete_bucket':'valid samples only; coverage false'},
                'aggregate_scope':'per-series clock hour; not energy or engineering-quality certification'}

    def read(self, job, *, cursor=None, limit=1000):
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError('Invalid hourly page limit')
        source, start, hours = self._layout(job)
        objects = source['query']['object_ids']; total = hours*len(objects); offset = 0
        if cursor is not None:
            try:
                if not isinstance(cursor,str) or len(cursor)>512:raise ValueError()
                owner, offset = json.loads(cursor)
                if owner != job or type(offset) is not int or not 0 <= offset < total:raise ValueError()
            except (ValueError,TypeError):
                raise ValueError('Invalid hourly cursor') from None
        # Bound SQLite round trips per advance; persisted export cursor resumes later.
        stop = min(total,min(limit,24)+offset)
        points = [self.measurements.read_hour(job,objects[i//hours],
                    (start+timedelta(hours=i%hours)).isoformat()) for i in range(offset,stop)]
        return {'points':points,'next_cursor':json.dumps([job,stop]) if stop<total else None}
