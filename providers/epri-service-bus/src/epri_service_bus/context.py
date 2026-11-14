"""Host-managed context for native bus tools, without database resources."""
from data_gateway.catalog import Catalog
from data_gateway.contracts import Settings
from .measurement import MeasurementHistoryService
from . import measurement_api


class NativeBusContext:
    database = None
    metadata_database = None

    def __init__(self, host):
        settings=host.catalog.settings
        # Only these settings belong to this native provider; never carry DB credentials.
        own=Settings(measurement=settings.measurement.model_copy(deep=True),
                     limits=settings.limits.model_copy(deep=True),
                     tool_selection=settings.tool_selection.model_copy(deep=True),
                     data_environment=settings.data_environment,
                     service_bus_models=settings.service_bus_models,service_bus_measurements=settings.service_bus_measurements,service_bus_queries=settings.service_bus_queries)
        self.catalog=Catalog(own,host.catalog.root)
        self.limits=own.limits
        self.measurement=getattr(host,'_measurement',None) or MeasurementHistoryService(own.measurement)

    def discover_measurement_services(self):
        response=measurement_api.discover(self)
        if response.get('data') and 'metadata_discovery' in response['data']:
            response['data']['metadata_discovery'].update(
                tools=[], source_id_catalog_available=False,
                scope='原生总线工具不提供对象/指标目录；准确编码来自另行授权的目录服务或数据提供方。')
            response['data']['workflow']=[
                '发现服务、方法及其constraints',
                '从另行授权的目录服务或数据提供方取得准确对象和指标编码',
                '单次调用query_measurement_history；多对象或长窗口如已发布query_measurement_batch，可使用它并按next_offset续取',
                '逐片核对记录与缺口，失败片不自动重试']
            response['data']['cache']='原生查询不缓存；本工具集不提供统计计算或目录查询'
        return response

    def query_measurement_batch(self, service, method, request, max_chunks=4, offset=0, plan_id=None):
        from .measurement_batch import query_batch
        return query_batch(self, service, method, request, max_chunks, offset, plan_id)

    def query_measurement_history(self,service,method,request):
        return measurement_api.query(self,service,method,request)


def native_context(host):
    if hasattr(host,'resource'):
        return host.resource('epri-service-bus.native',lambda:NativeBusContext(host))
    context=getattr(host,'_native_bus_provider',None)
    if context is None:
        context=NativeBusContext(host)
        host._native_bus_provider=context
    return context
