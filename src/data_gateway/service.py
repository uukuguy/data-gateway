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
        self.database = None
        self.metadata_database = None
        from .database.factory import create_backend
        from .database.source_access import DatabaseSourceAccess
        if catalog.settings.data_backend == 'database':
            self.database = create_backend(catalog.settings.database, catalog.root)
        if catalog.settings.metadata_database is not None:
            self.metadata_database = create_backend(catalog.settings.metadata_database, catalog.root)
        else:
            self.metadata_database = self.database
        self.source_access = (DatabaseSourceAccess(self.metadata_database) if self.metadata_database is not None
                              else SourceAccess(catalog.settings.source_metadata, catalog.root))
        self.limits = catalog.settings.limits
        self.measurement = measurement or MeasurementHistoryService(catalog.settings.measurement)
        cache_path = (self.catalog.root / self.limits.cache_path).resolve() if self.limits.cache_path is not None else None
        self.cache = ResultCache(cache_path)

    @classmethod
    def from_file(cls, path):
        return cls(Catalog.from_file(path))

    def discover_measurement_services(self):
        from .measurement_api import discover
        return discover(self)

    def query_measurement_history(self, service, method, request):
        from .measurement_api import query
        return query(self, service, method, request)

    def list_source_tables(self, refresh=False, schema=None, query='', limit=50, offset=0):
        if self.metadata_database is not None:
            return self.source_access.tables(refresh, schema, query, limit, offset)
        return self.source_access.tables(refresh)

    def describe_source_table(self, table):
        if self.metadata_database is None:
            return result('unavailable', gaps=[gap('metadata_not_connected', 'Database metadata is not configured')])
        return self.source_access.response('database_table_schema', self.metadata_database.describe_table, table=table)

    def query_source_records(self, table, columns=None, filters=None, query='', order_by=None, limit=20, offset=0):
        if self.database is None:
            return result('unavailable', gaps=[gap('source_not_connected', 'Database record access is not configured')])
        from .database.source_access import DatabaseSourceAccess
        return DatabaseSourceAccess(self.database).response('database_records', self.database.query_records,
            table=table, columns=columns, filters=filters, query=query, order_by=order_by, limit=limit, offset=offset)

    def _exploration(self, operation, **kwargs):
        from .database.source_access import DatabaseSourceAccess
        from .database.exploration import Exploration
        from .semantic_catalog import SemanticCatalog
        backend = self.database or self.metadata_database
        if backend is None:
            return result('unavailable', gaps=[gap('source_not_connected', 'Database exploration is not configured')])
        semantic = SemanticCatalog(backend, self.catalog.settings.database_series)
        service = semantic if operation in {'search', 'describe'} else Exploration(backend)
        response = DatabaseSourceAccess(backend).response('semantic_exploration_' + operation, getattr(service, operation), **kwargs)
        if response['status'] == 'ok':
            data = response['data']
            if operation in {'prepare', 'query'}:
                data['semantic_context'] = []
                for item in data['tables']:
                    description = semantic.describe(item['table_ref'])
                    # Include fields used by the query, including filter and join keys.
                    request = kwargs['request']
                    refs = set(request.get('columns', [])) | set(request.get('group_by', []))
                    refs.update(x['field'] for x in request.get('filters', []))
                    refs.update(x['field'] for x in request.get('aggregates', []))
                    for join in request.get('joins', []):
                        refs.update([join['left'], join['right']])
                    if not request.get('columns') and not request.get('aggregates'):
                        refs.update(data['outputs'])
                    description['columns'] = [c for c in description['columns'] if item['alias']+'.'+c['name'] in refs]
                    data['semantic_context'].append({'alias':item['alias'], **description})
            elif operation == 'profile':
                description = semantic.describe(kwargs['table'])
                description['columns'] = [c for c in description['columns'] if c['name'] in kwargs['columns']]
                data['semantic_context'] = description
            elif operation == 'check_relation':
                data['semantic_context'] = []
                for side in ['left', 'right']:
                    description = semantic.describe(kwargs[side+'_table'])
                    description['columns'] = [c for c in description['columns'] if c['name'] == kwargs[side+'_field']]
                    data['semantic_context'].append({'side':side, **description})
            if data.get('truncated') or data.get('metadata_search_complete') is False:
                response['status'] = 'partial'
                response['gaps'] = [gap('bounded_exploration', 'Result or metadata search is incomplete; inspect returned scope')]
        return response

    def search_data_catalog(self, query='', limit=20, offset=0):
        return self._exploration('search', query=query, limit=limit, offset=offset)

    def describe_data_table(self, table):
        return self._exploration('describe', table=table)

    def prepare_data_query(self, request):
        return self._exploration('prepare', request=request)

    def execute_data_query(self, request, expected_query_ref=None):
        return self._exploration('query', request=request, expected_query_ref=expected_query_ref)

    def profile_data_table(self, table, columns, filters=None, sample_rows=100):
        return self._exploration('profile', table=table, columns=columns, filters=filters, sample_rows=sample_rows)

    def check_data_relation(self, left_table, left_field, right_table, right_field, sample_rows=50):
        return self._exploration('check_relation', left_table=left_table, left_field=left_field,
                                 right_table=right_table, right_field=right_field, sample_rows=sample_rows)

    def list_metric_coverage_index(self, metric_ref=None, limit=20, offset=0):
        if self.database is None or self.cache.path is None:
            return result('unavailable',gaps=[gap('coverage_index_not_configured','Persistent cache_path is required')])
        from .coverage_index import CoverageIndex, source_revision
        from .database.source_access import DatabaseSourceAccess
        index = CoverageIndex(self.cache.path.with_name(self.cache.path.stem+'.coverage.sqlite'))
        return DatabaseSourceAccess(self.database).response('coverage_index',index.list,
            revision=source_revision(self),metric=metric_ref,limit=limit,offset=offset)

    def align_object_metrics(self, queries, start_time, end_time, bin_seconds):
        from .metric_alignment import MetricAlignment
        return MetricAlignment(self).query(queries, start_time, end_time, bin_seconds)

    def get_metric_coverage_report(self, queries, start_time, end_time, cache_mode='use'):
        if self.database is None:
            return result('unavailable', gaps=[gap('source_not_connected','Database is not configured')])
        from .coverage_report import CoverageReport
        data = CoverageReport(self).query(queries, start_time, end_time, cache_mode)
        partial = not data['all_windows_queried'] or any(x['result']['status'] != 'ok' for x in data['items'])
        return result('partial' if partial else 'ok', data, provenance=self.database.provenance(),
                      gaps=[gap('coverage_items_incomplete','Inspect per-window results')] if partial else [])

    def find_related_objects(self, object_ref, source_type, relation, limit=20, offset=0):
        return self._business_response('reverse', object_ref=object_ref, source_type=source_type,
                                       relation=relation, limit=limit, offset=offset)

    def _business_response(self, operation, **kwargs):
        if self.metadata_database is None:
            return result('unavailable', gaps=[gap('metadata_not_connected', 'Business object source is not configured')])
        from .business import BusinessObjects
        from .database.source_access import DatabaseSourceAccess
        service = BusinessObjects(self.metadata_database)
        response = DatabaseSourceAccess(self.metadata_database).response('business_' + operation, getattr(service, operation), **kwargs)
        if response['status'] == 'ok' and isinstance(response['data'], dict) and response['data'].get('gaps'):
            response['gaps'] = [gap(g['reason'], g['message']) for g in response['data']['gaps']]
            response['status'] = 'partial' if response['data'].get('object') else 'unavailable'
        return response

    def get_network_connectivity(self, station_refs, at_time=None, max_lines=20):
        if self.metadata_database is None:
            return result('unavailable', gaps=[gap('metadata_not_connected', 'Model source is not configured')])
        from .network import NetworkConnectivity
        from .database.source_access import DatabaseSourceAccess
        service = NetworkConnectivity(self.metadata_database, timeout=self.limits.max_query_seconds)
        response = DatabaseSourceAccess(self.metadata_database).response('network_connectivity', service.query,
            station_refs=station_refs, at_time=at_time, max_lines=max_lines)
        if response['status'] == 'ok':
            response['status'] = 'partial'
            response['gaps'] = [gap(g['reason'], g['message']) for g in response['data']['gaps']]
        return response

    def _business_records(self, module, operation, **arguments):
        from .observations import Observations
        from .transfer_plans import TransferPlans
        from .weather_services import WeatherServices
        from .outage_summary import OutageSummary
        from .database.source_access import DatabaseSourceAccess
        if self.database is None:
            return result('unavailable', gaps=[gap('source_not_connected', 'Database is not configured')])
        service = {'observations': Observations, 'plans': TransferPlans, 'weather': WeatherServices, 'outages': OutageSummary}[module](self.database)
        response = DatabaseSourceAccess(self.database).response(operation, getattr(service, operation), **arguments)
        if response['status'] == 'ok' and response['data'].get('gaps'):
            response['status'] = 'partial'
            response['gaps'] = [gap(g['reason'], g['message']) for g in response['data']['gaps']]
        return response

    def find_weather_stations(self, scope=None, name=None, station_ref=None, limit=20, offset=0, expected_query_ref=None):
        return self._business_records('weather','find',scope=scope,name=name,station_ref=station_ref,
            limit=limit,offset=offset,expected_query_ref=expected_query_ref)

    def align_grid_weather_with_metric(self,metric_ref,start_time,end_time,measurement_source_id,weather_source_id):
        return self._business_records('weather','align',gateway=self,metric_ref=metric_ref,start_time=start_time,
            end_time=end_time,measurement_source_id=measurement_source_id,weather_source_id=weather_source_id)

    def summarize_distribution_outages(self,start_time,end_time,device_id=None,feeder_id=None,source_id=None,max_records=500):
        return self._business_records('outages','query',start_time=start_time,end_time=end_time,device_id=device_id,
            feeder_id=feeder_id,source_id=source_id,max_records=max_records)

    def query_grid_weather(self, object_ref, start_time, end_time, source_id=None, max_records=500):
        return self._business_records('observations', 'weather', object_ref=object_ref, start_time=start_time,
            end_time=end_time, source_id=source_id, max_records=max_records)

    def query_distribution_events(self, event_type, start_time, end_time, device_id=None, feeder_id=None, source_id=None, max_records=500, time_selection='start'):
        return self._business_records('observations', 'events', event_type=event_type, start_time=start_time,
            end_time=end_time, device_id=device_id, feeder_id=feeder_id, source_id=source_id, max_records=max_records, time_selection=time_selection)

    def find_transfer_routes(self, route_type, name=None, route_id=None, limit=20, offset=0):
        return self._business_records('plans', 'find', route_type=route_type, name=name, route_id=route_id, limit=limit, offset=offset)

    def query_transfer_plans(self, route_ref, trading_date, plan_type='day_ahead', source_id=None, data_type=None, case_id=None, max_records=20):
        return self._business_records('plans', 'query', route_ref=route_ref, trading_date=trading_date,
            plan_type=plan_type, source_id=source_id, data_type=data_type, case_id=case_id, max_records=max_records)

    def _resource_service(self, operation, **arguments):
        from .resource_services import ResourceServices
        from .database.source_access import DatabaseSourceAccess
        if self.metadata_database is None:
            return result('unavailable', gaps=[gap('metadata_not_connected', 'Business metadata is not configured')])
        service = ResourceServices(self.metadata_database)
        response = DatabaseSourceAccess(self.metadata_database).response(operation, getattr(service, operation), **arguments)
        if response['status'] == 'ok' and response['data'].get('gaps'):
            response['status'] = 'partial'
            response['gaps'] = [gap(g['reason'], g['message']) for g in response['data']['gaps']]
        return response

    def summarize_region_resources(self, scope):
        return self._resource_service('summary',scope=scope)

    def discover_power_resource_types(self):
        return self._resource_service('discover')

    def list_power_resources(self, resource_type, limit=20, offset=0, scope=None, expected_scope_ref=None):
        return self._resource_service('list', resource_type=resource_type, limit=limit, offset=offset,
            scope=scope, expected_scope_ref=expected_scope_ref)

    def get_transfer_route_paths(self, route_ref, limit=10, offset=0, path_id=None):
        return self._business_records('plans', 'paths', route_ref=route_ref, limit=limit, offset=offset, path_id=path_id)

    def get_power_resource(self, object_ref):
        return self._resource_service('get', object_ref=object_ref)

    def get_section_definition(self, object_ref):
        return self._resource_service('section', object_ref=object_ref)

    def list_object_metrics(self, object_ref, limit=50, offset=0, measurement_id=None, query=''):
        if self.metadata_database is None:
            return result('unavailable', gaps=[gap('metadata_not_connected', 'Metric definitions are not configured')])
        from .object_metrics import ObjectMetrics
        from .database.source_access import DatabaseSourceAccess
        return DatabaseSourceAccess(self.metadata_database).response('object_metrics', ObjectMetrics(self).list,
            object_ref=object_ref, limit=limit, offset=offset, measurement_id=measurement_id, query=query)

    def discover_metric_sources(self, metric_ref, start_time, end_time):
        from .object_metrics import ObjectMetrics
        from .database.source_access import DatabaseSourceAccess
        if self.database is None:
            return result('unavailable', gaps=[gap('source_not_connected', 'Database is not configured')])
        return DatabaseSourceAccess(self.database).response('metric_sources', ObjectMetrics(self).sources,
            metric_ref=metric_ref, start_time=start_time, end_time=end_time)

    def query_object_series(self, metric_ref, start_time, end_time, source_id=None, statistics=None,
                            resolution='period', threshold=None, cache_mode='use'):
        from .object_metrics import ObjectMetrics
        try:
            return ObjectMetrics(self).query(metric_ref, start_time, end_time, source_id, statistics, resolution, threshold, cache_mode)
        except SourceError as error:
            return self._failure(error, None)

    def list_region_objects(self, scope, object_type, limit=20, offset=0, expected_scope_ref=None):
        from .region_inventory import RegionInventory
        from .database.source_access import DatabaseSourceAccess
        if self.metadata_database is None:
            return result('unavailable', gaps=[gap('metadata_not_connected','Regional objects are not configured')])
        response=DatabaseSourceAccess(self.metadata_database).response('region_inventory',RegionInventory(self.metadata_database).list,
            scope=scope,object_type=object_type,limit=limit,offset=offset,expected_scope_ref=expected_scope_ref)
        if response['status']=='ok' and response['data'].get('gaps'):
            response['status']='partial'
            response['gaps']=[gap(g['reason'],g['message']) for g in response['data']['gaps']]
        return response

    def get_metric_availability(self, metric_ref, start_year, end_year, source_id=None):
        from .object_metrics import ObjectMetrics
        from .database.source_access import DatabaseSourceAccess
        if self.database is None:
            return result('unavailable', gaps=[gap('source_not_connected','Database is not configured')])
        return DatabaseSourceAccess(self.database).response('metric_availability',ObjectMetrics(self).availability,
            metric_ref=metric_ref,start_year=start_year,end_year=end_year,source_id=source_id)

    def get_region_members(self, scope, limit=50, offset=0, expected_scope_ref=None):
        if self.metadata_database is None:
            return result('unavailable', gaps=[gap('metadata_not_connected', 'Region hierarchy source is not configured')])
        from .region_members import RegionMembers
        from .database.source_access import DatabaseSourceAccess
        service = RegionMembers(self.metadata_database, timeout=self.limits.max_query_seconds)
        return DatabaseSourceAccess(self.metadata_database).response('region_members', service.query,
            scope=scope, limit=limit, offset=offset, expected_scope_ref=expected_scope_ref)

    def discover_region_scopes(self):
        from .regions import discover_region_scopes
        return result('ok', discover_region_scopes(), provenance={'definition_source': 'approved_business_rules', 'source_database_contacted': False})

    def resolve_region_scope(self, scope):
        from .regions import resolve_region_scope
        return result('ok', resolve_region_scope(scope), provenance={'definition_source': 'approved_business_rules', 'source_database_contacted': False})

    def discover_business_services(self):
        from .tool_profiles import publication, SERVICE_TOOLS
        response=self._business_response('discover')
        if response.get('data') is not None:
            profile=publication(self)
            response['data']['tool_publication']=profile
            for service in response['data']['services']:
                tools=sorted(SERVICE_TOOLS.get(service['id'],set()) & set(profile['published_tools']))
                service['published_tools']=tools
                service['live_data_verified']=False
                if not tools:
                    service['implementation']='not_configured'
                elif service['id']=='operation' and tools==['list_object_metrics']:
                    service['implementation']='metadata_only'
        return response

    def find_business_objects(self, object_type, name=None, object_id=None, limit=20, offset=0, query=''):
        return self._business_response('find', object_type=object_type, name=name, object_id=object_id, limit=limit, offset=offset, query=query)

    def get_business_object(self, object_ref):
        return self._business_response('get', object_ref=object_ref)

    def discover_data_capabilities(self):
        from .tool_profiles import publication
        profile=publication(self)
        return result('ok', {'data_backend': self.catalog.settings.data_backend,
            **profile,
            'database_driver': self.database.driver.name if self.database else None,
            'metadata_provider': 'database:' + self.metadata_database.driver.name if self.metadata_database else 'csv_or_unconfigured',
            'metadata_tools': [name for name in ['list_source_tables','describe_source_table','query_source_metadata'] if name in profile['published_tools']],
            'record_tool': 'query_source_records' if self.database else None,
            'semantic_exploration_tools': [name for name in ['search_data_catalog','describe_data_table','prepare_data_query','execute_data_query','profile_data_table','check_data_relation'] if name in profile['published_tools']],
            'database_series': [m.model_dump(mode='json') for m in self.catalog.settings.database_series] if self.database else [],
            'database_series_tool': 'query_database_series' if 'query_database_series' in profile['published_tools'] else None,
            'series_statistics': ['min','max','mean','count','above_count','above_days'],
            'live_data_verified': False,
            'arbitrary_sql': False, 'source_series_requires_explicit_mapping': bool(self.database),
            'metadata_presence_does_not_prove_service_bus_callability': True})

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

    def query_database_series(self, mapping, object_id, measurement_id, start_time, end_time,
                              source_id=None, statistics=None, resolution='period', threshold=None, cache_mode='use'):
        from .database.access import query_series
        return query_series(self, mapping, object_id, measurement_id, start_time, end_time,
                            source_id, statistics, resolution, threshold, cache_mode)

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
            if dataset.backend == 'database':
                from .database.series import read_series
                mapping = next(m for m in self.catalog.settings.database_series if m.id == dataset.database_mapping)
                batch = read_series(self.database, mapping, dataset.object_id, dataset.measurement_id, cursor, stop,
                                    dataset.source_id, max_points=self.limits.max_scan_points, timeout=remaining)
            else:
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
        calculation = {'operation': operation, 'location': 'gateway', 'input_step_minutes': self._step_minutes(dataset),
                       'basis': 'source_samples', 'mean_definition': 'arithmetic mean of valid source samples',
                       'extrema_ties': 'earliest occurrence', 'threshold_definition': 'strictly greater; above_days counts distinct local dates',
                       'interval': '[start_time, end_time)', **quality}
        return result(status, data, gaps, {'data_ref': dataset.id, 'object_name': dataset.object_name,
                                          'indicator': dataset.indicator, 'unit': dataset.unit, 'origin': dataset.origin,
                                          'metadata_source': dataset.metadata_source, 'source_group': dataset.service_group,
                                          'data_revision': dataset.data_revision,
                                          **(self.database.provenance() if dataset.backend == 'database' else {}),
                                          'service': dataset.service if dataset.backend == 'measurement' else 'database' if dataset.backend == 'database' else 'configured_local_source',
                                          'source_id': dataset.source_id, 'source_selection': 'explicit' if dataset.source_id else 'provider_default_or_local',
                                          'start_time': start.isoformat(), 'end_time': end.isoformat()}, calculation)

    @staticmethod
    def _statistics_input(dataset):
        # timeSpace may subsample the selected source table. Never use that
        # display sampling for extrema/aggregation; energy buckets are distinct.
        if dataset.backend == 'measurement' and dataset.data_type not in {10, 11}:
            return dataset.model_copy(update={'step_minutes': dataset.interval_minutes})
        return dataset

    def _step_minutes(self, dataset):
        if dataset.backend == 'database':
            mapping = next(m for m in self.catalog.settings.database_series if m.id == dataset.database_mapping)
            return mapping.sample_seconds / 60
        return dataset.step_minutes

    def _budget(self, dataset, start, end):
        if expected_points(start, end, self._step_minutes(dataset)) > self.limits.max_scan_points:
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
            if dataset is not None and dataset.kind == 'timeseries' and dataset.backend != 'unavailable':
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
                        'provider': self.catalog.settings.database.model_dump(mode='json') if dataset.backend == 'database' else self.catalog.settings.measurement.model_dump(mode='json'), 'local_revision': revision}
            if dataset.backend == 'database':
                identity['mapping'] = next(m.model_dump(mode='json') for m in self.catalog.settings.database_series if m.id == dataset.database_mapping)
                identity['driver_identity'] = self.database.driver.cache_identity()
            initial = result('ok')
            mode = 'bypass' if self.limits.cache_ttl_seconds == 0 or self.limits.cache_entries == 0 else cache_mode
            if dataset.backend == 'database' and self.database.driver.name == 'dameng' and not self.database.snapshot_id:
                mode = 'bypass'
            monthly = MonthlySamples(self.cache, self.limits, identity, start, end, mode,
                                     initial['provenance']['request_id'],
                                     lambda left, right, remaining: self._chunks(dataset, left, right, remaining), timeout)

            def compute():
                accumulator, buckets = Accumulator(query.threshold), {}
                for batch in monthly.batches():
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
