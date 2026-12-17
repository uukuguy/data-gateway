"""One source-native series decoder; no engine-specific or application-specific logic."""
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
import math
import time
from zoneinfo import ZoneInfo

from data_gateway.contracts import validate_window
from data_gateway.source_errors import SourceError
from data_gateway.statistics import normalize_points


def annual_partitions(backend, mapping, start, end):
    zone = ZoneInfo(mapping.timezone)
    tables = {t.key.casefold(): t for t in backend._catalog()}
    by_name = {}
    for table in tables.values():
        by_name.setdefault(table.name.casefold(), []).append(table)
    final_year = (end.astimezone(zone) - timedelta(microseconds=1)).year
    for year in range(start.astimezone(zone).year, final_year + 1):
        name = mapping.table_pattern.format(year=year)
        table = tables.get(name.casefold())
        if table is None and len(by_name.get(name.casefold(), [])) > 1:
            raise SourceError('source_table_ambiguous', 'Annual source table is ambiguous')
        if table is None and len(by_name.get(name.casefold(), [])) == 1:
            table = by_name[name.casefold()][0]
        yield year, name, table


def read_series(backend, mapping, object_id, measurement_id, start_time, end_time,
                source_id=None, max_points=6_000_000, timeout=120, discover_sources=False):
    start, end = validate_window(start_time, end_time)
    if not object_id or not measurement_id:
        raise ValueError('Exact object and measurement identifiers are required')
    if source_id is not None and mapping.source_column is None:
        raise ValueError('This mapping has no source selector')
    deadline = time.monotonic() + timeout
    zone = ZoneInfo(mapping.timezone)
    points, sources = [], set()
    summaries, missing_tables, sample_count = {}, [], 0
    coverage_samples = {}
    missing_years = []
    partition_count = 0
    for year, name, table in annual_partitions(backend, mapping, start, end):
        partition_count += 1
        if table is None:
            missing_years.append(year)
            missing_tables.append(name)
            continue  # Missing annual tables create coverage gaps, never fabricated values.
        left = max(start, datetime(year, 1, 1, tzinfo=zone))
        right = min(end, datetime(year + 1, 1, 1, tzinfo=zone))
        if left >= right:
            continue
        local_left = left.astimezone(zone)
        midnight = local_left.replace(hour=0, minute=0, second=0, microsecond=0)
        bucket = mapping.bucket_seconds if mapping.value_columns else mapping.sample_seconds
        cursor = midnight + timedelta(seconds=int((local_left-midnight).total_seconds() // bucket) * bucket)
        span = max(1, backend.max_rows // 2) * bucket
        while cursor < right:
            stop = min(right, cursor + timedelta(seconds=span))
            if time.monotonic() >= deadline:
                raise SourceError('source_timeout', 'Database series query deadline exceeded')
            filters = {mapping.object_column: object_id, mapping.measurement_column: measurement_id,
                       mapping.time_column: {'op': 'range', 'value': [cursor.astimezone(zone).replace(tzinfo=None).isoformat(sep=' ', timespec='microseconds'),
                                                                    stop.astimezone(zone).replace(tzinfo=None).isoformat(sep=' ', timespec='microseconds')]}}
            if source_id is not None:
                filters[mapping.source_column] = source_id
            values = mapping.value_columns or [mapping.value_column]
            columns = list(dict.fromkeys([mapping.object_column, mapping.measurement_column, mapping.time_column,
                                           *([mapping.source_column] if mapping.source_column else []), *values]))
            offset = 0
            while True:
                if time.monotonic() >= deadline:
                    raise SourceError('source_timeout', 'Database series query deadline exceeded')
                try:
                    page = backend.query_records(table.key, columns=columns, filters=filters,
                                                 limit=backend.max_rows, offset=offset,
                                                 _temporal_index=bool(mapping.value_columns and mapping.bucket_seconds >= 60))
                except (SourceError, ValueError):
                    raise
                except Exception as exc:
                    reason = 'source_timeout' if time.monotonic() >= deadline or 'timeout' in str(exc).lower() else 'database_read_error'
                    raise SourceError(reason, 'Database source query could not be completed') from exc
                for row in page['rows']:
                    stamp = datetime.fromisoformat(str(row[mapping.time_column]).replace('Z', '+00:00'))
                    stamp = stamp.replace(tzinfo=zone) if stamp.tzinfo is None else stamp.astimezone(zone)
                    selected_source = row.get(mapping.source_column) if mapping.source_column else None
                    sources.add(selected_source)
                    if not discover_sources and source_id is None and len(sources) > 1:
                        raise SourceError('ambiguous_data_source', 'Multiple data sources match; select source_id explicitly')
                    for index, column in enumerate(values):
                        point_time = stamp + timedelta(seconds=index * mapping.sample_seconds)
                        if not start <= point_time < end:
                            continue
                        raw = row[column]
                        if raw is None:
                            number = None
                        else:
                            try:
                                exact = Decimal(str(raw)); number = float(exact)
                            except (InvalidOperation, ValueError, OverflowError) as exc:
                                raise SourceError('source_protocol_error', 'Source measurement is not a finite number') from exc
                            if not exact.is_finite() or not math.isfinite(number):
                                raise SourceError('source_protocol_error', 'Source measurement is not a finite number')
                        sample_count += 1
                        if sample_count > max_points:
                            raise SourceError('source_response_limit', 'Database sample limit exceeded; shorten the window')
                        if discover_sources:
                            summary = summaries.setdefault(selected_source, {'source_id': selected_source,
                                'sample_records': 0, 'non_null_records': 0, 'first_time': point_time.isoformat(),
                                'last_time': point_time.isoformat(), 'tables': set()})
                            summary['sample_records'] += 1
                            summary['non_null_records'] += int(raw is not None)
                            summary['first_time'] = min(summary['first_time'], point_time.isoformat())
                            summary['last_time'] = max(summary['last_time'], point_time.isoformat())
                            summary['tables'].add(table.key)
                            coverage_samples.setdefault(selected_source, {}).setdefault(point_time, []).append(None if raw is None else Decimal(str(raw)))
                            continue
                        points.append({'time': point_time.isoformat(), 'value': number, 'valid': raw is not None,
                                       'source_value': None if raw is None else str(raw), 'source_table': table.key,
                                       'source_id': selected_source})
                        if len(points) > max_points:
                            raise SourceError('source_response_limit', 'Database sample limit exceeded; shorten the window')
                if page['next_offset'] is None:
                    break
                if not page['stable_ordering']:
                    raise SourceError('source_order_ambiguous', 'Cannot continue a non-unique source page without risking lost rows')
                offset = page['next_offset']
            cursor = stop
    if discover_sources:
        from grid_database.database.coverage import summarize_coverage
        for source, summary in summaries.items():
            if 86400 % mapping.sample_seconds:
                summary['coverage'] = {'complete': False, 'reason': 'native_grid_alignment_unverified'}
            else:
                summary['coverage'] = summarize_coverage(coverage_samples[source], start, end, mapping.sample_seconds, zone)
        return {'sources': [{**v, 'tables': sorted(v['tables'])} for v in summaries.values()],
                **({'partition_scope': dict(mapping_id=mapping.id, timezone=mapping.timezone,
                                            missing_years=missing_years,
                                            all_requested_partitions_missing=len(missing_years) == partition_count)}
                   if missing_years and '{year}' in mapping.table_pattern and backend.driver.name == 'sqlite' else {}),
                'has_source_column': mapping.source_column is not None,
                'missing_tables': missing_tables, 'window_start': start.isoformat(), 'window_end': end.isoformat(),
                'scan_complete': not missing_tables, 'coverage_complete': False,
                'limitations': ['Counts are source sample records, not unique timestamps or continuity guarantees',
                                'Missing annual tables and null values are not filled; sources are never merged']}
    return normalize_points(points, start, end, count_duplicates=True)
