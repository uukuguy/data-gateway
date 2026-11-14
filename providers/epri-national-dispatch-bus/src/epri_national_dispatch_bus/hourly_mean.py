"""Bounded arithmetic sample means; no interpolation or engineering certification."""
from datetime import timedelta
from decimal import Decimal, InvalidOperation, localcontext
from zoneinfo import ZoneInfo
from .planning import aware


def summarize_hour(points, hour_start, sample_minutes):
    """Summarize one series in one clock hour; caller must partition by identity."""
    if type(sample_minutes) is not int or not 1 <= sample_minutes < 60 or 60 % sample_minutes:
        raise ValueError('Hourly means require sub-hourly cadence dividing 60')
    start = aware(hour_start).astimezone(ZoneInfo('Asia/Shanghai'))
    if start.minute or start.second or start.microsecond:
        raise ValueError('Clock-hour boundary required')
    end = start + timedelta(hours=1)
    expected = 60 // sample_minutes
    seen = set(); valid = []; invalid = unknown = off_grid = 0
    for point in points:
        stamp = aware(point['time'])
        if not start <= stamp < end or stamp in seen:
            raise ValueError('Out-of-bucket or duplicate sample')
        seen.add(stamp)
        if len(seen) > 60:
            raise ValueError('Minute-sample bucket exceeds bound')
        if (stamp-start).total_seconds() % (sample_minutes*60):
            off_grid += 1
        try:
            value = Decimal(str(point['value']))
        except (InvalidOperation, KeyError):
            value = Decimal('NaN')
        if point.get('quality') == 'valid' and value.is_finite():
            valid.append(value)
        elif point.get('quality') == 'unknown':
            unknown += 1
        else:
            invalid += 1
    with localcontext() as context:
        context.prec = 50
        mean = str(sum(valid, Decimal(0))/len(valid)) if valid else None
    return {'hour_start':start.isoformat(), 'hour_end_exclusive':end.isoformat(),
            'mean':mean, 'aggregation':'arithmetic_mean_of_valid_samples',
            'sample_minutes':sample_minutes, 'expected_count':expected,
            'observed_count':len(seen), 'valid_count':len(valid),
            'invalid_count':invalid, 'unknown_count':unknown, 'off_grid_count':off_grid,
            'sample_coverage_complete':len(valid)==expected and len(seen)==expected and off_grid==0,
            'business_quality':'unknown'}
