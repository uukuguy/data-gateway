"""Minimal gateway instance context; no data tool implementation is imported."""
from threading import RLock
from .catalog import Catalog
from .instance_data_sources import InstanceDataSources

class InstanceContext:
    def __init__(self,catalog):
        self.catalog=catalog
        self._resources={}
        self._resource_lock=RLock()
        self.data_sources=InstanceDataSources(catalog.settings,catalog.root)

    def resource(self,key,factory):
        with self._resource_lock:
            if key not in self._resources:self._resources[key]=factory()
            return self._resources[key]

    @classmethod
    def from_file(cls,path):return cls(Catalog.from_file(path))
