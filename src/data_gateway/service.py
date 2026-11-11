"""Compatibility façade for default-provider data operations; the platform uses InstanceContext."""
from .cache import ResultCache
from .catalog import Catalog
from .contracts import gap, result
from .measurement import MeasurementHistoryService, SourceError
from .default_toolsets.corridors.operations import Operations as CorridorsOperations
from .default_toolsets.dataset_search.operations import Operations as DatasetSearchOperations
from .default_toolsets.events.operations import Operations as EventsOperations
from .default_toolsets.forecasts.operations import Operations as ForecastsOperations
from .default_toolsets.network_model.operations import Operations as NetworkModelOperations
from .default_toolsets.objects.operations import Operations as ObjectsOperations
from .default_toolsets.operation.operations import Operations as OperationOperations
from .default_toolsets.readonly_sql.operations import Operations as ReadonlySqlOperations
from .default_toolsets.resources.operations import Operations as ResourcesOperations
from .default_toolsets.service_bus.operations import Operations as ServiceBusOperations
from .default_toolsets.table_access.operations import Operations as TableAccessOperations
from .default_toolsets.weather.operations import Operations as WeatherOperations



class Gateway(CorridorsOperations,DatasetSearchOperations,EventsOperations,ForecastsOperations,NetworkModelOperations,ObjectsOperations,OperationOperations,ReadonlySqlOperations,ResourcesOperations,ServiceBusOperations,TableAccessOperations,WeatherOperations):
    def __init__(self, catalog, measurement=None, data_sources=None):
        self.catalog = catalog
        from .instance_data_sources import InstanceDataSources
        from .providers import ProviderRegistry
        from threading import RLock
        self.data_sources=data_sources or InstanceDataSources(catalog.settings,catalog.root)
        self._source_lock=RLock()
        self._database_provider_initialized=False
        self._network_models=None
        self._network_model_key=None
        self.providers=ProviderRegistry()
        self.record_provider_id=None
        self.series_provider_id=None
        self.limits = catalog.settings.limits
        self._measurement = measurement
        cache_path = (self.catalog.root / self.limits.cache_path).resolve() if self.limits.cache_path is not None else None
        self.cache = ResultCache(cache_path)
        # Explicit provider-library construction retains its historical ready bindings.
        # The platform's zero-tool InstanceContext never constructs this facade.
        # An unavailable saved binding does not abort construction or select another binding.
        if catalog.settings.data_backend=='database':
            from .source_errors import SourceError as BindingError
            try:
                self.database
            except BindingError as error:
                if error.reason!='binding_unavailable':
                    raise

    @property
    def measurement(self):
        with self._source_lock:
            if self._measurement is None:self._measurement=MeasurementHistoryService(self.catalog.settings.measurement)
            return self._measurement

    @measurement.setter
    def measurement(self,value):self._measurement=value

    @property
    def database(self):
        from .instance_data_sources import pinned_backend
        pinned,active=pinned_backend(self,'database')
        if active:return pinned
        backend=self.data_sources.primary()
        if backend is not None:
            with self._source_lock:
                if not self._database_provider_initialized:
                    from .providers import register_database_provider
                    provider_id=('database.primary' if self.providers.has_operation('database.primary','records.query')
                        else register_database_provider(self.providers,backend,self.catalog.settings.database,self))
                    if self.record_provider_id is None:self.record_provider_id=provider_id
                    if self.series_provider_id is None:self.series_provider_id=provider_id
                    self._database_provider_initialized=True
        return backend

    @property
    def metadata_database(self):
        from .instance_data_sources import pinned_backend
        pinned,active=pinned_backend(self,'metadata')
        if active:return pinned
        if self.catalog.settings.metadata_database is None:return self.database
        return self.data_sources.metadata()

    @property
    def source_access(self):return self.data_sources.source_access()

    @property
    def network_models(self):
        model_config=self.catalog.settings.network_models
        if model_config is None:return None
        retired=None
        with self._source_lock:
            # Same generation key as DatabaseContext. close() waits, so it runs after this lock.
            backend=self.database
            if backend is None:return None
            key=(getattr(self.data_sources,'_binding_generation',None),id(backend))
            if self._network_models is not None and self._network_model_key==key:
                return self._network_models
            from .network_models import NetworkModels
            root=self.catalog.root
            binding=backend.provenance().get('binding') or backend.driver.name
            holder=NetworkModels(backend,root/model_config.cache_path/binding,root/model_config.rules_path,
                schema=model_config.schema_name,max_bytes=model_config.max_cache_bytes,ttl_seconds=model_config.ttl_seconds,
                max_rows=model_config.max_source_rows,timeout=model_config.max_build_seconds,cache_dataset_id=model_config.cache_dataset_id,
                source_cache_max_bytes=model_config.source_cache_max_bytes,
                scope_catalog_path=root/model_config.scope_catalog_path if model_config.scope_catalog_path else None)
            retired,self._network_models,self._network_model_key=self._network_models,holder,key
        if retired is not None:retired.close()
        return holder

    @classmethod
    def from_file(cls, path):
        return cls(Catalog.from_file(path))


    def _business_records(self, module, operation, **arguments):
        from .instance_data_sources import call_binding_failure, captured_backends
        from .observations import Observations
        from .transfer_plans import TransferPlans
        from .weather_services import WeatherServices
        from .outage_summary import OutageSummary
        from .database.source_access import DatabaseSourceAccess
        with captured_backends(self) as held:
            failure=call_binding_failure(held)
            if failure is not None:return failure
            backend=held.database
            if backend is None:
                return result('unavailable', gaps=[gap('source_not_connected', 'Database is not configured')])
            service = {'observations': Observations, 'plans': TransferPlans, 'weather': WeatherServices, 'outages': OutageSummary}[module](backend)
            response = DatabaseSourceAccess(backend).response(operation, getattr(service, operation), **arguments)
            if response['status'] == 'ok' and response['data'].get('gaps'):
                response['status'] = 'partial'
                response['gaps'] = [gap(g['reason'], g['message']) for g in response['data']['gaps']]
            return response


    def _resource_service(self, operation, **arguments):
        from .instance_data_sources import call_binding_failure, captured_backends
        from .resource_services import ResourceServices
        from .database.source_access import DatabaseSourceAccess
        with captured_backends(self) as held:
            failure=call_binding_failure(held)
            if failure is not None:return failure
            backend=held.metadata
            if backend is None:
                return result('unavailable', gaps=[gap('metadata_not_connected', 'Business metadata is not configured')])
            service = ResourceServices(backend)
            response = DatabaseSourceAccess(backend).response(operation, getattr(service, operation), **arguments)
            if response['status'] == 'ok' and response['data'].get('gaps'):
                response['status'] = 'partial'
                response['gaps'] = [gap(g['reason'], g['message']) for g in response['data']['gaps']]
            return response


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
