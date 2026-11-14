"""Legacy in-process API; published providers use their own host-managed contexts."""
from grid_database.context import DatabaseContext
from data_gateway.dataset_search import Operations as DatasetSearchOperations
from data_gateway.service_bus import Operations as ServiceBusOperations
from .measurement import MeasurementHistoryService


class Gateway(DatabaseContext,DatasetSearchOperations,ServiceBusOperations):
    def __init__(self,catalog,measurement=None,data_sources=None):
        self._measurement=measurement
        super().__init__(catalog,data_sources=data_sources)

    @property
    def measurement(self):
        with self._source_lock:
            if self._measurement is None:
                self._measurement=MeasurementHistoryService(self.catalog.settings.measurement)
            return self._measurement

    @measurement.setter
    def measurement(self,value):
        self._measurement=value

    @property
    def source_access(self):
        return self.data_sources.source_access()
