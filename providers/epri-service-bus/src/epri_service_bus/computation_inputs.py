"""Shared strict validation for reference-based server computations."""
from copy import deepcopy
import math
from .analytics import _clean, _time

MAX_ROWS = 50000


def validate(datasets, *, same_metric=True, same_window=False):
    if not isinstance(datasets, list) or not 1 <= len(datasets) <= 128:
        raise ValueError('1..128 datasets required')
    if sum(len(d.get('rows', [])) for d in datasets) > MAX_ROWS:
        raise ValueError('Input row budget exceeded')
    first = datasets[0]['metadata']
    fields = ['source_fingerprint', 'source_id', 'data_type', 'unit', 'step_seconds'] + (['measurement_id'] if same_metric else [])
    if not first.get('source_fingerprint') or not first.get('unit') or not first.get('measurement_id'):
        raise ValueError('Known source, metric and unit required')
    step = first.get('step_seconds')
    if type(step) not in (int, float) or not math.isfinite(step) or step <= 0:
        raise ValueError('Known positive sampling step required')
    gaps, cleaned = [], []
    for dataset in datasets:
        meta = dataset['metadata']
        if meta.get('series_kind') != 'series':
            raise ValueError('Raw regular time series required')
        if any(meta.get(f) != first.get(f) for f in fields):
            raise ValueError('Incompatible source, metric, unit or sampling step')
        start, end = _time(meta['start_time']), _time(meta['end_time'])
        if start >= end or (end-start).total_seconds() % step:
            raise ValueError('Bounded step-aligned window required')
        if same_window and (start != _time(first['start_time']) or end != _time(first['end_time'])):
            raise ValueError('Identical windows required')
        gaps.extend(deepcopy(meta.get('gaps', [])))
        rows = _clean(dataset, gaps)
        for row in rows:
            at = _time(row['time'])
            if not start <= at < end or (at-start).total_seconds() % step:
                raise ValueError('Input contains off-grid or out-of-window samples')
            if type(row.get('valid')) is not bool:
                raise ValueError('Boolean validity required')
            value = row.get('value')
            if value is not None and (type(value) not in (int, float) or not math.isfinite(value)):
                raise ValueError('Finite numeric values required')
        cleaned.append(rows)
    meta = deepcopy(first)
    meta.update(gaps=gaps, complete=all(d['metadata'].get('complete') is True for d in datasets),
                input_windows=[{'start_time':d['metadata']['start_time'],'end_time':d['metadata']['end_time']} for d in datasets])
    # Query/page progress belongs to inputs, not to the newly computed result.
    for key in ('query_ref', 'pages', 'next_offset', 'failed_chunks', 'objects_with_records', 'empty_objects'):
        meta.pop(key, None)
    return cleaned, meta


def options(value, allowed, required=()):
    if not isinstance(value, dict) or set(value)-set(allowed) or set(required)-set(value):
        raise ValueError('Missing or unsupported computation options')


def evidence(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 4000:
        raise ValueError('Nonempty bounded mapping evidence required')
