"""Instance-owned source configuration; adapters are created only when requested."""
from contextlib import contextmanager
from contextvars import ContextVar
from threading import RLock

# One in-flight call keeps the backends it opened. A later call opens the active generation.
_call_backends=ContextVar('grid_call_backends',default=None)
_NO_CAPTURE=object()


class CapturedBackends:
    def __init__(self,database,metadata):
        self.database=database
        self.metadata=metadata


def _read_backend(gateway,name):
    from .source_errors import SourceError
    try:
        return getattr(gateway,name)
    except SourceError as error:
        if error.reason!='binding_unavailable':
            raise
        return error


def capture_call_backends(gateway):
    """Open database and metadata once. Nested calls on this gateway reuse that pair."""
    current=_call_backends.get()
    if current is not None and current[0] is gateway and current[1]>0:
        _call_backends.set((gateway,current[1]+1,current[2]))
        return current[2]
    database=_read_backend(gateway,'database')
    if isinstance(database,BaseException):
        return database
    if gateway.catalog.settings.metadata_database is None:
        metadata=database
    else:
        metadata=_read_backend(gateway,'metadata_database')
        if isinstance(metadata,BaseException):
            return metadata
    binding=CapturedBackends(database,metadata)
    _call_backends.set((gateway,1,binding))
    return binding


def release_call_backends(gateway):
    current=_call_backends.get()
    if current is None or current[0] is not gateway:
        return
    if current[1]<=1:
        _call_backends.set(None)
        return
    _call_backends.set((gateway,current[1]-1,current[2]))


def pinned_backend(gateway,role):
    current=_call_backends.get()
    if current is None or current[0] is not gateway or current[1]<=0:
        return None,False
    binding=current[2]
    return (binding.database if role=='database' else binding.metadata),True


def _captured_database(sources):
    """Database opened for the in-flight call on this source owner. Not a new generation."""
    current=_call_backends.get()
    if current is None or current[1]<=0:
        return _NO_CAPTURE
    gateway=current[0]
    if getattr(gateway,'data_sources',None) is not sources:
        return _NO_CAPTURE
    return current[2].database


def call_binding_failure(held):
    from .contracts import gap, result
    from .source_errors import SourceError
    if isinstance(held,SourceError):
        return result('unavailable',gaps=[gap(held.reason,str(held))])
    return None


@contextmanager
def captured_backends(gateway):
    held=capture_call_backends(gateway)
    try:
        yield held
    finally:
        release_call_backends(gateway)

class InstanceDataSources:
    def __init__(self,settings,root):
        self.settings,self.root=settings,root
        self._primary=None;self._metadata=None;self._source_access=None
        self._lock=RLock()
        self.binding_store=None
        self._binding_generation=None
        self._source_access_generation=None

    def attach_binding_store(self,state_dir,repo_root,*,dameng_config_path=None):
        from grid_database.binding import BindingStore
        self.binding_store=BindingStore(state_dir,repo_root,dameng_config_path=dameng_config_path)
        return self.binding_store

    def primary(self):
        if self.settings.data_backend!='database':return None
        return self.open_primary()

    def open_primary(self):
        """Return the backend for the active generation. A returned object is not retargeted."""
        if self.settings.data_backend!='database':return None
        # A capture already opened this object. Do not build or cache the next generation.
        captured=_captured_database(self)
        if captured is not _NO_CAPTURE:
            return captured
        if self.binding_store is None:
            with self._lock:
                if self._primary is None:
                    from .database.factory import create_backend
                    self._primary=create_backend(self.settings.database,self.root)
                return self._primary
        with self._lock:
            from grid_database.binding import BindingError
            from .source_errors import SourceError
            try:
                captured=self.binding_store.capture()
            except BindingError as error:
                # Missing or malformed active file. Do not open settings.database or another binding.
                raise SourceError('binding_unavailable',error.message) from error
            if not captured.get('available'):
                raise SourceError('binding_unavailable',f"{captured.get('name')} 绑定不可用")
            from .platform_execution import bind_source
            bind_source("database", captured["generation"])
            if self._primary is None or self._binding_generation!=captured['generation']:
                self._primary=self._backend_from_capture(captured)
                self._binding_generation=captured['generation']
            return self._primary

    def _backend_from_capture(self,captured):
        from types import SimpleNamespace
        from .database.factory import create_backend
        # production and snapshot stay result markers. They are not DatabaseConfig.origin values.
        config=SimpleNamespace(
            driver=captured.get('driver'),origin=captured.get('origin') or 'source',
            source_id=captured.get('source_id') or 'database',schemas=list(captured.get('schemas') or []),
            snapshot_id=captured.get('snapshot_id'),data_path=captured.get('data_path'),
            metadata_path=captured.get('metadata_path'),credentials_file=captured.get('credentials_file'),
            jdbc_jar=captured.get('jdbc_jar'),timeout_seconds=captured.get('timeout_seconds') or 20,
            max_rows=captured.get('max_rows') or 1000)
        backend=create_backend(config,self.root)
        backend.binding=captured.get('name')
        backend.source_nature=captured.get('source_nature')
        backend.source_notes=list(captured.get('source_notes') or [])
        return backend

    def metadata(self):
        if self.settings.metadata_database is None:return self.primary()
        with self._lock:
            if self._metadata is None:
                from .database.factory import create_backend
                self._metadata=create_backend(self.settings.metadata_database,self.root)
            return self._metadata

    def source_access(self):
        with self._lock:
            separate=self.settings.metadata_database is not None
            backend=self.metadata()
            generation=None if separate else self._binding_generation
            # A new generation gets a new access. An access already handed out keeps its backend.
            if self._source_access is None or self._source_access_generation!=generation:
                if backend is not None:
                    from .database.source_access import DatabaseSourceAccess
                    self._source_access=DatabaseSourceAccess(backend)
                else:
                    from .source_access import SourceAccess
                    self._source_access=SourceAccess(self.settings.source_metadata,self.root)
                self._source_access_generation=generation
            return self._source_access

    def describe(self):
        result=[]
        for role,config in [('primary',self.settings.database if self.settings.data_backend=='database' else None),('metadata',self.settings.metadata_database)]:
            if config is not None:
                result.append({'id':'instance.'+role,'label':('合成数据源' if config.origin=='synthetic' else '达梦数据源' if config.driver=='dameng' else '历史数据源'),'role':role,'source_id':config.source_id,'origin':config.origin,
                    'driver':config.driver,'data_environment':self.settings.data_environment,
                    'connection_verified':False,'coverage_verified':False})
        return result
