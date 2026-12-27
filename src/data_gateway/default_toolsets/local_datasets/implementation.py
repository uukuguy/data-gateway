"""本地数据集和 CSV 示例的通用绑定。"""
from ..shared import (ANNOTATIONS, CacheMode, Literal, MeasurementRequest, Result, StatisticName, StatisticsQuery, StatisticsResolution, bind_implementations, current_context, tool_definition)




@tool_definition(annotations=ANNOTATIONS)
async def get_network_snapshot(object_name: str, at_time: str) -> Result:
    """获取指定对象、时点有效的网络快照，包含对象关系、通道和运行约束。时间带时区；多版本重叠明确报歧义；未接入返回unavailable。"""
    context = current_context()
    return await context.execute('get_network_snapshot', object_name=object_name, at_time=at_time)


@tool_definition(annotations=ANNOTATIONS)
async def get_operation_series(data_ref: str, start_time: str, end_time: str) -> Result:
    """查询运行指标的源采样序列，保留有效性和质量。时间带时区且[start,end)。优先读 calculation.sample_summary（仅完整对齐且语义已确认的窗口可能提供），含采样数、峰值和并列时刻。maximum_times_complete=false 时须核对 points。interval_sum 是分时电量求和，rectangular_estimate 是按步长的功率矩形积分估算，不能当作计量值。分组聚合用统计工具。超大序列明确提示缩短范围，不静默截断。"""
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
async def query_source_metadata(table: str, query: str='', filters: dict[str, str | None] | None=None, limit: int=20, offset: int=0) -> Result:
    """检索 CSV 元数据快照中的源表。filters按原字段精确匹配，编码传字符串保留前导零；query按原字段文本匹配。支持分页并返回total/next_offset。"""
    context = current_context()
    return await context.execute('query_source_metadata', table=table, query=query, filters=filters, limit=limit, offset=offset)








def load(gateway, contract):
    from ..shared import bound_dataset_tool_context
    return bind_implementations(gateway, [get_network_snapshot, get_operation_series, get_operation_statistics, list_source_tables, query_source_metadata], contract, context=bound_dataset_tool_context(gateway))
