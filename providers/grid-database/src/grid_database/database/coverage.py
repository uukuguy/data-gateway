"""Per-source native-grid coverage. Duplicate rows cannot improve completeness."""
import math


def summarize_coverage(samples, start, end, step, zone):
    origin = start.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    first = math.ceil((start-origin).total_seconds()/step)
    stop = math.ceil((end-origin).total_seconds()/step)
    expected = max(0, stop-first)
    observed, valid = set(), set()
    nulls = conflicts = off_grid = duplicates = 0
    for stamp, values in samples.items():
        position = (stamp-origin).total_seconds()/step
        duplicates += len(values)-1
        if not position.is_integer() or not first <= position < stop:
            off_grid += 1
            continue
        index = int(position)-first
        observed.add(index)
        unique = set(values)
        if unique == {None}:
            nulls += 1
        elif len(unique) == 1:
            valid.add(index)
        else:
            conflicts += 1
    previous, longest = -1, 0
    for index in sorted(valid):
        longest = max(longest, index-previous-1)
        previous = index
    longest = max(longest, expected-previous-1)
    return {'expected_points': expected, 'unique_observed_points': len(observed),
            'valid_points': len(valid), 'null_points': nulls, 'missing_points': expected-len(observed),
            'conflicting_points': conflicts, 'duplicate_records': duplicates, 'off_grid_points': off_grid,
            'valid_ratio': len(valid)/expected if expected else None,
            'longest_invalid_run_points': longest,
            'complete': bool(expected and len(valid)==expected and not duplicates and not off_grid),
            'grid_rule': 'Configured native interval aligned to source-local midnight',
            'cross_source_filling_performed': False}
