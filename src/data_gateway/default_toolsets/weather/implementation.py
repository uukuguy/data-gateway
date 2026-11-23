"""气象与量测关联数据工具实现。"""
from typing import Annotated, Literal
from typing_extensions import TypedDict
from pydantic import ConfigDict, StringConstraints
from ..shared import (ANNOTATIONS, Result, bind_implementations, current_context, tool_definition)


class GridWeatherRef(TypedDict):
    __pydantic_config__ = ConfigDict(extra='forbid')
    source_instance: Annotated[str, StringConstraints(min_length=1)]
    object_type: Literal['grid']
    object_id: Annotated[str, StringConstraints(min_length=1, max_length=256)]


@tool_definition(annotations=ANNOTATIONS)
async def align_grid_weather_with_metric(metric_ref: dict, measurement_source_id: str, weather_source_id: str, start_time: str | None=None, end_time: str | None=None) -> Result:
    """同一电网对象的气象与量测精确时间对齐。两个来源必须显式选择；最多24小时/1000气象记录。仅以气象观测时刻为轴，保留缺测和重复，不前向填充或插值；量测其它时刻仅计数。非空间插值、区域聚合或因果分析。开始和结束时间可省略：开始取当前已登记来源的最早记录，结束取调用时当前时间；不自动缩短为近期窗口，现有扫描、时长和输出预算仍适用。结果provenance.effective_time_bounds返回实际使用范围。"""
    context = current_context()
    return await context.execute('align_grid_weather_with_metric', metric_ref=metric_ref, start_time=start_time, end_time=end_time, measurement_source_id=measurement_source_id, weather_source_id=weather_source_id)

@tool_definition(annotations=ANNOTATIONS)
async def find_weather_stations(scope: str | dict[str, str] | None=None, name: str | None=None, station_ref: dict[str, str] | None=None, limit: int=20, offset: int=0, expected_query_ref: str | None=None) -> Result:
    """按准确名称、国网区域/grid引用或common_station引用分页发现气象站。关联依据源NEAR_STATION→统一厂站→电网，未关联站保留缺口；区域筛选只包含有明确关联的站。返回query_ref防混页、原始坐标，不按距离猜关联。站目录存在不表示站级观测已接入。"""
    context = current_context()
    return await context.execute('find_weather_stations', scope=scope, name=name, station_ref=station_ref, limit=limit, offset=offset, expected_query_ref=expected_query_ref)

@tool_definition(annotations=ANNOTATIONS)
async def query_grid_weather(object_ref: GridWeatherRef, start_time: str | None=None, end_time: str | None=None, source_id: str | None=None, max_records: int=500) -> Result:
    """查询电网对象直接关联的气象观测：温度、湿度、气压、雨量、风向、风速，保留源单位及空值。带时区的左闭右开窗口，最多31天。max_records 为 1..1000，默认 500。超过本次 max_records 时，错误会给出本次上限和 1000 的上限：可提高 max_records，或缩短窗口、收紧对象/来源。不要把减小 max_records 当成修正。不同来源分开返回。非气象站空间插值，不保证完整覆盖。开始和结束时间可省略：开始取当前已登记来源的最早记录，结束取调用时当前时间；不自动缩短为近期窗口，现有扫描、时长和输出预算仍适用。结果provenance.effective_time_bounds返回实际使用范围。"""
    context = current_context()
    return await context.execute('query_grid_weather', object_ref=object_ref, start_time=start_time, end_time=end_time, source_id=source_id, max_records=max_records)

@tool_definition(annotations=ANNOTATIONS)
async def summarize_grid_weather_days(object_refs: list[GridWeatherRef], start_time: str | None=None, end_time: str | None=None, source_id: str | None=None) -> Result:
    """按已发现的电网标识汇总气象日值：最高温、均温、雨量合计。一次 1..40 个电网，窗口最多 31 天。先用区域或对象工具取得电网标识，不要用 ID 前缀当省份。来源分开。空值和非数字不进入平均或合计，也不当作 0。不是空间插值或因果分析。开始和结束时间可省略：开始取当前已登记来源的最早记录，结束取调用时当前时间；不自动缩短为近期窗口，现有扫描、时长和输出预算仍适用。结果provenance.effective_time_bounds返回实际使用范围。"""
    context = current_context()
    return await context.execute('summarize_grid_weather_days', object_refs=object_refs, start_time=start_time, end_time=end_time, source_id=source_id)

def load(gateway, contract):
    return bind_implementations(gateway, [align_grid_weather_with_metric, find_weather_stations, query_grid_weather, summarize_grid_weather_days], contract)
