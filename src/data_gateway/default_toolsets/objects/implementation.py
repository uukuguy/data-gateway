"""对象与区域数据工具实现。"""
from typing import Annotated
from pydantic import Field
from ...regions import accepted_scope_values
from ..shared import (ANNOTATIONS, Literal, Result, anyio, bind_implementations, current_context, partial, tool_definition)
RegisteredScope = Literal[*accepted_scope_values()]
SCOPE_ARGUMENT = "本参数是枚举。调用 discover_region_scopes 获得可输入值：data.regions[].scope_id、data.groups[].scope_id，以及 data.aliases 的键。枚举以外的名称，包括省、地市和其它电网对象名，不能填入本参数；调用 find_business_objects 获得 object_ref。"

@tool_definition(annotations=ANNOTATIONS)
async def discover_object_catalog() -> Result:
    """发现数据中的对象类别与已适配的对象关系；没有配置数据源时返回明确缺口。"""
    context = current_context()
    response = await anyio.to_thread.run_sync(partial(context.gateway._business_response, 'discover'), limiter=context.limiter)
    if isinstance(response.get('data'), dict):
        response['data'] = {key: value for key, value in response['data'].items() if key != 'services'}
    return await context.wrap_response('discover_object_catalog', {}, response)

@tool_definition(annotations=ANNOTATIONS)
async def discover_region_scopes() -> Result:
    """发现国调业务已确认的六区域和北三区/南三区/三华/国网组合、准确源编码及定义版本。调用本工具获得 resolve_region_scope 的可输入值：data.regions[].scope_id、data.groups[].scope_id，以及 data.aliases 的键。省、地市名称不是区域别名。无需扫描数据库。只表示业务定义，不证明数据覆盖或模型可计算；统计口径需另行确认。"""
    context = current_context()
    return await context.execute('discover_region_scopes')

@tool_definition(annotations=ANNOTATIONS)
async def find_business_objects(object_type: Literal['grid', 'substation', 'plant', 'line', 'transformer', 'winding', 'busbar', 'generator', 'load', 'section', 'connection', 'storage_unit', 'line_end', 'weather_station', 'common_station', 'feeder', 'distribution_breaker', 'distribution_transformer'], name: str | None=None, object_id: str | None=None, limit: int=20, offset: int=0, query: str='') -> Result:
    """检索变电站、厂站、站点和电网对象（station、substation、province）。按省份或省网名称查候选对象，返回 object_ref。name 精确匹配，query 按源字段子串检索，重复名称返回候选。可分页浏览。"""
    context = current_context()
    return await context.execute('find_business_objects', object_type=object_type, name=name, object_id=object_id, limit=limit, offset=offset, query=query)

@tool_definition(annotations=ANNOTATIONS)
async def find_related_objects(object_ref: dict, source_type: str, relation: str, limit: int=20, offset: int=0) -> Result:
    """反向查询已登记业务关系，例如站→以该站为起点的线路。source_type和relation取自discover_object_catalog对象类别及direct_relation_types。保留厂站多类型ID冲突/缺表，不把候选关系当唯一关系或历史连接。"""
    context = current_context()
    return await context.execute('find_related_objects', object_ref=object_ref, source_type=source_type, relation=relation, limit=limit, offset=offset)

@tool_definition(annotations=ANNOTATIONS)
async def get_business_object(object_ref: dict[str, str]) -> Result:
    """使用发现结果的完整object_ref(source_instance/object_type/object_id)读取对象资料和有源字段证据的直接关系。关系含resolved/ambiguous/unresolved/incomplete；歧义不合并。不是指定时点电气拓扑或完整递归区域范围。绕组详情须核对 data.station_check。consistent 只表示两条厂站引用一致。conflict 和 unverified 均返回 partial，保留直接关系，分级汇总时单列待核项，不自动选边或重复计数。"""
    context = current_context()
    return await context.execute('get_business_object', object_ref=object_ref)

@tool_definition(annotations=ANNOTATIONS)
async def get_region_members(scope: str | dict[str, str], limit: int=50, offset: int=0, expected_scope_ref: str | None=None) -> Result:
    """按已确认区域名称/scope_id或准确grid object_ref展开源电网目录子树，省/地级引用须验证归属国网，组合去重；全网使用国网根，不含南网。返回成员object_ref、总数、scope_ref和next_offset；翻页传expected_scope_ref避免版本混用。只核验源目录关系，保留源停用记录，不证明在运范围、历史统计覆盖或模型完整。缺根/循环/绑定变化明确失败。"""
    context = current_context()
    return await context.execute('get_region_members', scope=scope, limit=limit, offset=offset, expected_scope_ref=expected_scope_ref)

@tool_definition(annotations=ANNOTATIONS)
async def list_region_objects(scope: str | dict[str, str], object_type: Literal['plant', 'substation', 'line', 'generator', 'transformer', 'winding', 'busbar', 'load', 'storage_unit', 'line_end', 'weather_station', 'common_station', 'feeder', 'distribution_breaker', 'distribution_transformer'], limit: int=20, offset: int=0, expected_scope_ref: str | None=None) -> Result:
    """按固化区域或省/地级grid object_ref取得区域设备目录。厂站按电网归属，其它设备按唯一厂站，线路任一端在范围内即入选（包括跨边界线路）。先筛选后分页；最多100条，翻页传scope_ref防混源。厂站身份冲突排除并报告，不表示在运、历史口径或完整电气模型。"""
    context = current_context()
    return await context.execute('list_region_objects', scope=scope, object_type=object_type, limit=limit, offset=offset, expected_scope_ref=expected_scope_ref)

@tool_definition(annotations=ANNOTATIONS)
async def resolve_region_scope(scope: Annotated[RegisteredScope, Field(description=SCOPE_ARGUMENT)]) -> Result:
    """只解析已登记的有限区域字典。scope 是严格枚举。调用 discover_region_scopes 获得可输入的 scope_id 和别名。枚举以外的名称，包括省、地市和其它电网对象名，不属于本工具；调用 find_business_objects 检索这些名称并取得 object_ref。全网/经营区在国调语境指国网范围，南三区=华东华中西南。未知名不猜；保留 DATARANGE 经营区/电网总加/直调区别。解析不查询业务数据，也不验证历史覆盖。"""
    context = current_context()
    return await context.execute('resolve_region_scope', scope=scope)

def load(gateway, contract):
    return bind_implementations(gateway, [discover_object_catalog, discover_region_scopes, find_business_objects, find_related_objects, get_business_object, get_region_members, list_region_objects, resolve_region_scope], contract)
