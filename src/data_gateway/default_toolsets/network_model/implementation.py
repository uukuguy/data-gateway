"""电网模型数据工具实现。"""
from typing import Annotated
from pydantic import Field
from ..shared import (ANNOTATIONS, Literal, ModelScenario, Result, ToolAnnotations, bind_implementations, current_context, tool_definition)

@tool_definition(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False))
async def build_network_model(scope_id: str, target_format: Literal['pandapower', 'pypsa']='pandapower', selection_profile: str | None=None, boundary_policy: Literal['retain_external_stub', 'internal_only']='retain_external_stub', model_time: str | None=None, purpose: Literal['topology', 'power_flow', 'demo_power_flow']='topology', scenario: ModelScenario | None=None, refresh_source: bool=False, expected_model_revision: str | None=None) -> Result:
    """异步构建并缓存模型；返回job_ref，用get_network_model_job轮询。默认topology保留未知参数并禁用计算，不是完整电气模型。power_flow要求真实参数和状态完备，否则任务失败。显式purpose=demo_power_flow构建带逐项假设的可执行演示场景；必须保留demo_only/source_gaps，不能用于真实运行结论。scenario可选：按源node_id指定完整负荷/机组场景、开关和设备状态；替换默认注入，纳入缓存指纹；每个带电岛需显式Slack。默认全网500kV、区域330kV工程初值，station配置可选全交流层；删低压不是等值。refresh_source显式刷新来源捕获；expected_model_revision约束共同基线，不匹配则任务失败。跨表事务一致性未验证。"""
    context = current_context()
    return await context.execute('build_network_model', scope_id=scope_id, target_format=target_format, selection_profile=selection_profile, boundary_policy=boundary_policy, model_time=model_time, purpose=purpose, scenario=scenario.model_dump(mode='json') if scenario else None, refresh_source=refresh_source, expected_model_revision=expected_model_revision)

@tool_definition(annotations=ANNOTATIONS)
async def discover_network_models(detail: bool=False) -> Result:
    """列出数据网关有哪些电网模型。默认一次返回六区域、国网和三个组合范围的简洁名称/scope_id和后续操作入口；不扫描源数据、不检查SDK、不构建模型。仅问列表时调用一次即可回答，不需要inspect或build。选择模型后用inspect_network_model按用途检查准备度。detail=true才返回完整场景schema、规则及SDK检查信息。登记不等于计算就绪。"""
    context = current_context()
    return await context.execute('discover_network_models', detail=detail)

@tool_definition(annotations=ANNOTATIONS)
async def get_network_connectivity(station_refs: list[dict[str, str]], at_time: str | None=None, max_lines: int=20) -> Result:
    """按1..10个厂站object_ref获取关联交流线路、端点、源连接节点和外部厂站边界。返回station_line_connections且partial，未包含完整站内设备/开关状态，不是pandapower/PyPSA计算模型。at_time当前不支持历史还原，非空请求明确失败；超限需缩小范围，不静默截断。"""
    context = current_context()
    return await context.execute('get_network_connectivity', station_refs=station_refs, at_time=at_time, max_lines=max_lines)

@tool_definition(annotations=ANNOTATIONS)
async def get_network_model_artifact(artifact_ref: str) -> Result:
    """获取模型包SHA256、字节数、SDK版本、原生文件名及质量。partial表示拓扑未就绪或存在显式演示假设；请查看quality中的用途和readiness。用read_network_model_artifact取回ZIP；解包并按SDK加载，无需共享磁盘。model_artifact_unavailable 表示找不到包，先核对引用；model_artifact_expired（已过期）或 model_artifact_invalid（已损坏）时丢弃残片并重建。续读前核对 artifact_ref、总字节数和 sha256，同一引用重建后摘要可能变化。分块请求可传 expected_sha256，取自 get_network_model_artifact 的 data.sha256。遇到 model_artifact_changed 时丢弃残片，重读清单并从偏移 0 开始。"""
    context = current_context()
    return await context.execute('get_network_model_artifact', artifact_ref=artifact_ref)

