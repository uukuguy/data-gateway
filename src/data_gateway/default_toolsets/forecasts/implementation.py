"""输电计划数据工具实现。"""
from ..shared import (ANNOTATIONS, Literal, Result, bind_implementations, current_context, tool_definition)

@tool_definition(annotations=ANNOTATIONS)
async def query_transfer_plans(route_ref: dict[str, str], trading_date: str, plan_type: Literal['day_ahead', 'intraday']='day_ahead', source_id: str | None=None, data_type: str | None=None, case_id: str | None=None, max_records: int=20) -> Result:
    """按route_ref和交易日期YYYY-MM-DD查询日前/日内输电计划，分开返回来源、数据类型、方案和V0015..V2400曲线。指标单位、方向按明确源字典解码；未核准时段边界保留缺口，不擅自选最新；更新时间不当发布时间。非通用负荷预测。"""
    context = current_context()
    return await context.execute('query_transfer_plans', route_ref=route_ref, trading_date=trading_date, plan_type=plan_type, source_id=source_id, data_type=data_type, case_id=case_id, max_records=max_records)

def load(gateway, contract):
    return bind_implementations(gateway, [query_transfer_plans], contract)
