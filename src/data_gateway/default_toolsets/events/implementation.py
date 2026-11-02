"""配网事件与停电数据工具实现。"""
from ..shared import (ANNOTATIONS, Literal, Result, bind_implementations, current_context, tool_definition)

@tool_definition(annotations=ANNOTATIONS)
async def query_distribution_events(event_type: Literal['breaker_signal', 'breaker_change', 'transformer_outage'], start_time: str | None=None, end_time: str | None=None, device_id: str | None=None, feeder_id: str | None=None, source_id: str | None=None, max_records: int=500, time_selection: Literal['start', 'overlap']='start') -> Result:
    """查询配网开关信号、状态变位、配变停电记录，按发生/停电开始时间左闭右开筛选。最多31天/1000条；设备/馈线/来源可选。附设备/馈线目录核验及目录RUNNING_STATE字典信息，缺身份明确保留；目录状态不是历史事件状态。事件码不猜含义，不推断当前状态，不声称全量事件覆盖；停电可选time_selection=overlap扫描已有年表筛选重叠，结束时间未知只列候选、不判仍停电。开始和结束时间可省略：开始取当前已登记来源的最早记录，结束取调用时当前时间；不自动缩短为近期窗口，现有扫描、时长和输出预算仍适用。结果provenance.effective_time_bounds返回实际使用范围。"""
    context = current_context()
    return await context.execute('query_distribution_events', event_type=event_type, start_time=start_time, end_time=end_time, device_id=device_id, feeder_id=feeder_id, source_id=source_id, max_records=max_records, time_selection=time_selection)

@tool_definition(annotations=ANNOTATIONS)
async def summarize_distribution_outages(start_time: str | None=None, end_time: str | None=None, device_id: str | None=None, feeder_id: str | None=None, source_id: str | None=None, max_records: int=500) -> Result:
    """按设备和来源合并已有闭合配变停电区间，裁剪到请求窗口，返回观测到的区间并集秒数。最多31天/1000记录；结束未知、坏时间、冲突事件版本不估算、不选最新，不跨来源合并。不表示完整停电总时长、可靠性指标或当前停电状态。开始和结束时间可省略：开始取当前已登记来源的最早记录，结束取调用时当前时间；不自动缩短为近期窗口，现有扫描、时长和输出预算仍适用。结果provenance.effective_time_bounds返回实际使用范围。"""
    context = current_context()
    return await context.execute('summarize_distribution_outages', start_time=start_time, end_time=end_time, device_id=device_id, feeder_id=feeder_id, source_id=source_id, max_records=max_records)

def load(gateway, contract):
    return bind_implementations(gateway, [query_distribution_events, summarize_distribution_outages], contract)
