"""Gateway data semantics and statistics. No summer-specific calculations."""
from datetime import datetime, timedelta, timezone
import time

from .cache import ResultCache
from .monthly_cache import MonthlySamples
from .catalog import Catalog
from .contracts import StatisticsQuery, gap, parse_time, result, validate_window
from .measurement import MeasurementHistoryService, SourceError
from .statistics import Accumulator, bucket_end, bucket_start, expected_points, normalize_points

RECORD_TYPES = {'fault', 'disaster', 'maintenance', 'risk', 'demand_response', 'capacity', 'project', 'plan', 'forecast', 'constraint', 'operation'}


class Gateway:
    def __init__(self, catalog, measurement=None):
        self.catalog = catalog
        from .source_access import SourceAccess
        self.source_access = SourceAccess(catalog.settings.source_metadata,catalog.root)
        self.limits = catalog.settings.limits
        self.measurement = measurement or MeasurementHistoryService(catalog.settings.measurement)
        cache_path = (self.catalog.root / self.limits.cache_path).resolve() if self.limits.cache_path is not None else None
        self.cache = ResultCache(cache_path)

    @classmethod
    def from_file(cls, path):
        return cls(Catalog.from_file(path))

    def list_source_tables(self, refresh=False):
        return self.source_access.tables(refresh)

    def query_source_metadata(self, table, query='', filters=None, limit=20, offset=0):
        return self.source_access.query(table,query,filters,limit,offset)

    def query_source_series(self, table, object_id, measurement_obj_id, measurement_id, start_time, end_time,
                            source_id=None, interval_minutes=1, step_minutes=15, data_type=0, source_method=None):
        return self.source_access.series(self,table,object_id,measurement_obj_id,measurement_id,start_time,end_time,
                                        source_id,interval_minutes,step_minutes,data_type,source_method=source_method)

    def query_source_statistics(self, table, object_id, measurement_obj_id, measurement_id, start_time, end_time,
                                source_id=None, interval_minutes=1, data_type=0, statistics=None,
                                resolution='period', threshold=None, cache_mode='use', step_minutes=None, source_method=None):
        return self.source_access.series(self,table,object_id,measurement_obj_id,measurement_id,start_time,end_time,
            source_id,interval_minutes,step_minutes if step_minutes is not None else (15 if data_type in {10,11} else interval_minutes),data_type,
            statistics=['min','max','mean','count'] if statistics is None else statistics,resolution=resolution,threshold=threshold,cache_mode=cache_mode,source_method=source_method)

    def find_operation_data(self, query='', kind=None, include_unmapped=False):
        if kind is not None and kind not in {'timeseries', 'records', 'snapshot', 'documents'}:
            raise ValueError('unknown dataset kind')
        tokens = query.lower().split()
        matches = [self.catalog.describe(d) for d in self.catalog.datasets.values()
                   if (include_unmapped or d.backend != 'unavailable') and (kind is None or d.kind == kind) and
                   all(token in ' '.join([d.id, d.object_name, d.indicator, d.definition, *d.aliases]).lower() for token in tokens)]
        return result('ok' if matches else 'unavailable', matches,
                      [] if matches else [gap('metric_not_mapped', 'No catalog match; use a shorter object or indicator name')],
                      calculation={'operation': 'catalog_discovery', 'scope': 'gateway_configuration', 'upstream_catalog_discovered': False})

    def _dataset(self, data_ref):
        dataset = self.catalog.datasets.get(data_ref)
        if dataset is None:
            return None, result('unavailable', gaps=[gap('metric_not_mapped', 'No configured dataset for this data_ref', data_ref)])
        if dataset.kind != 'timeseries':
            raise ValueError('data_ref is not a timeseries')
        if dataset.backend == 'unavailable':
            return None, result('unavailable', gaps=[gap('source_not_connected', 'No data-side mapping configured; no remote query was attempted', data_ref)],
                                provenance={'data_ref': data_ref, 'source_request_attempted': False})
        if dataset.backend == 'measurement' and self.catalog.settings.measurement.mode == 'disabled':
            return None, result('unavailable', gaps=[gap('source_not_connected', 'Measurement access is disabled in gateway configuration', data_ref)],
                                provenance={'data_ref': data_ref, 'source_request_attempted': False})
        return dataset, None

    def _chunks(self, dataset, start, end, timeout=None):
        deadline = time.monotonic() + (self.limits.max_query_seconds if timeout is None else timeout)
        points = self.catalog.load(dataset) if dataset.backend == 'local' else None
        if points is not None and not isinstance(points, list):
            raise SourceError('source_protocol_error', 'Local timeseries must be a list of points')
        cursor = start
        while cursor < end:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SourceError('source_timeout', 'Total query time budget exceeded')
            stop = min(end, cursor + timedelta(days=self.limits.chunk_days))
            batch = points if points is not None else self.measurement.query_series(dataset, cursor, stop, timeout=remaining)
            yield normalize_points(batch, cursor, stop)
            cursor = stop

    def _failure(self, error, data_ref=None):
        reason = error.reason if isinstance(error, SourceError) else 'source_read_error'
        unavailable = reason in {'source_not_connected', 'method_not_supported', 'statistic_not_supported'}
        message = str(error) if isinstance(error, SourceError) else 'Configured source data could not be read or validated'
        return result('unavailable' if unavailable else 'error', gaps=[gap(reason, message, data_ref)])

    def _finish(self, dataset, start, end, accumulator, data, operation):
        quality = accumulator.quality(start, end, dataset.step_minutes)
        gaps = []
        if not accumulator.count:
            gaps.append(gap('no_records', 'No valid samples in requested interval; no inference about platform capability', dataset.id))
            status = 'unavailable'
            data = None
        else:
            status = 'ok' if quality['coverage'] == 'complete' else 'partial'
            if status == 'partial':
                gaps.append(gap('insufficient_coverage', 'Result describes available source samples only', dataset.id,
                                start=start.isoformat(), end=end.isoformat()))
        if not dataset.semantics_confirmed:
            gaps.append(gap('metadata_unconfirmed', 'Object/indicator meaning or unit has not been confirmed', dataset.id))
            if status == 'ok':
                status = 'partial'
        calculation = {'operation': operation, 'location': 'gateway', 'input_step_minutes': dataset.step_minutes,
                       'basis': 'source_samples', 'mean_definition': 'arithmetic mean of valid source samples',
                       'extrema_ties': 'earliest occurrence', 'threshold_definition': 'strictly greater; above_days counts distinct local dates',
                       'interval': '[start_time, end_time)', **quality}
        return result(status, data, gaps, {'data_ref': dataset.id, 'object_name': dataset.object_name,
                                          'indicator': dataset.indicator, 'unit': dataset.unit, 'origin': dataset.origin,
                                          'metadata_source': dataset.metadata_source, 'source_group': dataset.service_group,
                                          'data_revision': dataset.data_revision,
                                          'service': dataset.service if dataset.backend == 'measurement' else 'configured_local_source',
                                          'source_id': dataset.source_id, 'source_selection': 'explicit' if dataset.source_id else 'provider_default_or_local',
                                          'start_time': start.isoformat(), 'end_time': end.isoformat()}, calculation)

    @staticmethod
    def _statistics_input(dataset):
        # timeSpace may subsample the selected source table. Never use that
        # display sampling for extrema/aggregation; energy buckets are distinct.
        if dataset.backend == 'measurement' and dataset.data_type not in {10, 11}:
            return dataset.model_copy(update={'step_minutes': dataset.interval_minutes})
        return dataset

    def _budget(self, dataset, start, end):
        if expected_points(start, end, dataset.step_minutes) > self.limits.max_scan_points:
            return result('unavailable', gaps=[gap('query_limit_exceeded', 'Requested interval exceeds scan budget; split the time range', dataset.id)])
        return None

    def get_operation_series(self, data_ref, start_time, end_time):
        start, end = validate_window(start_time, end_time)
        dataset, error = self._dataset(data_ref)
        if error:
            return error
        budget = self._budget(dataset, start, end)
        if budget:
            return budget
        accumulator, output = Accumulator(), []
        try:
            for batch in self._chunks(dataset, start, end):
                for point in batch:
                    accumulator.add(point, dataset.step_minutes)
                    output.append(point)
                    if len(output) > self.limits.max_output_points:
                        return result('unavailable', gaps=[gap('result_limit_exceeded', 'Use statistics or a shorter interval', data_ref)])
            return self._finish(dataset, start, end, accumulator,
                                {'data_ref': data_ref, 'unit': dataset.unit, 'points': output}, 'series')
        except (SourceError, OSError, ValueError, TypeError, KeyError, AttributeError) as error:
            return self._failure(error, data_ref)

    def get_operation_statistics(self, queries, cache_mode='use'):
        if cache_mode not in {'use', 'refresh', 'bypass'}:
            raise ValueError('cache_mode must be use, refresh or bypass')
        if not 1 <= len(queries) <= self.limits.max_batch_queries:
            raise ValueError('queries exceeds configured batch size or is empty')
        requests = [StatisticsQuery.model_validate(q) for q in queries]
        expected, groups = 0, 0
        for query in requests:
            dataset = self.catalog.datasets.get(query.data_ref)
            if dataset is not None and dataset.kind != 'timeseries':
                raise ValueError('Statistics queries require timeseries data_ref')
            if dataset is not None and dataset.kind == 'timeseries' and dataset.backend != 'unavailable':
                start, end = validate_window(query.start_time, query.end_time)
                expected += expected_points(start, end, self._statistics_input(dataset).step_minutes)
                if query.resolution == 'period':
                    groups += 1
                else:
                    cursor = bucket_start(start, query.resolution)
                    while cursor < end and groups <= self.limits.max_output_points:
                        groups += 1
                        cursor = bucket_end(cursor, query.resolution)
        if groups > self.limits.max_output_points:
            return result('unavailable', gaps=[gap('result_limit_exceeded', 'Batch exceeds total output group budget; split queries')])
        if expected > self.limits.max_scan_points:
            return result('unavailable', gaps=[gap('query_limit_exceeded', 'Batch exceeds total scan budget; split queries')])
        deadline = time.monotonic() + self.limits.max_query_seconds
        rows, failures = [], []
        output_groups = 0
        for index, query in enumerate(requests):
            remaining = deadline - time.monotonic()
            response = (self._single_statistics(query, cache_mode, remaining) if remaining > 0 else
                        self._failure(SourceError('source_timeout', 'Batch time budget exceeded'), query.data_ref))
            rows.append({'query': query.model_dump(mode='json'), 'result': response})
            if response['status'] != 'ok':
                failures.append(gap('query_' + response['status'], 'See this subquery result for details', query.data_ref, query_index=index))
            output_groups += len((response['data'] or {}).get('points', [])) if isinstance(response['data'], dict) else 0
            if output_groups > self.limits.max_output_points:
                return result('unavailable', gaps=[gap('result_limit_exceeded', 'Batch output exceeds group limit; split queries')])
        statuses = [row['result']['status'] for row in rows]
        status = ('ok' if all(s == 'ok' for s in statuses) else
                  'partial' if any(s in {'ok', 'partial'} for s in statuses) else
                  'error' if 'error' in statuses else 'unavailable')
        return result(status, rows, failures, calculation={'operation': 'batch_statistics', 'query_count': len(rows),
                                                         'expected_scan_points': expected, 'cache_mode': cache_mode,
                                                         'cache_hits': sum(bool((r['result'].get('calculation') or {}).get('cache_hit')) for r in rows)})

    def _single_statistics(self, query, cache_mode, timeout):
        start, end = validate_window(query.start_time, query.end_time)
        statistics = sorted(set(query.statistics))
        dataset, error = self._dataset(query.data_ref)
        if error:
            return error
        dataset = self._statistics_input(dataset)
        if 'sum' in statistics and (dataset.value_kind != 'energy' or not dataset.semantics_confirmed):
            return result('unavailable', gaps=[gap('statistic_not_supported', 'sum requires confirmed additive energy bucket semantics', dataset.id)])
        budget = self._budget(dataset, start, end)
        if budget:
            return budget
        # Bound bucket materialization before reading a source, including cache hits.
        if query.resolution != 'period':
            cursor, groups = bucket_start(start, query.resolution), 0
            while cursor < end:
                groups += 1
                if groups > self.limits.max_output_points:
                    return result('unavailable', gaps=[gap('result_limit_exceeded', 'Too many statistic buckets', dataset.id)])
                cursor = bucket_end(cursor, query.resolution)
        try:
            revision = None
            if dataset.backend == 'local':
                path = (self.catalog.root / dataset.path).resolve()
                stamp = path.stat()
                revision = (str(path), stamp.st_mtime_ns, stamp.st_size, stamp.st_ino)
            identity = {'dataset': dataset.model_dump(mode='json'),
                        'provider': self.catalog.settings.measurement.model_dump(mode='json'), 'local_revision': revision}
            initial = result('ok')
            mode = 'bypass' if self.limits.cache_ttl_seconds == 0 or self.limits.cache_entries == 0 else cache_mode
            monthly = MonthlySamples(self.cache, self.limits, identity, start, end, mode,
                                     initial['provenance']['request_id'],
                                     lambda left, right, remaining: self._chunks(dataset, left, right, remaining), timeout)

            def compute():
                accumulator, buckets = Accumulator(query.threshold), {}
                for batch in monthly.batches():
                    for point in batch:
                        accumulator.add(point, dataset.step_minutes)
                        if query.resolution != 'period':
                            bucket = bucket_start(parse_time(point['time']), query.resolution)
                            buckets.setdefault(bucket, Accumulator(query.threshold)).add(point, dataset.step_minutes)
                data = accumulator.values(statistics)
                if query.resolution != 'period':
                    points, cursor = [], bucket_start(start, query.resolution)
                    while cursor < end:
                        until = bucket_end(cursor, query.resolution)
                        window_start, window_end = max(start, cursor), min(end, until)
                        group = buckets.get(cursor, Accumulator(query.threshold))
                        quality = group.quality(window_start, window_end, dataset.step_minutes)
                        points.append({'start_time': cursor.isoformat(), 'end_time': until.isoformat(),
                                       'window_start': window_start.isoformat(), 'window_end': window_end.isoformat(),
                                       'partial_bucket': window_start != cursor or window_end != until,
                                       'statistics': group.values(statistics),
                                       'status': 'ok' if quality['coverage'] == 'complete' else 'partial', 'calculation': quality})
                        cursor = until
                    data = {'data_ref': dataset.id, 'unit': dataset.unit, 'resolution': query.resolution,
                            'summary': data, 'points': points}
                response = self._finish(dataset, start, end, accumulator, data, 'statistics')
                response['calculation'].update(statistics=statistics, threshold=query.threshold, resolution=query.resolution)
                return response

            saved = compute()
            saved['provenance'].update(initial['provenance'])
            saved['provenance']['served_from_cache'] = monthly.reused > 0
            if monthly.reused:
                saved['provenance']['source_query_ids'] = monthly.source_ids
                saved['provenance']['source_query_id'] = monthly.source_ids[0]
                saved['provenance']['source_queried_at'] = datetime.fromtimestamp(
                    monthly.oldest, timezone(timedelta(hours=8))).isoformat()
            saved['calculation']['cache_hit'] = monthly.hit
            saved['calculation']['cache'] = monthly.metadata()
            return saved
        except (SourceError, OSError, ValueError, TypeError, KeyError, AttributeError) as error:
            return self._failure(error, query.data_ref)

    def _local_query(self, kind, predicate, match, limit, offset):
        if not 1 <= limit <= 1000 or offset < 0:
            raise ValueError('limit must be 1..1000 and offset nonnegative')
        sources = [d for d in self.catalog.datasets.values() if d.kind == kind and predicate(d)]
        if not sources:
            return result('unavailable', gaps=[gap('source_not_connected', f'No configured {kind} source for this request')])
        rows, gaps, origins, failures = [], [], {}, 0
        for dataset in sources:
            if dataset.backend != 'local':
                gaps.append(gap('source_not_connected', 'Data source is not connected', dataset.id))
                continue
            try:
                values = self.catalog.load(dataset)
                if not isinstance(values, list):
                    raise ValueError('record source must be a list')
                matched = []
                for row in values:
                    if not isinstance(row, dict):
                        raise ValueError('record must be an object')
                    if match(row):
                        matched.append({**row, 'data_ref': dataset.id, 'origin': dataset.origin})
                rows.extend(matched)
                origins[dataset.id] = dataset.origin
                if matched and not dataset.semantics_confirmed:
                    gaps.append(gap('metadata_unconfirmed', 'Source metadata has not been confirmed', dataset.id))
            except (SourceError, OSError, ValueError, TypeError, KeyError, AttributeError):
                failures += 1
                gaps.append(gap('source_read_error', 'Configured source could not be read or validated', dataset.id))
        if not rows:
            return result('error' if failures else 'unavailable', gaps=gaps or [gap('no_records', 'No matching records')])
        return result('partial' if gaps else 'ok', rows[offset:offset + limit], gaps,
                      {'sources': origins, 'total_matches': len(rows), 'offset': offset,
                       'next_offset': offset + limit if offset + limit < len(rows) else None})

    def query_operation_records(self, record_type, object_name, start_time, end_time, limit=100, offset=0):
        if record_type not in RECORD_TYPES:
            raise ValueError('record_type must be one of: ' + ', '.join(sorted(RECORD_TYPES)))
        start, end = validate_window(start_time, end_time)
        def match(row):
            if row.get('object_name') != object_name:
                return False
            at = parse_time(row.get('start_time', row.get('time')))
            until = parse_time(row['end_time']) if row.get('end_time') else None
            return at < end and until > start if until else start <= at < end
        return self._local_query('records', lambda d: d.record_type == record_type and d.object_name == object_name, match, limit, offset)

    def get_network_snapshot(self, object_name, at_time):
        at = parse_time(at_time)
        def match(row):
            return (row.get('object_name') == object_name and parse_time(row['valid_from']) <= at and
                    (not row.get('valid_to') or at < parse_time(row['valid_to'])))
        response = self._local_query('snapshot', lambda d: d.object_name == object_name, match, 1000, 0)
        if response['data']:
            if len(response['data']) != 1 or response['provenance'].get('next_offset'):
                return result('unavailable', gaps=[gap('ambiguous_snapshot', 'Multiple snapshots are valid at this time; fix source version intervals')])
            response['data'] = response['data'][0]
        return response

    def search_operation_documents(self, query, object_name=None, limit=20, offset=0):
        if not query.strip():
            raise ValueError('query cannot be empty')
        tokens = query.lower().split()
        def match(row):
            if object_name and row.get('object_name') != object_name:
                return False
            if not all(key in row for key in ('title', 'text', 'source', 'locator')):
                raise ValueError('document requires title/text/source/locator')
            return all(t in (row['title'] + ' ' + row['text']).lower() for t in tokens)
        response = self._local_query('documents', lambda d: object_name is None or d.object_name == object_name, match, limit, offset)
        for row in response['data'] or []:
            text = row.pop('text')
            first = text.lower().find(tokens[0])
            begin = max(0, first - 200)
            row['excerpt'] = text[begin:begin + 1200]
            row['excerpt_start'] = begin
            row['excerpt_truncated'] = len(text) > len(row['excerpt'])
        return response
