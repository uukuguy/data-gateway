"""Database series reads. Dameng, its SQLite snapshot, and synthetic sqlite are the source."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import time
from types import SimpleNamespace
from data_gateway.diagnostics import span

from data_gateway.contracts import ArgumentRejection, StatisticsQuery, gap, result, subquery_gaps, validate_window, parse_time
from data_gateway.source_errors import SourceError
from grid_database.domain.coverage_index import check_source_revision, source_revision
from data_gateway.statistics import Accumulator, bucket_end, bucket_start, expected_points, normalize_points, sample_summary


class _DatabaseAccumulator(Accumulator):
    """Keep one numeric contribution per timestamp and report repeated source rows."""

    def __init__(self, threshold=None):
        super().__init__(threshold)
        self.duplicates = 0

    def add(self, point, step_minutes):
        self.duplicates += point.get('duplicate_records', 0)
        super().add(point, step_minutes)

    def quality(self, start, end, step):
        quality = super().quality(start, end, step)
        # Normalized points are unique per time. Keep the legacy valid-point
        # deficit while separating observed nulls from absent grid positions.
        quality['invalid_points'] = self.received - self.count
        quality['unobserved_points'] = max(0, quality['expected_points'] - (self.received - self.off_grid))
        quality['duplicate_records'] = self.duplicates
        if self.duplicates:
            quality['coverage'] = 'partial'
        return quality


def query_series(gateway, mapping_id, object_id, measurement_id, start_time, end_time,
                 source_id=None, statistics=None, resolution='period', threshold=None, cache_mode='use', *, opened_backend=None, retain_invalid_points=False):
    if opened_backend is None:
        try:
            database = gateway.database
        except SourceError as error:
            return _failure(error, None)
    else:
        database = opened_backend
    if database is None:
        return result('unavailable', gaps=[gap('source_not_connected', 'Database data access is not enabled')])
    mapping = next((m for m in gateway.catalog.settings.database_series if m.id == mapping_id), None)
    if mapping is None:
        raise ValueError('Choose a discovered database series mapping')
    try:
        revision = source_revision(gateway)
        response = _query_series(gateway, database, mapping, object_id, measurement_id, start_time, end_time,
                                 source_id, statistics, resolution, threshold, cache_mode, retain_invalid_points, revision)
        check_source_revision(gateway, revision)
        return response
    except SourceError as error:
        return _failure(error, None)


def _query_series(gateway, database, mapping, object_id, measurement_id, start_time, end_time,
                  source_id, statistics, resolution, threshold, cache_mode, retain_invalid_points, revision):
    metadata = database if gateway.catalog.settings.metadata_database is None else gateway.metadata_database
    object_row, measure_row, unit, metadata_verified = _dictionary(gateway, mapping, object_id, measurement_id, metadata)
    provenance = database.provenance()
    identity = {'source': database.source_id, 'mapping': mapping.model_dump(mode='json'),
                'object': object_id, 'measurement': measurement_id, 'source_id': source_id,
                'metadata_source': metadata.source_id if metadata else None,
                'metadata_identity': metadata.driver.cache_identity() if metadata else None,
                'data_snapshot': database.snapshot_id,
                'metadata_snapshot': metadata.snapshot_id if metadata else None,
                'driver_identity': database.driver.cache_identity(),
                'binding': provenance['binding'], 'origin': provenance['origin']}
    check_source_revision(gateway, revision)
    ref = 'database.' + hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:24]
    labels = {'source_revision': revision, 'object_name': (object_row or {}).get('NAME') or (object_row or {}).get('NAME_CHN') or f'Source object {object_id}',
              'indicator': (measure_row or {}).get('NAME_CHN') or f'Source measurement {measurement_id}',
              'unit': unit, 'origin': provenance['origin'],
              'metadata_source': metadata.source_id if metadata else None,
              'data_revision': database.snapshot_id}
    if statistics is None:
        response = _read_series(gateway, mapping, object_id, measurement_id, source_id, ref, start_time, end_time, labels, metadata_verified, database,
                                retain_invalid_points=retain_invalid_points, revision=revision)
        targets = [response]
    else:
        response = _read_statistics(gateway, mapping, object_id, measurement_id, source_id, ref, identity,
                                    start_time, end_time, statistics, resolution, threshold, cache_mode, labels, metadata_verified, database)
        inner = response['data'][0]['result'] if response.get('data') else response
        targets = [response] if inner is response else [response, inner]
    observed = labels.get('source_id')
    selection = ('explicit' if source_id is not None else
                 'single_observed' if observed is not None else 'unspecified')
    for target in targets:
        target['provenance'].update(database.provenance())
        target['provenance'].update(source_revision=revision, database_mapping=mapping.id, source_object_id=object_id,
                                    source_measurement_id=measurement_id, unit=unit,
                                    source_id=source_id if source_id is not None else observed,
                                    source_selection=selection,
                                    metadata_semantics_verified=metadata_verified,
                                    source_sample_seconds=mapping.sample_seconds,
                                    numeric_representation='float64 statistics; exact source_value available from raw series/record queries')
    return response


def _dictionary(gateway, mapping, object_id, measurement_id, metadata=None):
    if metadata is None:
        metadata = gateway.metadata_database
    if metadata is None or not mapping.object_table or not mapping.object_type:
        return None, None, None, False
    try:
        desc = metadata.describe_table(mapping.object_table)
        fields = {c['name'] for c in desc['columns']}
        projection = [n for n in ['ID', 'NAME', 'NAME_CHN', 'PARENT_ID'] if n in fields]
        objects = metadata.query_records(mapping.object_table, columns=projection, filters={'ID': object_id}, limit=2)['rows']
        measures = metadata.query_records('SG_SYS_MEAS_B', filters={'OBJ_ID': mapping.object_type, 'MEAS_ID': measurement_id}, limit=2)['rows']
        if len(objects) == len(measures) == 1:
            object_row, measure_row = objects[0], measures[0]
            kinds = metadata.query_records('SG_DIC_MEASTYPE', filters={'CODE': str(measure_row['MEAS_TYPE'])}, limit=2)['rows']
            unit = kinds[0].get('DIMENSION') if len(kinds) == 1 else None
            verified = bool(unit and (object_row.get('NAME') or object_row.get('NAME_CHN')) and (measure_row.get('DESCR') or measure_row.get('NAME_CHN')))
            return object_row, measure_row, unit, verified
    except Exception:
        # Exact-key reads remain possible when metadata is incomplete; never invent a label/unit.
        return None, None, None, False
    return None, None, None, False


def _chunks(gateway, mapping, object_id, measurement_id, source_id, start, end, timeout, database=None, *, revision):
    from grid_database.database.series import read_series
    backend = gateway.database if database is None else database
    deadline = time.monotonic() + timeout
    cursor = start
    while cursor < end:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise SourceError('source_timeout', 'Total query time budget exceeded')
        stop = min(end, cursor + timedelta(days=gateway.limits.chunk_days))
        batch = read_series(backend, mapping, object_id, measurement_id, cursor, stop, source_id,
                            max_points=gateway.limits.max_scan_points, timeout=remaining)
        # Validate each fetch before its samples can be retained under a
        # monthly key. Earlier verified months remain scoped to their version.
        if revision is not None:
            check_source_revision(gateway, revision)
        yield normalize_points(batch, cursor, stop)
        cursor = stop


def _single_source(batches, source_id, labels):
    """Check across chunks and cached months before returning any result."""
    observed = set()
    for batch in batches:
        if source_id is None:
            observed.update(point.get('source_id') for point in batch)
            if len(observed) > 1:
                raise SourceError('ambiguous_data_source',
                                  'Multiple data sources match; select source_id explicitly')
        yield batch
    if observed:
        labels['source_id'] = observed.pop()


def _step_minutes(mapping):
    return mapping.sample_seconds / 60


def _budget(gateway, mapping, ref, start, end):
    if expected_points(start, end, _step_minutes(mapping)) > gateway.limits.max_scan_points:
        return result('unavailable', gaps=[gap('query_limit_exceeded', 'Requested interval exceeds scan budget; split the time range', ref)])
    return None


def _failure(error, ref):
    reason = error.reason if isinstance(error, SourceError) else 'source_read_error'
    unavailable = reason in {'source_not_connected', 'method_not_supported', 'statistic_not_supported', 'binding_unavailable'}
    message = str(error) if isinstance(error, SourceError) else 'Configured source data could not be read or validated'
    return result('unavailable' if unavailable else 'error', gaps=[gap(reason, message, ref)])


def _finish(gateway, mapping, ref, start, end, accumulator, data, operation, labels, metadata_verified, database=None):
    step = _step_minutes(mapping)
    quality = accumulator.quality(start, end, step)
    backend = gateway.database if database is None else database
    gaps = []
    if quality['coverage'] != 'complete':
        # Cached samples can cover a wider interval than this particular query.
        from grid_database.database.series import annual_partitions
        missing = [name for _, name, table in annual_partitions(backend, mapping, start, end)
                   if table is None]
        if missing:
            gaps.append(gap('missing_annual_partition', 'Annual partitions are missing from the requested window',
                            ref, missing_tables=missing))
    if not accumulator.count:
        if accumulator.received:
            gaps.append(gap('no_valid_samples', 'Observed samples contain no valid values', ref))
        elif not gaps:
            gaps.append(gap('no_records', 'No samples observed in the requested interval', ref))
        status, data = 'unavailable', None
    else:
        status = 'ok' if quality['coverage'] == 'complete' else 'partial'
        if status == 'partial':
            gaps.append(gap('insufficient_coverage', 'Result describes available source samples only', ref, start=start.isoformat(), end=end.isoformat()))
    if not metadata_verified:
        gaps.append(gap('metadata_unconfirmed', 'Object/indicator meaning or unit has not been confirmed', ref))
        if status == 'ok':
            status = 'partial'
    calculation = {'operation': operation, 'location': 'gateway', 'input_step_minutes': step,
                   'basis': 'source_samples', 'mean_definition': 'arithmetic mean of valid source samples',
                   'extrema_ties': 'earliest occurrence', 'threshold_definition': 'strictly greater; above_days counts distinct local dates',
                   'interval': '[start_time, end_time)', **quality}
    return result(status, data, gaps, {'data_ref': ref, **labels, 'service': 'database',
                                      'start_time': start.isoformat(), 'end_time': end.isoformat(),
                                      **backend.provenance()}, calculation)


def _value_kind_for_unit(unit: str | None) -> str:
    if unit in {'W', 'kW', 'MW', 'GW'}:
        return 'power'
    if unit in {'Wh', 'kWh', 'MWh', 'GWh'}:
        return 'energy'
    return 'unknown'


def _read_series(gateway, mapping, object_id, measurement_id, source_id, ref, start_time, end_time, labels, metadata_verified, database=None,
                 *, retain_invalid_points=False, revision=None):
    start, end = validate_window(start_time, end_time)
    budget = _budget(gateway, mapping, ref, start, end)
    if budget:
        return budget
    accumulator, output = _DatabaseAccumulator(), []
    try:
        batches = _chunks(gateway, mapping, object_id, measurement_id, source_id,
                          start, end, gateway.limits.max_query_seconds, database, revision=revision)
        for batch in _single_source(batches, source_id, labels):
            for point in batch:
                accumulator.add(point, _step_minutes(mapping))
                output.append(point)
                if len(output) > gateway.limits.max_output_points:
                    return result('unavailable', gaps=[gap('result_limit_exceeded', 'Use statistics or a shorter interval', ref)])
        data = {'data_ref': ref, 'unit': labels['unit'], 'points': output}
        response = _finish(gateway, mapping, ref, start, end, accumulator, data, 'series', labels, metadata_verified, database)
        if response.get('status') == 'ok' and isinstance(response.get('calculation'), dict) and output:
            step = _step_minutes(mapping)
            dataset = SimpleNamespace(
                value_kind=_value_kind_for_unit(labels['unit']),
                unit=labels['unit'],
                semantics_confirmed=bool(metadata_verified),
            )
            quality = accumulator.quality(start, end, step)
            summary = sample_summary(dataset, start, end, step, output, accumulator, quality)
            if summary is not None:
                response['calculation']['sample_summary'] = summary
        # Only alignment needs the timestamp of each observed null. A public
        # unavailable series still carries no data, and no values are invented.
        if retain_invalid_points and output and not accumulator.count:
            response['data'] = data
        return response
    except ArgumentRejection:
        raise
    except (SourceError, OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        return _failure(error, ref)


def _read_statistics(gateway, mapping, object_id, measurement_id, source_id, ref, identity, start_time, end_time,
                     statistics, resolution, threshold, cache_mode, labels, metadata_verified, database=None):
    if cache_mode not in {'use', 'refresh', 'bypass'}:
        raise ValueError('cache_mode must be use, refresh or bypass')
    if 'sum' in set(statistics or []):
        return result('unavailable', gaps=[gap('statistic_not_supported', 'sum requires confirmed additive energy bucket semantics', ref)])
    query = StatisticsQuery.model_validate({'data_ref': ref, 'start_time': start_time, 'end_time': end_time,
                                           'statistics': statistics, 'resolution': resolution, 'threshold': threshold})
    start, end = validate_window(query.start_time, query.end_time)
    budget = _budget(gateway, mapping, ref, start, end)
    if budget:
        return budget
    if query.resolution != 'period':
        cursor, groups = bucket_start(start, query.resolution), 0
        while cursor < end:
            groups += 1
            if groups > gateway.limits.max_output_points:
                return result('unavailable', gaps=[gap('result_limit_exceeded', 'Too many statistic buckets', ref)])
            cursor = bucket_end(cursor, query.resolution)
    try:
        response = _cached_statistics(gateway, mapping, object_id, measurement_id, source_id, ref, identity, query, start, end, cache_mode, labels, metadata_verified, database)
    except ArgumentRejection:
        raise
    except (SourceError, OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        response = _failure(error, ref)
    if any(g['reason'] == 'source_changed' for g in response['gaps']):
        return response
    status = response['status']
    return result(status, [{'query': query.model_dump(mode='json'), 'result': response}],
                  subquery_gaps(response, ref, 0),
                  calculation={'operation': 'batch_statistics', 'query_count': 1, 'cache_mode': cache_mode,
                               'cache_hits': int(bool((response.get('calculation') or {}).get('cache_hit')))})


def _cached_statistics(gateway, mapping, object_id, measurement_id, source_id, ref, identity, query, start, end, cache_mode, labels, metadata_verified, database=None):
    from data_gateway.monthly_cache import MonthlySamples
    backend = gateway.database if database is None else database
    requested = sorted(set(query.statistics))
    mode = 'bypass' if gateway.limits.cache_ttl_seconds == 0 or gateway.limits.cache_entries == 0 else cache_mode
    if backend.driver.name == 'dameng' and not backend.snapshot_id:
        mode = 'bypass'
    initial = result('ok')
    # Older segments were not revision-checked after each source fetch.
    cache_identity = {**identity, 'database_sample_format': 3, 'source_revision': labels['source_revision']}
    monthly = MonthlySamples(gateway.cache, gateway.limits, cache_identity, start, end, mode, initial['provenance']['request_id'],
                             lambda left, right, remaining: _chunks(gateway, mapping, object_id, measurement_id, source_id, left, right, remaining, database, revision=labels['source_revision']),
                             gateway.limits.max_query_seconds, step_minutes=_step_minutes(mapping))
    accumulator, buckets = _DatabaseAccumulator(query.threshold), {}
    step = _step_minutes(mapping)
    for batch in _single_source(monthly.batches(), source_id, labels):
        with span('statistics.aggregate'):
            for point in batch:
                accumulator.add(point, step)
                if query.resolution != 'period':
                    bucket = bucket_start(parse_time(point['time']), query.resolution)
                    buckets.setdefault(bucket, _DatabaseAccumulator(query.threshold)).add(point, step)
    data = accumulator.values(requested)
    if query.resolution != 'period':
        points, cursor = [], bucket_start(start, query.resolution)
        while cursor < end:
            until = bucket_end(cursor, query.resolution)
            window_start, window_end = max(start, cursor), min(end, until)
            group = buckets.get(cursor, _DatabaseAccumulator(query.threshold))
            quality = group.quality(window_start, window_end, step)
            points.append({'start_time': cursor.isoformat(), 'end_time': until.isoformat(),
                           'window_start': window_start.isoformat(), 'window_end': window_end.isoformat(),
                           'partial_bucket': window_start != cursor or window_end != until,
                           'statistics': group.values(requested),
                           'status': 'ok' if quality['coverage'] == 'complete' else 'partial', 'calculation': quality})
            cursor = until
        data = {'data_ref': ref, 'unit': labels['unit'], 'resolution': query.resolution, 'summary': data, 'points': points}
    saved = _finish(gateway, mapping, ref, start, end, accumulator, data, 'statistics', labels, metadata_verified, database)
    saved['provenance'].update(initial['provenance'])
    saved['provenance']['served_from_cache'] = monthly.reused > 0
    if monthly.reused:
        saved['provenance']['source_query_ids'] = monthly.source_ids
        saved['provenance']['source_query_id'] = monthly.source_ids[0]
        saved['provenance']['source_queried_at'] = datetime.fromtimestamp(monthly.oldest, timezone(timedelta(hours=8))).isoformat()
    saved['calculation'].update(statistics=requested, threshold=query.threshold, resolution=query.resolution, cache_hit=monthly.hit, cache=monthly.metadata())
    return saved
