"""输电通道与断面数据工具实现。"""
from ..shared import (ANNOTATIONS, Literal, Result, bind_implementations, current_context, tool_definition)

@tool_definition(annotations=ANNOTATIONS)
async def find_transfer_routes(route_type: Literal['corridor', 'tie_line'], name: str | None=None, route_id: str | None=None, limit: int=20, offset: int=0) -> Result:
    """按准确名称/编码分页发现输电通道或跨省区联络线，返回route_ref供query_transfer_plans使用。同名保留候选，不自动选择；市场路由不等于已核实的电气路径。"""
    context = current_context()
    return await context.execute('find_transfer_routes', route_type=route_type, name=name, route_id=route_id, limit=limit, offset=offset)

@tool_definition(annotations=ANNOTATIONS)
async def get_section_definition(object_ref: dict[str, str]) -> Result:
    """读取断面业务定义、组成描述、声明成员数、公式原文及有效日期。引用来自find_business_objects(object_type='section')。不把描述当设备清单，不执行未核准公式，不推断断面潮流或输送能力。"""
    context = current_context()
    return await context.execute('get_section_definition', object_ref=object_ref)

@tool_definition(annotations=ANNOTATIONS)
async def get_transfer_route_paths(route_ref: dict[str, str], limit: int=10, offset: int=0, path_id: str | None=None) -> Result:
    """按发现的通道route_ref分页取得交易路径及其联络线成员、原始顺序和已核准方向字典。单次最多20条路径/200个成员，超限收窄。替代路径分别保留；不是断面成员或已验证电气路径。"""
    context = current_context()
    return await context.execute('get_transfer_route_paths', route_ref=route_ref, limit=limit, offset=offset, path_id=path_id)

def load(gateway, contract):
    return bind_implementations(gateway, [find_transfer_routes, get_section_definition, get_transfer_route_paths], contract)
