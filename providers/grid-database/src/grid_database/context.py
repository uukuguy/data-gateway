"""Database-only execution context managed by the gateway host."""
from data_gateway.cache import ResultCache
from data_gateway.catalog import Catalog
from data_gateway.contracts import gap, result
from data_gateway.source_errors import SourceError
from grid_database.toolsets.corridors.operations import Operations as CorridorsOperations
from grid_database.toolsets.events.operations import Operations as EventsOperations
from grid_database.toolsets.forecasts.operations import Operations as ForecastsOperations
from grid_database.toolsets.network_model.operations import Operations as NetworkModelOperations
from grid_database.toolsets.objects.operations import Operations as ObjectsOperations
from grid_database.toolsets.operation.operations import Operations as OperationOperations
from grid_database.toolsets.readonly_sql.operations import Operations as ReadonlySqlOperations
from grid_database.toolsets.resources.operations import Operations as ResourcesOperations
from grid_database.toolsets.table_access.operations import Operations as TableAccessOperations
from grid_database.toolsets.weather.operations import Operations as WeatherOperations



class DatabaseContext(CorridorsOperations,EventsOperations,ForecastsOperations,NetworkModelOperations,ObjectsOperations,OperationOperations,ReadonlySqlOperations,ResourcesOperations,TableAccessOperations,WeatherOperations):
    def __init__(self, catalog, data_sources=None):
        self.catalog = catalog
        from data_gateway.instance_data_sources import InstanceDataSources
        from data_gateway.providers import ProviderRegistry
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
        cache_path = (self.catalog.root / self.limits.cache_path).resolve() if self.limits.cache_path is not None else None
        self.cache = ResultCache(cache_path)
        # Explicit provider-library construction retains its historical ready bindings.
        # The platform's zero-tool InstanceContext never constructs this facade.
        # Construction must not abort or select another binding when the active one is unavailable.
        if catalog.settings.data_backend=='database':
            try:
                self.database
            except SourceError as error:
                if error.reason!='binding_unavailable':
                    raise

    @property
    def database(self):
        from data_gateway.instance_data_sources import pinned_backend
        pinned,active=pinned_backend(self,'database')
        if active:return pinned
        if getattr(self.data_sources,'binding_store',None) is not None:
            backend=self.data_sources.open_primary()
        else:
            backend=self.data_sources.primary()
        if backend is not None:
            with self._source_lock:
                if not self._database_provider_initialized:
                    from .registration import register_database_provider
                    provider_id=('database.primary' if self.providers.has_operation('database.primary','records.query')
                        else register_database_provider(self.providers,backend,self.catalog.settings.database,self))
                    if self.record_provider_id is None:self.record_provider_id=provider_id
                    if self.series_provider_id is None:self.series_provider_id=provider_id
                    self._database_provider_initialized=True
        return backend

    @property
    def metadata_database(self):
        from data_gateway.instance_data_sources import pinned_backend
        pinned,active=pinned_backend(self,'metadata')
        if active:return pinned
        # No separate metadata database: table search and business objects use this primary binding.
        if self.catalog.settings.metadata_database is None:return self.database
        return self.data_sources.metadata()

    @property
    def source_access(self):
        return self.data_sources.source_access() if self.metadata_database is not None else None

    @property
    def network_models(self):
        model_config=self.catalog.settings.network_models
        if model_config is None:return None
        retired=None
        with self._source_lock:
            # A returned holder keeps its backend and cache directory. close() waits, so it runs after this lock.
            backend=self.database
            if backend is None:return None
            key=(getattr(self.data_sources,'_binding_generation',None),id(backend))
            if self._network_models is not None and self._network_model_key==key:
                return self._network_models
            from data_gateway.network_models import NetworkModels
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
        from data_gateway.instance_data_sources import call_binding_failure, captured_backends
        from grid_database.domain.observations import Observations
        from grid_database.domain.transfer_plans import TransferPlans
        from grid_database.domain.weather_services import WeatherServices
        from grid_database.domain.outage_summary import OutageSummary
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
        from grid_database.domain.resource_services import ResourceServices
        from .database.source_access import DatabaseSourceAccess
        try:
            backend=self.metadata_database
        except SourceError as error:
            if error.reason!='binding_unavailable':raise
            return result('unavailable', gaps=[gap(error.reason, str(error))])
        if backend is None:
            return result('unavailable', gaps=[gap('metadata_not_connected', 'Business metadata is not configured')])
        service = ResourceServices(backend)
        response = DatabaseSourceAccess(backend).response(operation, getattr(service, operation), **arguments)
        if response['status'] == 'ok' and response['data'].get('gaps'):
            response['status'] = 'partial'
            response['gaps'] = [gap(g['reason'], g['message']) for g in response['data']['gaps']]
        return response

    @classmethod
    def from_host(cls, host):
        from data_gateway.contracts import MeasurementConfig
        settings=host.catalog.settings.model_copy(deep=True,update={
            'measurement':MeasurementConfig(), 'source_metadata':None,
            'datasets':[d.model_copy(deep=True) for d in host.catalog.settings.datasets if d.backend=='database']})
        return cls(Catalog(settings,host.catalog.root),data_sources=host.data_sources)

    def _failure(self, error, data_ref=None):
        reason=error.reason if isinstance(error,SourceError) else 'source_read_error'
        unavailable=reason in {'source_not_connected','method_not_supported','statistic_not_supported','binding_unavailable'}
        message=str(error) if isinstance(error,SourceError) else 'Configured source data could not be read or validated'
        return result('unavailable' if unavailable else 'error',gaps=[gap(reason,message,data_ref)])