@tool_definition(annotations=ANNOTATIONS)
async def get_network_model_job(job_ref: str) -> Result:
    """查询模型检查/视图/构建任务queued/running/succeeded/failed、阶段、源表进度及耗时。进行中按poll_after_seconds继续查询同一job_ref，不重复提交；客户端等待预算用尽可保留job_ref稍后查询。检查成功读inspection及quality，视图成功读view_ref，构建成功读artifact_ref，历史成功不保证包仍可下载，须用 get_network_model_artifact 核实；失败读error/failed_stage和Result.gaps，不代表计算未就绪或数据不存在。执行时间采用协作式预算，不承诺强制取消底层查询。"""
    context = current_context()
    return await context.execute('get_network_model_job', job_ref=job_ref)

@tool_definition(annotations=ANNOTATIONS)
async def get_network_topology_view(scope_id: str, level: Literal['region', 'station', 'equipment'] | None=None, selected_object_id: str | None=None, voltage_min_kv: float | None=None, node_offset: int=0, edge_offset: int=0, limit: int=200, expected_view_ref: str | None=None) -> Result:
    """可选分层拓扑展示：不传level返回未分组设备/源节点；region显示厂站与站间线路/边界，station选择station:<ID>展开电压层/设备，equipment展开源节点/开关/端子。按返回expand获取后续参数。稳定ID跨视图保留，节点/边分别分页，需读完next_*_offset，不能把首屏当完整图。显示分组不是电气等值，不改变原生计算模型。"""
    context = current_context()
    return await context.execute('get_network_topology_view', scope_id=scope_id, level=level, selected_object_id=selected_object_id, voltage_min_kv=voltage_min_kv, node_offset=node_offset, edge_offset=edge_offset, limit=limit, expected_view_ref=expected_view_ref)

@tool_definition(annotations=ANNOTATIONS)
async def inspect_network_model(scope_id: str, selection_profile: str | None=None, boundary_policy: Literal['retain_external_stub', 'internal_only']='retain_external_stub', model_time: str | None=None, purpose: Literal['topology', 'power_flow', 'demo_power_flow']='topology', scenario: ModelScenario | None=None, target_format: Literal['pandapower', 'pypsa']='pandapower', refresh_source: bool=False) -> Result:
    """有界提交模型准备度检查，返回job_ref及queued/running/succeeded/failed。按poll_after_seconds调用get_network_model_job；succeeded的inspection包含quality、固定model_revision/source_snapshot_ref/selection_ref、源捕获时间和source_cache。检查完成不等于计算就绪。相同请求复用任务/结果，不重复扫描；失败后先读error和诊断。预构建源捕获由检查/视图/构建共用，配置相同cache_dataset_id的SQLite/达梦切换保留原捕获身份，不代表实时源已核验；显式refresh_source才重新采集。可带与build相同scenario，通过输入检查不保证求解收敛。"""
    context = current_context()
    return await context.execute('inspect_network_model', scope_id=scope_id, selection_profile=selection_profile, boundary_policy=boundary_policy, model_time=model_time, purpose=purpose, scenario=scenario.model_dump(mode='json') if scenario else None, target_format=target_format, refresh_source=refresh_source)

@tool_definition(annotations=ANNOTATIONS)
async def locate_network_model_objects(view_ref: str, objects: list[dict[str, str]], expected_model_revision: str) -> Result:
    """将1至100个精确业务object_ref或源source_ref定位到冻结模型，必须传当前model_revision。保留来源身份，不按名称猜测；每项返回状态、实际元素ID和局部读取入口。not_in_frozen_model仅代表不在当前冻结选择中，不能据此断言数据库不存在。"""
    context = current_context()
    return await context.execute('locate_network_model_objects', view_ref=view_ref, objects=objects, expected_model_revision=expected_model_revision)

