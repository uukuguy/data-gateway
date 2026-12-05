"""气象与量测关联数据工具实现。"""
from ..shared import (ANNOTATIONS, Result, bind_implementations, current_context, tool_definition)

@tool_definition(annotations=ANNOTATIONS)
async def align_grid_weather_with_metric(metric_ref: dict, measurement_source_id: str, weather_source_id: str, start_time: str | None=None, end_time: str | None=None) -> Result:
    """按电网对象和气象观测时刻精确对齐气象与量测，显式指定两个来源。窗口最多24小时、1000条气象记录。保留缺测、重复和其它量测时刻的计数。 省略时间端点时使用来源最早记录和调用时刻，实际区间见 provenance.effective_time_bounds。"""
    context = current_context()
    return await context.execute('align_grid_weather_with_metric', metric_ref=metric_ref, start_time=start_time, end_time=end_time, measurement_source_id=measurement_source_id, weather_source_id=weather_source_id)

@tool_definition(annotations=ANNOTATIONS)
async def find_weather_stations(scope: str | dict[str, str] | None=None, name: str | None=None, station_ref: dict[str, str] | None=None, limit: int=20, offset: int=0, expected_query_ref: str | None=None) -> Result:
    """按准确站名、电网区域或 common_station 引用分页发现气象站。返回原始坐标、关联缺口和续页 query_ref。区域筛选依据源 NEAR_STATION、统一厂站及电网关系。"""
    context = current_context()
    return await context.execute('find_weather_stations', scope=scope, name=name, station_ref=station_ref, limit=limit, offset=offset, expected_query_ref=expected_query_ref)

@tool_definition(annotations=ANNOTATIONS)
async def query_grid_weather(object_ref: dict[str, str], start_time: str | None=None, end_time: str | None=None, source_id: str | None=None, max_records: int=500) -> Result:
    """读取电网关联的气温、湿度、气压、雨量、风向和风速，分来源返回源单位和空值。时间窗最多31天，max_records 为1至1000。超过预算可提高上限或缩短时间窗。 省略时间端点时使用来源最早记录和调用时刻，实际区间见 provenance.effective_time_bounds。"""
    context = current_context()
    return await context.execute('query_grid_weather', object_ref=object_ref, start_time=start_time, end_time=end_time, source_id=source_id, max_records=max_records)

@tool_definition(annotations=ANNOTATIONS)
async def summarize_grid_weather_days(object_refs: list[dict[str, str]], start_time: str | None=None, end_time: str | None=None, source_id: str | None=None) -> Result:
    """按电网标识和来源汇总气象日值，包括最高温、均温和雨量合计。每次1至40个电网，窗口最多31天。统计使用有效数值。 省略时间端点时使用来源最早记录和调用时刻，实际区间见 provenance.effective_time_bounds。"""
    context = current_context()
    return await context.execute('summarize_grid_weather_days', object_refs=object_refs, start_time=start_time, end_time=end_time, source_id=source_id)

def load(gateway, contract):
    return bind_implementations(gateway, [align_grid_weather_with_metric, find_weather_stations, query_grid_weather, summarize_grid_weather_days], contract)
