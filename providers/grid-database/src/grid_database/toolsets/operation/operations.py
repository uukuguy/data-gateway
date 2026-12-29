"""电科院达梦数据库的运行量测。不读取服务总线或 CSV 元数据。"""
from data_gateway.contracts import gap, result
from data_gateway.source_errors import SourceError



class Operations:
    def list_metric_coverage_index(self, metric_ref=None, limit=20, offset=0, expected_index_ref=None):
        from data_gateway.instance_data_sources import call_binding_failure, captured_backends
        with captured_backends(self) as held:
            failure=call_binding_failure(held)
            if failure is not None:return failure
            from grid_database.domain.coverage_index import CoverageIndex, check_source_revision, source_revision
            index = CoverageIndex.for_cache(self.cache) if held.database is not None else None
            if index is None:
                return result('unavailable',gaps=[gap('coverage_index_not_configured','Persistent cache_path is required')])
            from grid_database.database.source_access import DatabaseSourceAccess
            def read_page():
                revision = source_revision(self)
                page = index.list(revision, metric=metric_ref, limit=limit, offset=offset,
                                  expected_index_ref=expected_index_ref)
                check_source_revision(self, revision)
                return page
            return DatabaseSourceAccess(held.database).response('coverage_index', read_page)


    def align_object_metrics(self, queries, start_time, end_time, bin_seconds):
        from data_gateway.instance_data_sources import call_binding_failure, captured_backends
        from grid_database.domain.metric_alignment import MetricAlignment
        with captured_backends(self) as held:
            failure=call_binding_failure(held)
            if failure is not None:return failure
            try:
                return MetricAlignment(self).query(queries, start_time, end_time, bin_seconds)
            except SourceError as error:
                return self._failure(error, None)


    def get_metric_coverage_report(self, queries, start_time, end_time, cache_mode='use'):
        from data_gateway.instance_data_sources import call_binding_failure, captured_backends
        with captured_backends(self) as held:
            failure=call_binding_failure(held)
            if failure is not None:return failure
            if held.database is None:
                return result('unavailable', gaps=[gap('source_not_connected','Database is not configured')])
            from grid_database.domain.coverage_report import CoverageReport
            try:
                data = CoverageReport(self).query(queries, start_time, end_time, cache_mode)
            except SourceError as exc:
                status = 'unavailable' if exc.reason in {'source_not_connected', 'binding_unavailable'} else 'error'
                return result(status, gaps=[gap(exc.reason, str(exc), **exc.scope)], provenance=held.database.provenance())
            partial = not data['all_windows_queried'] or any(x['result']['status'] != 'ok' for x in data['items'])
            return result('partial' if partial else 'ok', data, provenance=held.database.provenance(),
                          gaps=[gap('coverage_items_incomplete','Inspect per-window results')] if partial else [])


    def list_object_metrics(self, object_ref, limit=50, offset=0, measurement_id=None, query='', expected_definition_revision=None):
        from data_gateway.instance_data_sources import call_binding_failure, captured_backends
        with captured_backends(self) as held:
            failure=call_binding_failure(held)
            if failure is not None:return failure
            if held.metadata is None:
                return result('unavailable', gaps=[gap('metadata_not_connected', 'Metric definitions are not configured')])
            from grid_database.domain.object_metrics import ObjectMetrics
            from grid_database.database.source_access import DatabaseSourceAccess
            from grid_database.navigation_policy import navigate_object_metrics
            return navigate_object_metrics(DatabaseSourceAccess(held.metadata).response('object_metrics', ObjectMetrics(self).list,
                object_ref=object_ref, limit=limit, offset=offset, measurement_id=measurement_id, query=query, expected_definition_revision=expected_definition_revision))


    def discover_metric_sources(self, metric_ref, start_time, end_time):
        from data_gateway.instance_data_sources import call_binding_failure, captured_backends
        from grid_database.domain.object_metrics import ObjectMetrics
        from grid_database.database.source_access import DatabaseSourceAccess
        with captured_backends(self) as held:
            failure=call_binding_failure(held)
            if failure is not None:return failure
            if held.database is None:
                return result('unavailable', gaps=[gap('source_not_connected', 'Database is not configured')])
            from grid_database.navigation_policy import navigate_metric_sources
            return navigate_metric_sources(
                DatabaseSourceAccess(held.database).response('metric_sources', ObjectMetrics(self).sources,
                    metric_ref=metric_ref, start_time=start_time, end_time=end_time),
                metric_ref=metric_ref,
                start_time=start_time,
                end_time=end_time,
            )


    def query_object_series(self, metric_ref, start_time, end_time, source_id=None, statistics=None,
                            resolution='period', threshold=None, cache_mode='use'):
        from data_gateway.instance_data_sources import call_binding_failure, captured_backends
        from grid_database.domain.object_metrics import ObjectMetrics
        with captured_backends(self) as held:
            failure=call_binding_failure(held)
            if failure is not None:return failure
            try:
                return ObjectMetrics(self).query(metric_ref, start_time, end_time, source_id, statistics, resolution, threshold, cache_mode)
            except SourceError as error:
                return self._failure(error, None)


    def get_metric_availability(self, metric_ref, start_year, end_year, source_id=None):
        from data_gateway.instance_data_sources import call_binding_failure, captured_backends
        from grid_database.domain.object_metrics import ObjectMetrics
        from grid_database.database.source_access import DatabaseSourceAccess
        with captured_backends(self) as held:
            failure=call_binding_failure(held)
            if failure is not None:return failure
            if held.database is None:
                return result('unavailable', gaps=[gap('source_not_connected','Database is not configured')])
            return DatabaseSourceAccess(held.database).response('metric_availability',ObjectMetrics(self).availability,
                metric_ref=metric_ref,start_year=start_year,end_year=end_year,source_id=source_id)


    def query_database_series(self, mapping, object_id, measurement_id, start_time, end_time,
                              source_id=None, statistics=None, resolution='period', threshold=None, cache_mode='use',
                              *, retain_invalid_points=False):
        from data_gateway.instance_data_sources import call_binding_failure, captured_backends
        with captured_backends(self) as held:
            failure=call_binding_failure(held)
            if failure is not None:return failure
            if self.series_provider_id is None:
                return result('unavailable', gaps=[gap('source_not_connected', 'Database data access is not enabled')])
            return self.providers.execute(self.series_provider_id, 'series.query',
                mapping=mapping, object_id=object_id, measurement_id=measurement_id,
                start_time=start_time, end_time=end_time, source_id=source_id,
                statistics=statistics, resolution=resolution, threshold=threshold, cache_mode=cache_mode,
                **({'retain_invalid_points': True} if retain_invalid_points else {}))


    def _failure(self, error, data_ref=None):
        reason = error.reason if isinstance(error, SourceError) else 'source_read_error'
        unavailable = reason in {'source_not_connected', 'method_not_supported', 'statistic_not_supported', 'binding_unavailable'}
        message = str(error) if isinstance(error, SourceError) else 'Configured source data could not be read or validated'
        return result('unavailable' if unavailable else 'error', gaps=[gap(reason, message, data_ref)])
