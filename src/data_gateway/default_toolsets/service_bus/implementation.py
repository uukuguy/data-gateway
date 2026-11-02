"""电科院服务总线工具入口。只绑定本提供方的工具。"""
from ..shared import (ANNOTATIONS, CacheMode, Literal, MeasurementRequest, Result, StatisticName, StatisticsQuery, StatisticsResolution, bind_implementations, current_context, tool_definition)


@tool_definition(annotations=ANNOTATIONS)
async def discover_measurement_services() -> Result:
    """发现扫描已登记的完整量测历史/源预计算特征服务与方法、参数schema及逐方法constraints；配置扫描目录时，首次扫描前0服务，扫描发布后本进程自动读取；未配置扫描目录时直接读取提供者。先调用本工具，再发现源表、指标与准确编码。callable不代表业务有数；CSV目录不完整不阻断已知准确编码查询。process_request不开放，未部署服务不声称可用。"""
    context = current_context()
    return await context.execute('discover_measurement_services')


@tool_definition(annotations=ANNOTATIONS)
async def get_network_snapshot(object_name: str, at_time: str) -> Result:
    """获取指定对象、时点有效的网络快照，包含对象关系、通道和运行约束。时间带时区；多版本重叠明确报歧义；未接入返回unavailable。"""
    context = current_context()
    return await context.execute('get_network_snapshot', object_name=object_name, at_time=at_time)


@tool_definition(annotations=ANNOTATIONS)
async def get_operation_series(data_ref: str, start_time: str, end_time: str) -> Result:
    """查询运行指标的源采样序列，保留有效性和质量。时间带时区且[start,end)。取数步长由已登记数据定义确定；日/月聚合与极值应调用统计工具。超大序列明确提示缩短范围，不静默截断。"""
    context = current_context()
    return await context.execute('get_operation_series', data_ref=data_ref, start_time=start_time, end_time=end_time)


@tool_definition(annotations=ANNOTATIONS)
async def get_operation_statistics(queries: list[StatisticsQuery], cache_mode: CacheMode='use') -> Result:
    """按queries执行通用运行统计，单项也使用列表。每项指定data_ref、时段、period/hour/day/month及多个统计量；分组返回points和期间summary。支持极值及最早发生时间、样本均值、有效点数、已确认可加电量sum、严格超阈值点数/日期数。逐项保留状态，不跨对象相加。cache_mode默认use复用按月持久化的源采样（默认1年），仅补取缺少时段，变更统计量/阈值/分组也可复用；refresh清除涉及月份后重新取数计算，bypass不读写；响应说明全部/部分命中、月份覆盖、年龄及来源获取时间。partial仅描述取得的数据。"""
    context = current_context()
    return await context.execute('get_operation_statistics', queries=[query.model_dump() for query in queries], cache_mode=cache_mode)


@tool_definition(annotations=ANNOTATIONS)
async def list_source_tables(refresh: bool=False, schema: str | None=None, query: str='', limit: int=50, offset: int=0) -> Result:
    """列出 CSV 元数据快照中的源表、原字段、主键、行数和快照版本。目录存在不证明有量测。"""
    context = current_context()
    return await context.execute('list_source_tables', refresh=refresh, schema=schema, query=query, limit=limit, offset=offset)


@tool_definition(annotations=ANNOTATIONS)
async def query_measurement_history(service: str, method: str, request: MeasurementRequest) -> Result:
    """按discover_measurement_services实际发现的service/method及constraints调用源量测或源预计算特征。request保留源参数名；ids为准确编码列表，可附厂站，线路不传厂站。无需预绑定data_ref或CSV登记；编码由源目录或数据侧提供，不猜含义。时间带时区且[startTime,endTime)，最长31天/50对象，输出受网关限额。原生查询不缓存、不按分钟重采样；返回objects/records源字段、质量与source_access。特征值不等于网关重新统计；单位未知不作电量/地域替换。"""
    context = current_context()
    return await context.execute('query_measurement_history', service=service, method=method, request=request.model_dump(exclude_none=True))


@tool_definition(annotations=ANNOTATIONS)
async def query_source_metadata(table: str, query: str='', filters: dict[str, str | None] | None=None, limit: int=20, offset: int=0) -> Result:
    """检索 CSV 元数据快照中的源表。filters按原字段精确匹配，编码传字符串保留前导零；query按原字段文本匹配。支持分页并返回total/next_offset。"""
    context = current_context()
    return await context.execute('query_source_metadata', table=table, query=query, filters=filters, limit=limit, offset=offset)


@tool_definition(annotations=ANNOTATIONS)
async def query_source_series(table: str, object_id: str, measurement_obj_id: str, measurement_id: str, start_time: str, end_time: str, source_id: str | None=None, interval_minutes: Literal[1, 5, 15, 60]=1, step_minutes: int=15, data_type: Literal[0, 1, 2, 9, 10, 11]=0, source_method: str | None=None) -> Result:
    """按 CSV 元数据中的源对象表/ID与指标字典访问量测服务。不读取达梦数据库映射。"""
    context = current_context()
    return await context.execute('query_source_series', table=table, object_id=object_id, measurement_obj_id=measurement_obj_id, measurement_id=measurement_id, start_time=start_time, end_time=end_time, source_id=source_id, interval_minutes=interval_minutes, step_minutes=step_minutes, data_type=data_type, source_method=source_method)


@tool_definition(annotations=ANNOTATIONS)
async def query_source_statistics(table: str, object_id: str, measurement_obj_id: str, measurement_id: str, start_time: str, end_time: str, source_id: str | None=None, interval_minutes: Literal[1, 5, 15, 60]=1, data_type: Literal[0, 1, 2, 9, 10, 11]=0, statistics: list[StatisticName] | None=None, resolution: StatisticsResolution='period', threshold: float | None=None, cache_mode: CacheMode='use', step_minutes: int | None=None, source_method: str | None=None) -> Result:
    """按 CSV 元数据中的源记录标识计算统计。不读取达梦数据库映射。"""
    context = current_context()
    return await context.execute('query_source_statistics', table=table, object_id=object_id, measurement_obj_id=measurement_obj_id, measurement_id=measurement_id, start_time=start_time, end_time=end_time, source_id=source_id, interval_minutes=interval_minutes, data_type=data_type, statistics=statistics, resolution=resolution, threshold=threshold, cache_mode=cache_mode, step_minutes=step_minutes, source_method=source_method)


def load(gateway, contract):
    return bind_implementations(gateway, [discover_measurement_services, get_network_snapshot, get_operation_series, get_operation_statistics, list_source_tables, query_measurement_history, query_source_metadata, query_source_series, query_source_statistics], contract)
