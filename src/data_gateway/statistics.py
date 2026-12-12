"""Bounded, incremental statistics over source samples, independent of chart output."""
from datetime import timedelta
import math

from .contracts import parse_time
from .measurement import SourceError


def expected_points(start, end, step_minutes):
    step = step_minutes * 60
    return max(0, math.ceil((end.timestamp() + 8 * 3600) / step) - math.ceil((start.timestamp() + 8 * 3600) / step))


def bucket_start(stamp, resolution):
    if resolution == 'hour':
        return stamp.replace(minute=0, second=0, microsecond=0)
    if resolution == 'day':
        return stamp.replace(hour=0, minute=0, second=0, microsecond=0)
    if resolution == 'month':
        return stamp.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    raise ValueError('resolution must be raw, hour, day or month')


def bucket_end(stamp, resolution):
    if resolution == 'hour':
        return stamp + timedelta(hours=1)
    if resolution == 'day':
        return stamp + timedelta(days=1)
    if resolution == 'month':
        return stamp.replace(year=stamp.year + 1, month=1) if stamp.month == 12 else stamp.replace(month=stamp.month + 1)
    raise ValueError('unsupported resolution')


def normalize_points(points, start, end, *, count_duplicates=False):
    """Sort a bounded chunk; collapse identical boundary copies, reject conflicts."""
    unique = {}
    for point in points:
        stamp = parse_time(point['time'])
        if not start <= stamp < end:
            continue
        valid = point.get('valid')
        if type(valid) is not bool:
            raise SourceError('source_protocol_error', 'Point valid must be boolean')
        value = point.get('value') if valid else None
        if valid and (type(value) not in {int, float} or not math.isfinite(value)):
            raise SourceError('source_protocol_error', 'Point value must be finite')
        normalized = {**point, 'time': stamp.isoformat(), 'valid': valid, 'value': value}
        key = stamp.timestamp()
        if key in unique and (unique[key]['value'], unique[key]['valid']) != (value, valid):
            raise SourceError('source_protocol_error', 'Conflicting values at the same timestamp')
        if count_duplicates and key in unique:
            normalized['duplicate_records'] = unique[key].get('duplicate_records', 0) + 1
        unique[key] = normalized
    return [unique[key] for key in sorted(unique)]


class Accumulator:
    def __init__(self, threshold=None):
        self.count = 0
        self.received = 0
        self.total = 0.0
        self.compensation = 0.0
        self.minimum = self.maximum = None
        self.first = self.last = None
        self.threshold = threshold
        self.above_count = 0
        self.above_days = set()
        self.off_grid = 0

    def add(self, point, step_minutes):
        self.received += 1
        stamp = parse_time(point['time'])
        if (stamp.timestamp() + 8 * 3600) % (step_minutes * 60) != 0:
            self.off_grid += 1
        if not point['valid']:
            return
        value = point['value']
        self.count += 1
        # Compensated sum, constant memory for multi-year scans.
        adjusted = value - self.compensation
        total = self.total + adjusted
        self.compensation = (total - self.total) - adjusted
        self.total = total
        if not math.isfinite(total):
            raise SourceError('calculation_error', 'Numeric range exceeded')
        extremum = {'value': value, 'time': point['time']}
        if self.minimum is None or value < self.minimum['value']:
            self.minimum = extremum
        if self.maximum is None or value > self.maximum['value']:
            self.maximum = extremum
        if self.first is None or stamp < parse_time(self.first):
            self.first = point['time']
        if self.last is None or stamp > parse_time(self.last):
            self.last = point['time']
        if self.threshold is not None and value > self.threshold:
            self.above_count += 1
            self.above_days.add(stamp.date().isoformat())

    def values(self, requested):
        all_values = {'min': self.minimum, 'max': self.maximum,
                      'mean': self.total / self.count if self.count else None,
                      'sum': self.total if self.count else None, 'count': self.count,
                      'above_count': self.above_count, 'above_days': len(self.above_days)}
        return {key: all_values[key] for key in requested}

    def quality(self, start, end, step):
        expected = expected_points(start, end, step)
        return {'expected_points': expected, 'received_points': self.received, 'valid_points': self.count,
                'missing_points': max(0, expected - self.count), 'off_grid_points': self.off_grid,
                'observed_start': self.first, 'observed_end': self.last,
                'coverage': 'complete' if self.count == expected and self.off_grid == 0 else 'partial'}
