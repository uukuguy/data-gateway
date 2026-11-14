from data_gateway.catalog import Catalog
from data_gateway.contracts import Settings
from data_gateway.measurement import MeasurementHistoryService
from .service_bus import Operations as BoundOperations
from .dataset_search import Operations as CatalogOperations

class BoundDatasetContext(BoundOperations, CatalogOperations):
    database = None
    metadata_database = None
    """CSV and local/measurement bindings, with no database fallback."""
    def __init__(self, host):
        settings=host.catalog.settings
        own=Settings(measurement=settings.measurement.model_copy(deep=True),
                     limits=settings.limits.model_copy(deep=True),
                     tool_selection=settings.tool_selection.model_copy(deep=True),
                     data_environment=settings.data_environment)
        self.catalog=Catalog(own,host.catalog.root)
        self.limits=own.limits
        self.measurement=getattr(host,'_measurement',None) or MeasurementHistoryService(own.measurement)
        own=self.catalog.settings.model_copy(update={
            'datasets':[d.model_copy(deep=True) for d in settings.datasets if d.backend != 'database'],
            'source_metadata':settings.source_metadata.model_copy(deep=True) if settings.source_metadata else None})
        self.catalog=Catalog(own,host.catalog.root)
        from data_gateway.cache import ResultCache
        path=(host.catalog.root/self.limits.cache_path).resolve() if self.limits.cache_path is not None else None
        self.cache=getattr(host,'cache',None) or ResultCache(path)
        # Legacy in-process callers and published tools must observe the same refresh.
        metadata=getattr(host,'_service_bus_metadata',None)
        if metadata is None and own.source_metadata is not None:
            from .source_access import SourceAccess
            metadata=SourceAccess(own.source_metadata,host.catalog.root)
            host._service_bus_metadata=metadata
        self._service_bus_metadata=metadata

    def _bound_database(self, data_ref):
        return None


def bound_context(host):
    if hasattr(host,'resource'):
        return host.resource('data-gateway.bound',lambda:BoundDatasetContext(host))
    context=getattr(host,'_bound_dataset_provider',None)
    if context is None:
        context=BoundDatasetContext(host)
        host._bound_dataset_provider=context
    return context
