"""电科院服务总线的工具实现。只读 CSV 元数据、已绑定数据引用和量测服务。"""
import time
from ...diagnostics import span
from datetime import datetime, timedelta, timezone

from ...contracts import StatisticsQuery, gap, parse_time, result, subquery_gaps, validate_window
from ...measurement import SourceError
from ...monthly_cache import MonthlySamples
from ...statistics import Accumulator, bucket_end, bucket_start, expected_points, normalize_points


class Operations:
    def discover_measurement_services(self):
        from ...measurement_api import discover
        return discover(self)


    def query_measurement_history(self, service, method, request):
        from ...measurement_api import query
        return query(self, service, method, request)


    def list_source_tables(self, refresh=False, schema=None, query='', limit=50, offset=0):
        if self.catalog.settings.source_metadata is not None:
            access = self._csv_metadata()
            if access is None:
                return result('unavailable', gaps=[gap('metadata_not_connected', 'CSV source metadata is not configured')])
            return access.tables(refresh)
        if self.database is not None:
            from ...database.source_access import DatabaseSourceAccess
            return DatabaseSourceAccess(self.database).tables(refresh=refresh, schema=schema, query=query, limit=limit, offset=offset)
        return result('unavailable', gaps=[gap('metadata_not_connected', 'CSV source metadata is not configured')])


    def query_source_metadata(self, table, query='', filters=None, limit=20, offset=0):
        access = self._csv_metadata()
        if access is None:
            return result('unavailable', gaps=[gap('metadata_not_connected', 'CSV source metadata is not configured')])
        return access.query(table, query, filters, limit, offset)


    def query_source_series(self, table, object_id, measurement_obj_id, measurement_id, start_time, end_time,
                            source_id=None, interval_minutes=1, step_minutes=15, data_type=0, source_method=None):
        access = self._csv_metadata()
        if access is None:
            return result('unavailable', gaps=[gap('metadata_not_connected', 'CSV source metadata is not configured')])
        return access.series(self, table, object_id, measurement_obj_id, measurement_id, start_time, end_time,
                            source_id, interval_minutes, step_minutes, data_type, source_method=source_method)


    def query_source_statistics(self, table, object_id, measurement_obj_id, measurement_id, start_time, end_time,
                                source_id=None, interval_minutes=1, data_type=0, statistics=None,
                                resolution='period', threshold=None, cache_mode='use', step_minutes=None, source_method=None):
        access = self._csv_metadata()
        if access is None:
            return result('unavailable', gaps=[gap('metadata_not_connected', 'CSV source metadata is not configured')])
        return access.series(self, table, object_id, measurement_obj_id, measurement_id, start_time, end_time,
            source_id, interval_minutes, step_minutes if step_minutes is not None else (15 if data_type in {10, 11} else interval_minutes), data_type,
            statistics=['min', 'max', 'mean', 'count'] if statistics is None else statistics, resolution=resolution, threshold=threshold, cache_mode=cache_mode, source_method=source_method)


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


    def get_operation_series(self, data_ref, start_time, end_time):
        bound = self._bound_database(data_ref)
        if bound is not None:
            from ...database.access import query_series
            return query_series(self, bound.database_mapping, bound.object_id, bound.measurement_id, start_time, end_time, bound.source_id)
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
                    accumulator.add(point, self._step_minutes(dataset))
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
            if dataset is not None and dataset.kind == 'timeseries' and dataset.backend not in {'unavailable', 'database'}:
                start, end = validate_window(query.start_time, query.end_time)
                expected += expected_points(start, end, self._step_minutes(self._statistics_input(dataset)))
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
                failures.extend(subquery_gaps(response, query.data_ref, index))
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


    def _csv_metadata(self):
        config = self.catalog.settings.source_metadata
        if config is None:
            return None
        cached = getattr(self, '_service_bus_metadata', None)
        if cached is None:
            from ...source_access import SourceAccess
            cached = SourceAccess(config, self.catalog.root)
            self._service_bus_metadata = cached
        return cached


    def _bound_database(self, data_ref):
        dataset = self.catalog.datasets.get(data_ref)
        if dataset is None or dataset.backend != 'database':
            return None
        return dataset


    def _dataset(self, data_ref):
        dataset = self.catalog.datasets.get(data_ref)
        if dataset is None:
            return None, result('unavailable', gaps=[gap('metric_not_mapped', 'No configured dataset for this data_ref', data_ref)])
        if dataset.kind != 'timeseries':
            raise ValueError('data_ref is not a timeseries')
        if dataset.backend in {'unavailable', 'database'}:
            return None, result('unavailable', gaps=[gap('source_not_connected', 'Service bus series reads a bound local or measurement reference, not the database provider', data_ref)],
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
        quality = accumulator.quality(start, end, self._step_minutes(dataset))
        gaps = []
        if not accumulator.count:
            gaps.append(gap('no_records', 'No valid samples in requested interval; no inference about platform capability', dataset.id))
            status, data = 'unavailable', None
        else:
            status = 'ok' if quality['coverage'] == 'complete' else 'partial'
            if status == 'partial':
                gaps.append(gap('insufficient_coverage', 'Result describes available source samples only', dataset.id, start=start.isoformat(), end=end.isoformat()))
        if not dataset.semantics_confirmed:
            gaps.append(gap('metadata_unconfirmed', 'Object/indicator meaning or unit has not been confirmed', dataset.id))
            if status == 'ok':
                status = 'partial'
        calculation = {'operation': operation, 'location': 'gateway', 'input_step_minutes': self._step_minutes(dataset),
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
        if dataset.backend == 'measurement' and dataset.data_type not in {10, 11}:
            return dataset.model_copy(update={'step_minutes': dataset.interval_minutes})
        return dataset


    def _step_minutes(self, dataset):
        return dataset.step_minutes


    def _budget(self, dataset, start, end):
        if expected_points(start, end, self._step_minutes(dataset)) > self.limits.max_scan_points:
            return result('unavailable', gaps=[gap('query_limit_exceeded', 'Requested interval exceeds scan budget; split the time range', dataset.id)])
        return None


    def _single_statistics(self, query, cache_mode, timeout):
        bound = self._bound_database(query.data_ref)
        if bound is not None:
            from ...database.access import query_series
            response = query_series(self, bound.database_mapping, bound.object_id, bound.measurement_id,
                                    query.start_time, query.end_time, bound.source_id, statistics=list(query.statistics),
                                    resolution=query.resolution, threshold=query.threshold, cache_mode=cache_mode)
            if isinstance(response.get('data'), list) and response['data']:
                return response['data'][0]['result']
            return response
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
                    with span('statistics.aggregate'):
                        for point in batch:
                            accumulator.add(point, self._step_minutes(dataset))
                            if query.resolution != 'period':
                                bucket = bucket_start(parse_time(point['time']), query.resolution)
                                buckets.setdefault(bucket, Accumulator(query.threshold)).add(point, self._step_minutes(dataset))
                data = accumulator.values(statistics)
                if query.resolution != 'period':
                    points, cursor = [], bucket_start(start, query.resolution)
                    while cursor < end:
                        until = bucket_end(cursor, query.resolution)
                        window_start, window_end = max(start, cursor), min(end, until)
                        group = buckets.get(cursor, Accumulator(query.threshold))
                        quality = group.quality(window_start, window_end, self._step_minutes(dataset))
                        points.append({'start_time': cursor.isoformat(), 'end_time': until.isoformat(),
                                       'window_start': window_start.isoformat(), 'window_end': window_end.isoformat(),
                                       'partial_bucket': window_start != cursor or window_end != until,
                                       'statistics': group.values(statistics),
                                       'status': 'ok' if quality['coverage'] == 'complete' else 'partial', 'calculation': quality})
                        cursor = until
                    data = {'data_ref': dataset.id, 'unit': dataset.unit, 'resolution': query.resolution, 'summary': data, 'points': points}
                response = self._finish(dataset, start, end, accumulator, data, 'statistics')
                response['calculation'].update(statistics=statistics, threshold=query.threshold, resolution=query.resolution)
                return response

            saved = compute()
            saved['provenance'].update(initial['provenance'])
            saved['provenance']['served_from_cache'] = monthly.reused > 0
            if monthly.reused:
                saved['provenance']['source_query_ids'] = monthly.source_ids
                saved['provenance']['source_query_id'] = monthly.source_ids[0]
                saved['provenance']['source_queried_at'] = datetime.fromtimestamp(monthly.oldest, timezone(timedelta(hours=8))).isoformat()
            saved['calculation']['cache_hit'] = monthly.hit
            saved['calculation']['cache'] = monthly.metadata()
            return saved
        except (SourceError, OSError, ValueError, TypeError, KeyError, AttributeError) as error:
            return self._failure(error, query.data_ref)