@tool_definition(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False))
async def open_network_model_view(model_ref: str | None=None, representation: str='source_node_breaker', expected_model_revision: str | None=None, selection_ref: str | None=None, parent_view_ref: str | None=None, target: str | None=None, boundary_policy: str | None=None, selection_profile: str | None=None, artifact_ref: str | None=None, refresh_source: bool=False, view_schema: Literal['gateway-electrical-view/1', 'gateway-electrical-view/2'] | None=None, scope: dict[str, str] | None=None) -> Result:
    """打开版本化电气结构数据。model_ref取自模型发现；省级根视图可改传scope=查询所得电网object_ref并省略model_ref。省级默认provincial电压筛选，selection_profile=station选择所有已映射交流电压（仍须检查源缺口），默认v2。三华/国网也默认v2区域摘要，逐层下钻。初次返回preparing则按preparation_ref查询get_network_model_job，成功后再次open。默认v1先读groups；显式view_schema=gateway-electrical-view/2获取区域概览，先读summary_nodes/summary_edges并使用expand_target，再以parent_view_ref、expected_model_revision和返回对象id下钻。源接线保留母线条/绕组/端口和未知状态，不证明潮流可算；绘图归应用。默认复用冻结读取结果；refresh_source=true重新取源。源数据库跨表一致性未验证，读取时间见capture。v2仅支持source_node_breaker，子视图省略view_schema以继承。摘要边是源线路端点声明，不是已验证连通或电气等值。"""
    context = current_context()
    return await context.execute('open_network_model_view', model_ref=model_ref, representation=representation, expected_model_revision=expected_model_revision, selection_ref=selection_ref, parent_view_ref=parent_view_ref, target=target, boundary_policy=boundary_policy, selection_profile=selection_profile, artifact_ref=artifact_ref, refresh_source=refresh_source, view_schema=view_schema, scope=scope)

@tool_definition(annotations=ANNOTATIONS)
async def read_network_model_artifact(artifact_ref: str, offset: int=0, length: int=196608,
                                      expected_sha256: Annotated[str, Field(pattern='^[0-9a-f]{64}$')] | None=None) -> Result:
    """按字节偏移取回base64模型ZIP片段，最多196608字节；依next_offset续读至null，拼接后校验完整SHA256。不接受文件路径。model_artifact_unavailable 表示找不到包，先核对引用；model_artifact_expired（已过期）或 model_artifact_invalid（已损坏）时丢弃残片并重建。续读前核对 artifact_ref、总字节数和 sha256，同一引用重建后摘要可能变化。分块请求可传 expected_sha256，取自 get_network_model_artifact 的 data.sha256。遇到 model_artifact_changed 时丢弃残片，重读清单并从偏移 0 开始。"""
    context = current_context()
    return await context.execute('read_network_model_artifact', artifact_ref=artifact_ref, offset=offset, length=length,
                                 expected_sha256=expected_sha256)

@tool_definition(annotations=ANNOTATIONS)
async def read_network_model_view(view_ref: str, stream: Literal['devices', 'ports', 'connectivity_nodes', 'connections', 'device_relations', 'groups', 'boundaries', 'issues', 'summary_nodes', 'summary_edges'], cursor: str | None=None, limit: int=200) -> Result:
    """按独立记录流读取冻结接线数据，每页最多1000项。沿next_cursor读取；跨流未加载引用不是源缺失。源连接connections与构成关系device_relations分开，问题在issues分页。游标绑定视图/流；过期须重新open，禁止混接不同model_revision。"""
    context = current_context()
    return await context.execute('read_network_model_view', view_ref=view_ref, stream=stream, cursor=cursor, limit=limit)

def load(gateway, contract):
    return bind_implementations(gateway, [build_network_model, discover_network_models, get_network_connectivity, get_network_model_artifact, get_network_model_job, get_network_topology_view, inspect_network_model, locate_network_model_objects, open_network_model_view, read_network_model_artifact, read_network_model_view], contract)
