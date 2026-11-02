"""电源与储能数据工具实现。"""
from ..shared import (ANNOTATIONS, Result, bind_implementations, current_context, tool_definition)

@tool_definition(annotations=ANNOTATIONS)
async def discover_power_resource_types() -> Result:
    """发现已适配电源分类及当前源可用性。覆盖储能、光伏、风电、火电、水电、核电、煤电、燃气、抽蓄、光热、新能源。子类型可重叠，不能直接相加统计装机。"""
    context = current_context()
    return await context.execute('discover_power_resource_types')

@tool_definition(annotations=ANNOTATIONS)
async def get_power_resource(object_ref: dict[str, str]) -> Result:
    """读取电厂已适配的11类电源子类型、额定参数、明确源单位和所属电网关系。保留多个子类型，不加总容量；未知单位或参数明确缺口。额定能量不是SOC，额定功率不是实时出力。"""
    context = current_context()
    return await context.execute('get_power_resource', object_ref=object_ref)

@tool_definition(annotations=ANNOTATIONS)
async def list_power_resources(resource_type: str, limit: int=20, offset: int=0, scope: str | dict[str, str] | None=None, expected_scope_ref: str | None=None) -> Result:
    """按discover_power_resource_types返回的类别分页发现电源。可指定已登记区域scope或省/地级grid object_ref，按电厂电网归属筛选后分页，返回总数和scope_ref；翻页传expected_scope_ref。子类型可重叠，不能跨类型加总；不表示在运或历史成员。随后get_power_resource读取参数，list_object_metrics发现实测指标。"""
    context = current_context()
    return await context.execute('list_power_resources', resource_type=resource_type, limit=limit, offset=offset, scope=scope, expected_scope_ref=expected_scope_ref)

@tool_definition(annotations=ANNOTATIONS)
async def summarize_region_resources(scope: str | dict[str, str], member_group_ref: str | None=None, expected_summary_ref: str | None=None, limit: int=50, offset: int=0) -> Result:
    """按区域或grid对象引用汇总电厂目录主分类PLANT_TYPE，核对源字典；每个电厂只计一次，未知码保留独立组。按返回members_action以group_ref及summary_ref分页读取同口径成员；内容变化拒绝旧版本。不同于可重叠的11种子类型；不推算在运、装机或可用容量。"""
    context = current_context()
    return await context.execute('summarize_region_resources', scope=scope, member_group_ref=member_group_ref, expected_summary_ref=expected_summary_ref, limit=limit, offset=offset)

def load(gateway, contract):
    return bind_implementations(gateway, [discover_power_resource_types, get_power_resource, list_power_resources, summarize_region_resources], contract)
