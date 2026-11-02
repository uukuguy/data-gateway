"""Instance-owned source configuration; adapters are created only when requested."""
from threading import RLock

class InstanceDataSources:
    def __init__(self,settings,root):
        self.settings,self.root=settings,root
        self._primary=None;self._metadata=None;self._source_access=None
        self._lock=RLock()

    def primary(self):
        if self.settings.data_backend!='database':return None
        with self._lock:
            if self._primary is None:
                from .database.factory import create_backend
                self._primary=create_backend(self.settings.database,self.root)
            return self._primary

    def metadata(self):
        if self.settings.metadata_database is None:return self.primary()
        with self._lock:
            if self._metadata is None:
                from .database.factory import create_backend
                self._metadata=create_backend(self.settings.metadata_database,self.root)
            return self._metadata

    def source_access(self):
        with self._lock:
            if self._source_access is None:
                backend=self.metadata()
                if backend is not None:
                    from .database.source_access import DatabaseSourceAccess
                    self._source_access=DatabaseSourceAccess(backend)
                else:
                    from .source_access import SourceAccess
                    self._source_access=SourceAccess(self.settings.source_metadata,self.root)
            return self._source_access

    def describe(self):
        result=[]
        for role,config in [('primary',self.settings.database if self.settings.data_backend=='database' else None),('metadata',self.settings.metadata_database)]:
            if config is not None:
                result.append({'id':'instance.'+role,'label':('合成数据源' if config.origin=='synthetic' else '达梦数据源' if config.driver=='dameng' else '历史数据源'),'role':role,'source_id':config.source_id,'origin':config.origin,
                    'driver':config.driver,'data_environment':self.settings.data_environment,
                    'connection_verified':False,'coverage_verified':False})
        return result
