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

    def reset_tool_contexts(self):
        """Drop cached provider tool contexts so a rebuilt runtime binds fresh ones."""
        for attr in ('_default_tool_context', '_native_bus_tool_context', '_bound_dataset_tool_context', '_grid_facade'):
            self.__dict__.pop(attr, None)

    def set_access_policy(self, *, provider_source_access_allowed, published_tool_names, published_provider_tool_ids=None):
        """Attach runtime access callbacks managed by ToolsetManagement."""
        self._provider_source_access_allowed = provider_source_access_allowed
        self._published_tool_names = published_tool_names
        if published_provider_tool_ids is not None:
            self._published_provider_tool_ids = published_provider_tool_ids

    @classmethod
    def from_file(cls,path):return cls(Catalog.from_file(path))
