"""Native gateway tool bindings for the national-dispatch provider."""
from functools import wraps
from time import monotonic, sleep
from typing import Annotated, Literal, Any
import anyio
from pydantic import Field
from mcp.server.fastmcp.tools import Tool
from mcp.types import ToolAnnotations
from data_gateway.contracts import Result, result, gap
from . import PROVIDER_ID
from .operations import NationalBus, SOURCE_CALLS
from .source import BridgeError
from .access_guard import projection
from .bus_observation import current_call as current_bus_calls

def _query_step(service, method, arguments, *, measurement=False):
    options = dict(arguments)
    wait = options.pop('wait_seconds', 0)
    inline = options.pop('inline_limit', 0)
    include_hourly = bool(options.pop('include_hourly_summary', False)) if measurement else False
    if method in {'prepare', 'prepare_records'}:
        budget = options.pop('max_initial_calls' if measurement else 'sync_max_pages', 10 if measurement else 8)
        background = options.pop('background_if_incomplete', False)
        data = getattr(service, method)(**options)
        if wait and data['state'] == 'queued':
            job = data['job_id']
            if measurement:
                data = service.fetch(job, max_calls=budget, slot_seconds=wait, include_hourly_summary=include_hourly)
            else:
                data = service._advance_records(job, max_pages=budget, slot_seconds=wait)
            if background and data['state'] == 'paused' and not data.get('replan_required'):
                data = (service.fetch if measurement else service.advance)(job, background=True)
    else:
        if measurement and method == 'status':
            data = service.status(options['job_id'], include_hourly_summary=include_hourly)
        else:
            data = getattr(service, method)(**options)
        deadline = monotonic() + wait
        while method == 'status' and data.get('background_running') and data['state'] in {'queued', 'running'}:
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            sleep(min(0.5, remaining))
            data = (service.status(options['job_id'], include_hourly_summary=include_hourly)
                    if measurement else service.status(options['job_id']))
    count = 'point_count' if measurement else 'stored_rows'
    empty_daily = not measurement and data.get('state')=='succeeded' and data.get('plan',{}).get('daily_features')
    if inline and (data.get(count) or empty_daily):
        page = service.read(data['job_id'], limit=inline)
        keys = ('points', 'next_cursor') if measurement else ('rows', 'source_codes', 'next_cursor')
        data.update({key: page[key] for key in keys})
        if 'daily_features' in page:
            data['daily_features']=page['daily_features']
        data['inline_page_scope'] = 'first_page_of_committed_results'
        data['inline_page_count'] = len(page['points' if measurement else 'rows'])
        data['inline_page_has_more'] = page['next_cursor'] is not None
        if measurement:
            data['aggregate_result_scope'] = 'all_committed_points_not_only_inline_page'
    return data


async def discover_national_bus(business_goal: str|None=None, object_type: Literal['电网','电厂','变电站','断面','直流系统','换流器','发电机','交流线路','母线','变压器绕组']='电网', object_name: str|None=None, start_time: str|None=None, end_time: str|None=None, business_scope: Literal['调度口径','全社会口径','含低压分布式口径','全口径优先','直调口径','并网口径']|None=None, sample_minutes: Annotated[int,Field(ge=1,le=60)]=1, business_goals: Annotated[list[str],Field(min_length=1,max_length=6)]|None=None, preferred_data_source_id: Annotated[str,Field(min_length=1,max_length=128)]|None=None, choice_page: Annotated[int,Field(ge=1,le=1000000)]=1, choice_page_size: Annotated[int,Field(ge=1,le=50)]=8, business_scopes: Annotated[list[Literal['调度口径','全社会口径','含低压分布式口径','全口径优先','直调口径','并网口径']|None],Field(min_length=1,max_length=6)]|None=None, object_names: Annotated[list[str],Field(min_length=1,max_length=10)]|None=None, plant_name: Annotated[str,Field(min_length=1,max_length=128)]|None=None, relative_window: Literal['近一周']|None=None) -> Result:
    """国调电网运行业务地图入口。用户说近一周时直接传relative_window=近一周，省略start_time和end_time，禁止猜日期。省间断面清单传business_goal=省间断面、choice_page_size=50，读取batch_summary.root_groups，section_root已含下级电网。清单只取section_summary.candidates，禁止按GRID_ID直接筛选或另扫模型。按total_pages到末页停止，经营区未核实。省间线路分组传business_goal=省间通道，读topology.province_summary，按choice_page分页，禁止逐页扫模型明细。保留原指令左右岸限定。查某电厂全部机组出力用 object_type=发电机、plant_name=电厂全名、business_goal=有功功率和原时间窗，网关按ST_ID列出机组并分批给出动作。多条直流等同类对象同指标用object_names。以上均不传object_name或business_goals。返回business_map（业务区域、对象/指标/表的关系、路径、证据关口）。无business_goal/business_goals时仅发现、不访问源。在同一对象与窗口查询多个业务指标时，优先传business_goals（1–6项，与business_goal互斥）单次批量解析并合并后续量测发现动作。先读goal_summary和provenance.next_actions。choice_points按total_candidates和next_choice_page翻页，原参数不变，仅修改choice_page。历史记录不证明当前窗口有数。就绪分项按实例回源限制复用原动作参数，受保护动作逐次执行，保留wait_seconds=15，成功后直接用job_id对齐。不同分项口径须按序传等长business_scopes，例如风电、光伏、负荷分别传调度口径、含低压分布式口径、含低压分布式口径，不能再传business_scope。给业务指标名、对象类型/名称和原带时区窗口，依据同类型源目录解析实际指标、对象编码及有条件下一步，结合本地数据导图和历史实证。choice_points列出同名对象、多口径指标和多来源的候选与依据。历史命中不证明当前窗口覆盖。区域负荷须区分调度/全社会等business_scope，行业负荷、预测/调控负荷不能替代运行实绩；气温/降水按实况表与实际字段规划。歧义、未完整目录和缺绑定明确报告，不能随机试表/改日期。组织模型未授权不阻塞对象目录及已授权数据读取。"""
    raise RuntimeError('Unbound')

async def search_national_directory(kind: Literal['tables','types','fields','metrics'], query: str='', table: str|None=None, page_index: Annotated[int,Field(ge=1)]=1, limit: Annotated[int,Field(ge=1,le=200)]=20, object_code: str|None=None, access_mode: Literal['auto','source','cache']='auto', queries: Annotated[list[str],Field(min_length=1,max_length=8)]|None=None) -> Result:
    """直接有界检索国调表、类型、字段或指标定义，不要求先建索引。多关键词优先使用queries一次合并检索（1–8个词），减少多轮试探。fields用table限定，types/tables/metrics可用object_code按源对象类型编码限定；对象类型是测谁，指标是测什么。metrics按对象归属筛选。metric_owner是网关已核定的取数归属，登记表名只供审计，不据此改选方法。no_native_route时停止跨对象试取。实际覆盖仍须验证。返回原编码、显示值和后续页；access_mode=auto按新鲜索引/缓存及同条件回源，source强制总线核对，cache不取源。"""
    raise RuntimeError('Unbound')

async def lookup_national_dictionary(
    dictionary: Annotated[str, Field(description="国调目录发现的 SG_DIC_ 字典表名")],
    value: Annotated[str, Field(min_length=1, max_length=128, description="字典原始标签")],
) -> Result:
    """在当前国调来源按字典标签查编码，并返回源字段映射。每次检查一个字典，结果有界，来源拒绝或超限保留缺口。"""
    raise RuntimeError('Unbound')


async def get_network_model_artifact(artifact_ref: Annotated[str, Field(pattern="^[a-f0-9]{64}$")]) -> Result:
    """读取 get_national_grid_case 返回的 artifact_ref 对应的 pandapower 拓扑包校验信息。仅限拓扑，不可运行潮流。"""
    raise RuntimeError("Unbound")


async def read_network_model_artifact(
    artifact_ref: Annotated[str, Field(pattern="^[a-f0-9]{64}$")],
    offset: Annotated[int, Field(ge=0)] = 0,
    length: Annotated[int, Field(ge=1, le=196608)] = 65536,
    expected_sha256: Annotated[str, Field(pattern="^[a-f0-9]{64}$")] | None = None,
) -> Result:
    """按字节分块读取国调拓扑 ZIP，按 next_offset 续读并核对完整文件摘要。"""
    raise RuntimeError("Unbound")


async def list_national_grid_cases(
    case_kind: Literal["topology","branch","section","station_equivalent"] = "topology",
    grid: str | None = None,
    history_at: str | None = None,
    verified_only: bool = False,
    parent_id: str | None = None,
    page_index: Annotated[int, Field(ge=1)] = 1,
    page_size: Annotated[int, Field(ge=1, le=100)] = 20,
) -> Result:
    """用 case_kind=station_equivalent 查询 SGAI-AH4 的四站等值实验。可用 grid 传 SGAI 系列编号查询各历史分钟。case_kind=branch 查询单线潮流实验，section 查询输电断面有功复算。两者可按 grid 全名、history_at 北京时间分钟精确筛选，返回 cases。默认 topology 查询拓扑目录。verified_only=true 仅列出已经验收的真实运行算例，默认从国调 Atlas 列出可选电网及其层级、上级原码。候选电网不等于就绪算例。已知完整电网名称时可直接用 get_national_grid_case。"""
    raise RuntimeError("Unbound")


async def get_national_grid_case(
    grid: Annotated[str, Field(min_length=1, max_length=160)],
    descendants: bool = True,
    minimum_kv: Annotated[float, Field(gt=0, le=1500)] = 220,
    boundary: Literal["internal", "include_external"] = "internal",
    purpose: Literal["open", "inspect", "operating"] = "open",
    enrich_from_bus: bool = False,
    expected_case_id: str | None = None,
    history_at: str | None = None,
    max_age_minutes: Annotated[int, Field(ge=0, le=1440)] = 0,
    case_kind: Literal["topology","branch","section","station_equivalent"] = "topology",
    engine: Literal["pandapower","pypsa"] | None = None,
) -> Result:
    """grid 传 SGAI 系列编号可打开固定参考算例或指定历史分钟。SGAI-AH4 是四站等值实验，支持 station_equivalent 和 pandapower。按电网名打开实验需传目录中的 case_kind、grid、expected_case_id，可指定 history_at 精确分钟。branch 可选 engine=pandapower 或 pypsa，native 用 read_national_grid_case 下载。section 仅复算成员有功。均非完整省网潮流。传电网全名或原码，默认从国调观测包打开 pandapower 线路端拓扑。用 read_national_grid_case 读取 topology.artifact。附线路端量测、主变绕组及试验原始记录和等值负荷候选值。未核实的主变接线与节点注入不参与求解，不能跑完整潮流。inspect 核对范围。operating 查询历史日或时刻，缺少真实断面不生成求解文件。"""
    raise RuntimeError("Unbound")


async def read_national_grid_case(artifact: str, offset: Annotated[int, Field(ge=0)] = 0,
                                  length: Annotated[int, Field(ge=1, le=196608)] = 65536) -> Result:
    """只读同源国调算例文件。按 next_offset 拼接解码后的字节并校验 SHA-256。topology 是 pandapower 线路端拓扑 JSON，observations 是国调原始核查 ZIP。"""
    raise RuntimeError("Unbound")


async def get_national_grid_model(
    family: Literal['grid', 'plant', 'substation', 'line', 'dc_line', 'transformer', 'generator', 'load', 'busbar', 'breaker', 'disconnector', 'ground_disconnector', 'capacitor', 'reactor'] | None = None,
    topology: Literal["general", "sg", "multiport"] = "general",
    station_id: str | None = None,
    equipment_ids: Annotated[list[str] | None, Field(min_length=1, max_length=20)] = None,
    page_index: Annotated[int, Field(ge=1, le=1000000)] = 1,
    page_size: Annotated[int, Field(ge=1, le=20)] = 10,
) -> Result:
    """国调电网计算模型。无参查 Atlas 模型清单，按 family 分页或传设备原码批量取得一次接线、节点、绕组及分表电气参数。单站用 station_id，线路保留对端。全网逐类读到 next_page 为空，保留边界与逐件缺口。只交付源节点模型，不按常态合并开关，不默认单位或潮流就绪。"""
    raise RuntimeError('Unbound')


async def query_national_model_records(table: str, columns: list[str], domain: Literal['container','generation','transformation','transmission','dc','distribution']|None=None, filters: dict[str,str]|list[dict[str,Any]]|None=None, page_index: Annotated[int,Field(ge=1)]=1, page_size: Annotated[int,Field(ge=1,le=200)]=20, access_mode: Literal['auto','source','cache']='auto') -> Result:
    """通过已核实模型服务读取一页国调对象。按厂站关联与设备名共同定位，filters为源字段等值条件；源编码和显示值分开。需要归属时选机组ST_ID、电厂CONNECTIVE_PG_ID、电网PARENT_ID及LEVEL，断面选GRID_ID，线端选LINE_ID和ST_ID，绕组选TRANSFM_ID。object_relations按表和编码解释引用，target_verified=false表示未回查目标行，relation_gaps表示无法核定的引用。调度机构不是接入电网，不按归属自动累加。跨页不承诺事务快照。access_mode=source可强制同条件调用总线，auto索引未完整/过期/零命中自动回源，cache仅本地。"""
    raise RuntimeError('Unbound')

async def prepare_national_query(table: str, columns: list[str], filters: list[dict[str,Any]]|None=None, domain: Literal['container','generation','transformation','transmission','dc','distribution']|None=None, group_by: list[str]|None=None, aggregates: list[dict[str,str]]|None=None, page_size: Annotated[int,Field(ge=1,le=200)]=200, max_source_calls: Annotated[int,Field(ge=1,le=10000)]=1000, wait_seconds: Annotated[int,Field(ge=0,le=30)]=0, sync_max_pages: Annotated[int,Field(ge=1,le=8)]=8, background_if_incomplete: bool=False, inline_limit: Annotated[int,Field(ge=0,le=500)]=0) -> Result:
    """准备国调结构化明细或源端聚合任务。先读取所需字段定义；不读业务记录。filters每项field/op/value，op支持eq/ne/gt/gte/lt/lte/like/in。聚合时columns等于group_by，aggregates每项function/column/alias，function=count/sum/avg/min/max；count可用*。显式时间字段条件用于跨年范围，源扫描成本未知，LIMIT不保证成本。源端返回才证明本次聚合可用，样本sum不当电量。"""
    raise RuntimeError('Unbound')

async def advance_national_query(job_id: str, max_pages: Annotated[int,Field(ge=1,le=8)]=1, retry_failed: bool=False, background: bool=False, inline_limit: Annotated[int,Field(ge=0,le=500)]=0) -> Result:
    """推进国调持久查询。同步最多8页/30秒；按计划execution_policy区分目录10秒、模型30秒、聚合或历史明细60秒、历史聚合120秒。长查询用background=true启动后台并立即返回，后台按累计时间及源调用预算推进；get_national_query查看进度，read_national_result只读已存结果。失败必须显式retry_failed，不自动重试。"""
    raise RuntimeError('Unbound')

async def get_national_query(job_id: str, wait_seconds: Annotated[int,Field(ge=0,le=30)]=0, inline_limit: Annotated[int,Field(ge=0,le=500)]=0) -> Result:
    """读取国调查询计划、进度、源调用数及失败原因；只查本地任务，不触发源请求。"""
    raise RuntimeError('Unbound')

async def read_national_result(job_id: str, cursor: str|None=None, limit: Annotated[int,Field(ge=1,le=2000)]=20, omit_identical_codes: bool=False) -> Result:
    """按本任务游标读取国调结果及原编码。遵循next_cursor，保留partial和state；不混用内网引用，不重新取源。"""
    raise RuntimeError('Unbound')

async def cancel_national_query(job_id: str) -> Result:
    """取消国调任务后续推进，保留已提交结果；不声称已取消源端运行中的SQL或RPC。"""
    raise RuntimeError('Unbound')

async def discover_national_measurements(
    method: Annotated[str|None,Field(description='由本工具无参发现返回的methods选择；绑定查询须同时给object_ids和metric_id（或批量metric_ids/business_metrics）')]=None,
    object_ids: Annotated[list[str]|None,Field(description='query_national_model_records返回的codes[].ID原编码；不得填业务名称或跨来源编码',min_length=1,max_length=10)]=None,
    metric_id: Annotated[str|None,Field(description='search_national_directory按对应对象表检索metrics取得的MEAS_ID')]=None,
    start_time: Annotated[str|None,Field(description='用户原始开始时刻，带时区且分钟对齐；与end_time一起提供可生成完整下一步参数')]=None,
    end_time: Annotated[str|None,Field(description='用户原始不包含的结束时刻，保持用户时间范围，不为找数据改日期')]=None,
    sample_minutes: Annotated[int,Field(ge=1,le=60,description='保持用户要求的原始采样分钟，须整除60；默认1分钟，60不是小时均值')]=1,
    lookup_source: bool=False,
    business_metric: Annotated[str|None,Field(description="服务已配置的业务键或别名，例如 grid.load。显式 metric_id 优先。")]=None,
    metric_ids: Annotated[list[str],Field(min_length=1,max_length=8,description='同对象批量核实数据源绑定的1–8个唯一MEAS_ID列表（与metric_id/business_metric/business_metrics互斥）')]|None=None,
    business_metrics: Annotated[list[str],Field(min_length=1,max_length=8,description='同对象批量解析默认编码并核实绑定的1–8个唯一业务键/别名列表（与metric_id/business_metric/metric_ids互斥）')]|None=None,
    history_object_code: Annotated[str|None,Field(pattern='^[0-9]{4}$',description='仅在线，按对象类型核实原始记录。0421、0429、0430 日前传完整北京时间交易日和 sample_minutes=15，其余按整点小时。传单个object_ids、metric_id、lookup_source=true，不传method。')]=None,
) -> Result:
    """业务量测入口：无原生方法可用history_object_code核实原始记录。0421、0429、0430 仅限日前，按 history_check 传 sample_minutes=15 和完整北京时间交易日。0402、0403、0457的计划预测分区传完整日和sample_minutes=15。0021仅限完整日统计。1210、1211查线端，其他小时记录限同年内最多一天。按来源与业务维度分别返回prepare_national_query动作，不推断槽位、单位或RPC等价性。无参查看名称定位步骤、对象表与方法；单指标用metric_id（或business_metric），同对象查多指标用metric_ids（或business_metrics，1–8项），单指标与批量参数互斥、切勿同传。lookup_source=true时按原对象/指标/窗口有界直查总线实际记录键（最多首个相交小时一页），无需先有成功缓存。候选键不证明RPC等价或整段覆盖。附用户原始时间窗可返回完整prepare下一步参数；多候选或无证据停止猜码。证据不保证其他时段覆盖。"""
    raise RuntimeError('Unbound')

async def query_national_month_features(
    object_id: str, metric_id: str, data_source_id: str,
    month: Annotated[str, Field(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$",description="已结束的北京时间自然月 YYYY-MM")],
    station_id: str | None = None,
) -> Result:
    """按月查询源端预计算特征。单对象、单来源、一次调用。调度电网11032001、电厂30022001、母线00002202，变电站负荷/输电断面/发电机/变压器绕组/交流线路00002001。线路必填厂站端station_id。需已确认的对象与来源编码。返回源报记录，统计桶跨度和整月覆盖未核实，禁止当作月极值或自动补查分钟。"""
    raise RuntimeError('Unbound')


async def sample_national_measurement_windows(
    method: str,
    object_id: str,
    metric_id: str,
    windows: Annotated[list[dict[str, str]], Field(min_length=1, max_length=3)],
    data_source_id: str | None = None,
    data_source_ids: Annotated[list[str], Field(min_length=1, max_length=3)] | None = None,
    sample_minutes: Annotated[int, Field(ge=1, le=60)] = 1,
    points_limit: Annotated[int, Field(ge=0, le=60)] = 0,
) -> Result:
    """用已经确认的单对象量测绑定试查短窗，返回实际点、覆盖、空结果和各窗状态。单候选源传data_source_id，多候选源传data_source_ids（1–3源，总探查数data_source_ids×windows不超过6）一次并列试查并返回by_data_source。默认points_limit=0仅返回point_count/non_empty/aggregates等摘要而省略points明细以控上下文体积，需样本明细时显式传1–60。沿用原生取数预算和时间口径。"""
    raise RuntimeError('Unbound')


async def prepare_national_measurement_query(method: str, object_ids: Annotated[list[str],Field(min_length=1,max_length=10,description='由query_national_model_records的codes[].ID取得原编码，重名先按厂站消歧')], metric_id: Annotated[str,Field(description='按对象基础表检索国调metrics取得MEAS_ID，不跨类型套码')], data_source_id: Annotated[str,Field(description='由discover_national_measurements限定对象/指标返回的verified_bindings[].data_source_id取得；不是national-sg、provider_id或source_fingerprint')], start_time: Annotated[str,Field(description='用户原始开始时间，带时区且分钟对齐')], end_time: Annotated[str,Field(description='用户原始结束时间，不包含该时刻；不擅自改日期或缩短范围')], sample_minutes: Annotated[int,Field(ge=1,le=60)]=1, max_source_calls: Annotated[int,Field(ge=1,le=10000)]=10000, wait_seconds: Annotated[int,Field(ge=0,le=30)]=0, max_initial_calls: Annotated[int,Field(ge=1,le=20)]=10, background_if_incomplete: bool=False, inline_limit: Annotated[int,Field(ge=0,le=500)]=0, include_hourly_summary: bool=False) -> Result:
    """准备国调原始量测任务。对象/指标/数据源用国调编码，时间带时区并对齐分钟；区间[start,end)。需要实际数值时短窗（不超过10个分片）按实例回源限制逐项执行，务必传wait_seconds=15、max_initial_calls=10、background_if_incomplete=true、inline_limit=20一步完成准备、取数、完整统计及首页样本返回，未完成自动转后台；include_hourly_summary默认false以保持返回紧凑，需<=72小时、1..20000点且亚小时采样的北京时间分时均值/极值时显式传true。按对象表核对指标定义，未知单位不猜。数据源先用discover_national_measurements取有证据的绑定，不能把national-sg来源标签当编码。自动拆跨年和有界源窗口，不缩短研究范围。"""
    raise RuntimeError('Unbound')

async def fetch_national_measurements(job_id: str, max_calls: Annotated[int,Field(ge=1,le=50)]=10, retry_failed: bool=False, background: bool=False, inline_limit: Annotated[int,Field(ge=0,le=500)]=0) -> Result:
    """取国调原始量测并持久保存。默认单步最多30秒；background=true由网关持续推进到完成/失败/取消/总预算耗尽，不要求模型逐片调用。失败必须显式retry_failed，重启后可按同job_id续跑。"""
    raise RuntimeError('Unbound')

async def get_national_measurement_query(job_id: str, wait_seconds: Annotated[int,Field(ge=0,le=30)]=0, inline_limit: Annotated[int,Field(ge=0,le=500)]=0, include_hourly_summary: bool=False) -> Result:
    """查看量测任务进度、实际point_count、完整任务aggregates及极值时刻，不取源。等待后台任务时可传wait_seconds=15与inline_limit避免0秒空轮询。include_hourly_summary默认false以保持返回紧凑，需<=72小时、1..20000点且亚小时采样的北京时间分时均值/极值时显式传true。succeeded仅表示执行完，0点且coverage未知要报告空结果缺口，不推断该时段无数据。统计针对原始数值，sum不是电量，单位/业务质量未知不提升结论。"""
    raise RuntimeError('Unbound')

async def read_national_measurements(job_id: str, cursor: str|None=None, limit: Annotated[int,Field(ge=1,le=5000)]=100) -> Result:
    """分页读已保存量测点及原始isNull、collectTime和source_time_ms。不重新取源。time为逻辑记录时间，collectTime单列；保留未知单位、质量及覆盖缺口。partial=false仅代表任务执行结束，不代表采样覆盖；统计用get_national_measurement_query的完整任务结果。"""
    raise RuntimeError('Unbound')

async def cancel_national_measurement_query(job_id: str) -> Result:
    """取消量测任务后续执行，保留已提交数据；不能据此宣称源端RPC已取消。"""
    raise RuntimeError('Unbound')

async def analyze_national_measurement_series(
    inputs: Annotated[list[dict[str, str]], Field(min_length=1, max_length=8)],
    expressions: Annotated[list[dict[str, Any]], Field(min_length=1, max_length=8)],
    alignment: Literal['inner', 'outer_zero_missing'] = 'inner',
    start_time: str | None = None,
    end_time: str | None = None,
    include_hourly_summary: bool = False,
    top_n_extremes: Annotated[int, Field(ge=1, le=10)] = 1,
) -> Result:
    """纯本地只读多序列对齐派生计算（零总线请求）。示例：inputs=[{"alias":"load","job_id":"..."},{"alias":"wind","job_id":"..."}], expressions=[{"name":"re_sum","op":"sum","terms":["wind","pv"]},{"name":"pct","op":"ratio","numerator":["wind","pv"],"denominator":"load","scale":100}]。支持 sum/diff/linear/product/ratio，返回对齐点数、均值、sum、极值、精确时刻及同期各输入分量值与可选北京时间分时汇总。"""
    raise RuntimeError('Unbound')

async def prepare_national_export(source_job_id: str, source_kind: Literal['measurement','records','hourly_mean']='measurement', max_rows: Annotated[int,Field(ge=1,le=10000000)]=10000000, max_bytes: Annotated[int,Field(ge=1,le=268435456)]=268435456, ttl_seconds: Annotated[int,Field(ge=1,le=31536000)]=86400, run_sync: bool=False) -> Result:
    """将已完成国调任务准备为CSV分片导出。source_kind=measurement导出原始量测，records导出结构化查询原列及__source_codes源编码；hourly_mean对已保存的亚小时原始样本按对象/指标/来源及北京时间小时计算有效样本算术均值，附有效/未知/无效点数与完整性，空桶不补零；不猜单位/质量。只读已保存结果，不取源、不改采样或聚合口径。保留未知单位、质量与覆盖缺口；完成时附delivery-report.json报告与分片哈希，max_bytes包括报告。返回job_ref用于推进。"""
    raise RuntimeError('Unbound')

async def advance_national_export(job_id: str, max_pages: Annotated[int,Field(ge=1,le=8)]=1, retry_interrupted: bool=False) -> Result:
    """推进CSV导出并持久保存分片和游标；重启可恢复，中断须显式retry_interrupted。每页最多1000行，不重新取源。"""
    raise RuntimeError('Unbound')

async def get_national_export(job_id: str, artifact_offset: Annotated[int,Field(ge=0)]=0, artifact_limit: Annotated[int,Field(ge=1,le=100)]=50) -> Result:
    """查看导出状态、分片哈希/大小/有效期、行数和源缺口。artifacts默认50项，按next_artifact_offset续读；总行数及可用状态不受分页影响。完成仅表示文件生成，不证明业务覆盖。"""
    raise RuntimeError('Unbound')

async def cancel_national_export(job_id: str) -> Result:
    """取消后续导出页，保留已提交分片；不取消源量测任务。"""
    raise RuntimeError('Unbound')

async def describe_national_artifact(artifact_id: str) -> Result:
    """读取当前国调来源文件的大小、SHA256、有效期和来源。过期或跨来源引用拒绝。"""
    raise RuntimeError('Unbound')

async def read_national_artifact(artifact_id: str, offset: Annotated[int,Field(ge=0)]=0, limit: Annotated[int,Field(ge=1,le=2097152)]=65536) -> Result:
    """有界下载文件字节，data_base64解码后按offset拼接，next_offset为空表示结束。完整下载须核对size_bytes和SHA256。不重新取源。"""
    raise RuntimeError('Unbound')

async def prepare_national_delivery(source_job_ids: Annotated[list[str],Field(min_length=1,max_length=100)], max_source_calls: Annotated[int,Field(ge=1,le=10000)]=10000, max_rows: Annotated[int,Field(ge=1,le=10000000)]=10000000, max_bytes: Annotated[int,Field(ge=1,le=268435456)]=268435456, ttl_seconds: Annotated[int,Field(ge=1,le=31536000)]=86400) -> Result:
    """将1–100个已准备的准确量测任务组织成持久交付任务，保留各自对象、指标、来源、原窗口与采样；不改成小时平均，不猜来源。统一限制后续取数调用及文件行数/字节（含报告），返回job_ref。准备只读本地状态。"""
    raise RuntimeError('Unbound')

async def advance_national_delivery(job_id: str, retry_interrupted: bool=False, background: bool=False) -> Result:
    """推进多任务交付：background=true持续到完成/取消/中断，最多两个后台交付任务，进程重启后需按原job_id显式恢复。每步最多一次源调用和一个CSV页，持久保存取数/导出检查点。source_calls为调用前保守预留次数，含可能未发出的中断请求；中断须显式重试，源失败须先处理原任务。"""
    raise RuntimeError('Unbound')

async def get_national_delivery(job_id: str, delivery_offset: Annotated[int,Field(ge=0)]=0, delivery_limit: Annotated[int,Field(ge=1,le=10)]=10) -> Result:
    """读取多任务交付进度、已完成导出及缺口；无源调用。deliveries最多10项，用next_delivery_offset续读；嵌套artifacts分页需用对应job_ref调用get_national_export。每项deliveries含CSV与报告引用，经read_national_artifact下载；成功不代表源业务覆盖。"""
    raise RuntimeError('Unbound')

async def cancel_national_delivery(job_id: str) -> Result:
    """停止该交付任务后续推进，保留已提交文件；输入源任务可共享，不取消源任务或已在执行的远端请求。"""
    raise RuntimeError('Unbound')

GROUPS={'national_service_discovery':('目录与服务预检',['discover_national_bus','search_national_directory','lookup_national_dictionary']),
        'national_model_data':('模型数据获取',['query_national_model_records','get_national_grid_model','list_national_grid_cases','get_national_grid_case','read_national_grid_case']),
        'national_structured_query':('结构化查询与任务',['prepare_national_query','advance_national_query','get_national_query','read_national_result','cancel_national_query'])}
GROUPS['national_measurement_data']=('原始量测与跨年任务',['discover_national_measurements','sample_national_measurement_windows','prepare_national_measurement_query','fetch_national_measurements','get_national_measurement_query','read_national_measurements','cancel_national_measurement_query','analyze_national_measurement_series'])
MUTATIONS={'fetch_national_measurements','cancel_national_measurement_query','prepare_national_query','advance_national_query','cancel_national_query'}
GROUPS['national_file_delivery']=('任务文件交付',['prepare_national_export','advance_national_export','get_national_export','cancel_national_export','describe_national_artifact','read_national_artifact'])
MUTATIONS.add('get_national_grid_case')
MUTATIONS.update({'prepare_national_export','advance_national_export','cancel_national_export'})
GROUPS['national_delivery_runs']=('多任务交付编排',['prepare_national_delivery','advance_national_delivery','get_national_delivery','cancel_national_delivery'])
MUTATIONS.update({'prepare_national_delivery','advance_national_delivery','cancel_national_delivery'})
def make_tool(function,name):
    tool=Tool.from_function(function,name=name,annotations=ToolAnnotations(readOnlyHint=name not in MUTATIONS,destructiveHint=False,idempotentHint=name not in MUTATIONS,openWorldHint=False))
    tool.description+=' 返回provenance.service_bus_calls为本次工具触发的总线调用次数、耗时、服务/方法/表、响应码及关联ID；后台任务data.service_bus_calls另列累计业务取数（不含准备期目录读取）。本地读结果为0次，不与任务累计相加。'
    tool.fn_metadata.arg_model.model_config['extra']='forbid';tool.fn_metadata.arg_model.model_rebuild(force=True)
    tool.parameters=tool.fn_metadata.arg_model.model_json_schema()
    from .parameter_guidance import describe
    for param,schema in tool.parameters.get('properties',{}).items():
        schema['description']=describe(name,param)
    return tool

def load(gateway,contract):
    config=dict(gateway.catalog.settings.tool_connections.get(PROVIDER_ID,{}))
    replay_path=config.get('private_replay_path')
    if replay_path and any(config.get(k) for k in ('url','token_file','metadata_only','offline_catalog_path')):
        raise ValueError('Private historical replay requires an isolated connection')
    case_atlas=config.get("historical_case_atlas")
    if case_atlas and (replay_path or config.get("metadata_only") or not config.get("observation_library_path")):
        raise ValueError("Historical grid archive requires an isolated model library on a configured bus")
    metadata_only=config.get('metadata_only') is True
    if config.get('offline_catalog_path') and not metadata_only:
        raise ValueError('National snapshot requires metadata_only=true')
    snapshot=metadata_only and bool(config.get('offline_catalog_path'))
    configured=snapshot or bool(config.get('state_path') and (replay_path or metadata_only or (config.get('url') and config.get('token_file'))))
    def source_disabled(*args, **kwargs):
        raise BridgeError('provider_source_access_disabled')

    def service():
        def create_bus():
            if replay_path:
                from .private_replay import create_bus
                replay_bus = create_bus(config['state_path'], replay_path)
                replay_bus.observation_library_path = config.get("observation_library_path")
                return replay_bus
            return NationalBus(config, call=source_disabled if metadata_only else None)

        if hasattr(gateway,'resource'):return gateway.resource(PROVIDER_ID,create_bus)
        if not hasattr(gateway,'_national_bus_provider'):gateway._national_bus_provider=create_bus()
        return gateway._national_bus_provider
    if configured and not snapshot:
        bus=service()  # Register without reading the source.
        bus.source_access_allowed=lambda:not metadata_only and getattr(gateway,'_provider_source_access_allowed',lambda provider:True)(PROVIDER_ID)
    bindings={}
    model_transport = {"get_network_model_artifact","read_network_model_artifact"}
    historical_tools = model_transport | {"list_national_grid_cases", "get_national_grid_case", "read_national_grid_case"}
    with_bundle = model_transport <= {item["name"] for item in contract["tools"]}
    for item in contract['tools']:
        name=item['name'];function=globals()[name]
        def bind(fn,operation):
            @wraps(fn)
            async def handler(**arguments):
                if not configured:
                    return result('unavailable',gaps=[gap('provider_not_configured','国调桥接连接尚未配置')],provenance={'provider_id':PROVIDER_ID,'source_requests':0,'source_access_attempted':False,'service_bus_calls':current_bus_calls([0,[]])})
                if metadata_only and not snapshot and (operation != 'discover_national_measurements' or arguments.get('lookup_source')):
                    return result('unavailable', gaps=[gap('provider_source_access_disabled', '当前连接仅提供国调指标元数据')], provenance={'provider_id': PROVIDER_ID, 'source_requests': 0})
                discovery = operation in {"discover_national_bus", "discover_national_measurements"}
                def execute():
                    if snapshot:
                        from .offline_snapshot import read_snapshot
                        return read_snapshot(config,operation,arguments)
                    bus=service()
                    if case_atlas and operation in historical_tools:
                        from .case_library import historical_bus
                        def archive(live=bus):
                            return historical_bus(live, case_atlas, config["observation_library_path"])
                        bus=gateway.resource((PROVIDER_ID,"historical-grid"),archive) if hasattr(gateway,"resource") else archive()
                    if operation=='discover_national_bus':
                        data=bus.discover(**arguments)
                        if data.get('business_resolutions'):
                            items=[]
                            for row in data['business_resolutions']:
                                item={key:row[key] for key in ('business_goal','requested_scope','state','missing_inputs')}
                                if row.get('metric'):
                                    item.update(measurement_id=row['metric']['MEAS_ID'],name=row['metric']['NAME_CHN'],
                                                basis=row.get('metric_read_from'))
                                if row.get('metric_owner'):
                                    item['metric_owner']=row['metric_owner']
                                if row.get('source_recommendation'):
                                    item['source_recommendation']=row['source_recommendation']
                                items.append(item)
                            return {'goal_summary':items,**data}
                        return data
                    if operation=='search_national_directory':return bus.search_directory(**arguments)
                    if operation=='lookup_national_dictionary':return bus.lookup_dictionary(**arguments)
                    if operation in model_transport:
                        from .grid_artifact import transport
                        if not (replay_path or case_atlas) or not config.get("observation_library_path"):
                            raise BridgeError("model_artifact_unavailable")
                        return transport(bus, **({"offset":0, **arguments} if operation.startswith("read_") else arguments))
                    if operation in ('list_national_grid_cases', 'get_national_grid_case', 'read_national_grid_case'):
                        from .grid_case import list_cases, grid_case, read_case
                        handler = {'list_national_grid_cases': list_cases, 'get_national_grid_case': grid_case,
                                   'read_national_grid_case': read_case}[operation]
                        if operation == "get_national_grid_case":
                            return handler(bus, **{"purpose":"open", **arguments}, with_bundle=with_bundle)
                        return handler(bus, **arguments)
                    if operation == 'get_national_grid_model':
                        from .grid_model import grid_model
                        return grid_model(bus, **arguments)
                    if operation=='query_national_model_records':
                        args=dict(arguments);domain=args.pop('domain',None);return bus.query_model_records(domain,**args)
                    if operation in GROUPS['national_delivery_runs'][1]:
                        runs=bus.deliveries()
                        mapping={'prepare_national_delivery':'prepare','advance_national_delivery':'advance',
                                 'get_national_delivery':'status','cancel_national_delivery':'cancel'}
                        return getattr(runs,mapping[operation])(**arguments)
                    if operation in GROUPS['national_file_delivery'][1]:
                        from .exports import MeasurementExports
                        exports=MeasurementExports(bus.root,bus.fingerprint,bus.measurements(),records=bus)
                        mapping={'prepare_national_export':'prepare','advance_national_export':'advance',
                                 'get_national_export':'status','cancel_national_export':'cancel'}
                        if operation in mapping:return getattr(exports,mapping[operation])(**arguments)
                        artifact_arguments=dict(arguments)
                        identity=artifact_arguments.pop('artifact_id')
                        return getattr(exports.files,'describe' if operation=='describe_national_artifact' else 'read')(identity,**artifact_arguments)
                    if operation=='query_national_month_features':
                        from .monthly_features import query
                        return query(bus, **arguments)
                    if operation=='analyze_national_measurement_series':
                        return bus.measurements().analyze_series(**arguments)
                    if operation=='discover_national_measurements' and arguments.get('history_object_code') is not None:
                        from .history_records import discover_history
                        return discover_history(bus,**arguments)
                    measurement_mapping={'discover_national_measurements':'discover','sample_national_measurement_windows':'sample_windows','prepare_national_measurement_query':'prepare',
                        'fetch_national_measurements':'fetch','get_national_measurement_query':'status',
                        'read_national_measurements':'read','cancel_national_measurement_query':'cancel'}
                    if operation in measurement_mapping:
                        if operation=='discover_national_measurements':
                            arguments_for_measurements={k:v for k,v in arguments.items() if k!='history_object_code'}
                        else:
                            arguments_for_measurements=arguments
                        return _query_step(bus.measurements(),measurement_mapping[operation],arguments_for_measurements,measurement=True)
                    mapping={'prepare_national_query':'prepare_records','advance_national_query':'advance','get_national_query':'status','read_national_result':'read','cancel_national_query':'cancel'}
                    return _query_step(bus,mapping[operation],arguments)
                def checked_execute():
                    if snapshot or not discovery or not (
                        arguments.get("business_goal") or arguments.get("business_goals") or arguments.get("lookup_source")
                    ):
                        return execute(), None
                    from .directory_projection import national_catalog_revision
                    bus = service()
                    revision = national_catalog_revision(bus, strict=True)
                    data = execute()
                    if revision != national_catalog_revision(bus, strict=True):
                        raise BridgeError("measurement_catalog_changed")
                    return data, revision

                counter=[0,[],{}]
                token=SOURCE_CALLS.set(counter)
                try:
                    data, checked_revision = await anyio.to_thread.run_sync(checked_execute)
                    feature = data.get('daily_features')
                    if feature and feature.get('coverage') == 'incomplete':
                        data.setdefault('gaps', []).append(dict(reason='daily_feature_incomplete',message='日特征缺失、重复或字段未通过校验，保留原记录，不补查分钟量测。'))
                    from .guidance import actions
                    available = getattr(gateway, '_published_tool_names', lambda: None)()
                    next_actions = actions(operation, arguments, data, available_tools=None if discovery else available)
                    gaps=[gap(item['reason'],item['message'],**item.get('scope',{})) for item in data.get('gaps',[])]
                    status='error' if data.get('state')=='failed' else 'partial' if gaps or data.get('state') in {'queued','running','paused','budget_exhausted','cancelled','interrupted','unavailable'} else 'ok'
                    provenance={'next_actions':next_actions,'next_action_scope':'provider','provider_id':PROVIDER_ID,'data_environment':('offline_snapshot' if metadata_only else 'live_production'),
                                  'source_accessed':counter[0]>0,'source_requests':counter[0],'service_bus_calls':current_bus_calls(counter),
                                  'source_request_scope':'current_call_only; background totals use data.source_calls',
                                  'request_kind':operation,'transaction_snapshot_verified':False}
                    if snapshot:
                        provenance.update(snapshot=data['snapshot'],source_access_attempted=False)
                    if status in {'ok','partial'}:
                        try:
                            from .directory_projection import (
                                build_national_semantic_notes,
                                national_catalog_revision,
                                national_schema_fingerprint,
                                project_directory_facts,
                            )
                            bus_obj = None if snapshot else service()
                            snap_rev = (data.get('snapshot') or {}).get('revision') if snapshot else None
                            src_instance = (
                                config.get('source_fingerprint')
                                or getattr(bus_obj, 'fingerprint', None)
                                or (data.get('source_fingerprint') if isinstance(data, dict) else None)
                                or (hashlib.sha256(config.get('url', 'not-configured').encode()).hexdigest() if config.get('url') else None)
                                or 'national-bus'
                            )
                            cat_rev = checked_revision or national_catalog_revision(bus_obj, snapshot_revision=snap_rev)
                            provenance['source_instance'] = src_instance
                            provenance['catalog_revision'] = cat_rev
                            provenance['schema_fingerprint'] = national_schema_fingerprint(bus_obj, catalog_revision=cat_rev)
                            facts = project_directory_facts(operation, arguments, data, bus=bus_obj, source_instance=src_instance)
                            if facts:
                                provenance['directory_facts'] = facts
                            notes = build_national_semantic_notes(operation, arguments, data)
                            if notes:
                                provenance['semantic_notes'] = notes
                        except Exception:
                            pass
                    provenance.update(projection(counter))
                    if counter[2]:provenance['next_actions']=[]
                    if discovery:
                        from .navigation_policy import finalize_navigation
                        finalize_navigation(data, provenance, protected=bool(counter[2]), available=available)
                    return result(status,data=data,gaps=gaps,provenance=provenance)
                except Exception as error:
                    reason=getattr(error,'reason','invalid_query' if isinstance(error,ValueError) else 'provider_execution_failed')
                    if snapshot and reason in ('provider_source_access_disabled','dictionary_snapshot_unavailable','dictionary_revision_changed'):
                        err_data = {'code': 'revalidation_required', 'reason': reason} if reason == 'dictionary_revision_changed' else None
                        return result('unavailable',data=err_data,gaps=[gap(reason,{'provider_source_access_disabled':'离线快照禁止回源及业务取数。','dictionary_snapshot_unavailable':'离线目录快照不可读或不完整。','dictionary_revision_changed':'目录快照版本已变化，请重新核准。'}[reason])],
                                      provenance={'provider_id':PROVIDER_ID,'data_environment':'offline_snapshot','source_accessed':False,'source_access_attempted':False,'source_requests':0,'service_bus_calls':current_bus_calls(counter)})
                    message='量测指标不属于所选对象表；请用search_national_directory按该表检索metrics，不跨类型套码。' if reason=='metric_not_declared_for_object_type' else '国调查询失败；核对字段、范围、源授权及任务状态，不跨源补齐。'
                    if reason=='aggregate_columns_must_match_group_by':message='聚合columns必须等于group_by；请明确分组字段，不能把参数拒绝解释为源无数据。'
                    if reason=='source_time_requires_date_literal':message='源时间列不能直接与Unix毫秒数字比较；请按源字段时间契约使用日期时间字面量，原始量测RPC的毫秒单位不适用于SQL时间列。'
                    if reason=='invalid_aggregate_alias':message='聚合alias须为大写SQL标识符，例如ROW_COUNT；这是查询构造问题，不代表源不可用。'
                    if reason=='source_fields_not_declared':message='源目录未声明这些字段，见invalid_fields；先读取该表字段定义，不猜列名，也不解释为业务数据不可用。'
                    if reason=='data_source_is_provider_label':message='data_source_id不能使用来源标签；请用discover_national_measurements按原对象、指标和时间取得已观察绑定，不猜码。'
                    details = dict(getattr(error,'public_details',{}))
                    guidance = {
                        'case_library_unavailable': '当前未挂载国调研究算例库，请核对历史回放连接配置。',
                        'case_library_invalid': '算例库文件与验收记录不符，停止下载。',
                        'source_container_feature_disabled': '当前实例访问 CalculateConMeasHis 曾被国调代理拒绝（4005 未授权），已暂停该服务，本次未回源。请联系总线管理员开通后恢复，禁止自动重试。',
                        'source_feature_access_denied': '国调代理拒绝当前身份访问专用特征值服务（4005 未授权）。请联系总线管理员核对授权，不自动重试。',
                        'source_feature_proxy_error': '特征服务代理未成功，请核对桥接版本和服务权限，不自动重试。',
                        'source_feature_service_error': '特征服务未返回成功业务码，停止本次查询，不解释为无记录。',
                        'source_feature_invalid_response': '特征返回的对象、端点、统计日期或数值未通过校验，不能用于分析。',
                        'national_case_atlas_incomplete': '国调 Atlas 缺少完整有效的电网、厂站或线路名录，请核对模型同步状态。',
                        'national_case_source_changed': '原码、接线或算例版本已变更，请按原范围重新核对。',
                        'national_case_transformer_budget': '多电压厂站、主变或关联页超出补参预算，未截断。请检查范围。',
                        'national_case_parameter_budget': '当前范围超过在线补参上限 500 条，未截断。请明确更小范围或选用无补参研究算例。',
                        'offline_grid_model_not_captured': '本地回放仅有模型目录，未采集完整一次接线与参数。请停止，不跨源补齐。',
                        'model_domain_required': '表未登记唯一模型服务，请显式选择 domain。',
                        'unsupported_model_filter': '模型服务要求唯一字段、eq 运算符和字符串值。',
                        'partitioned_in_requires_single_detail_filter': '大 IN 列表支持一个明细筛选条件。',
                        'measurement_catalog_changed': '目录归属或定义已变更，按原对象、指标和窗口重新发现来源并创建新任务。',
                        'catalog_revision_unavailable': '不能核对目录版本，停止签发导航动作。请检查目录状态。',
                        'object_id_method_mismatch': '对象编码与量测方法不匹配。按expected_object_table核对归属和指标，expected_method为空时无原生方法，禁止借用关联对象的方法。',
                    }
                    if reason in guidance:
                        message = guidance[reason]
                    if isinstance(error, ValueError):
                        if operation == 'analyze_national_measurement_series':
                            from .series_alignment import ALIGN_EXAMPLE
                            details['expected_format'] = ALIGN_EXAMPLE
                        safe_validation_messages = {
                            '需使用匹配的国调对象、指标和数据源编码','交流线路须指定厂站端编码',
                            '仅线路接受厂站端编码','月份格式为 YYYY-MM','仅允许已结束的北京时间自然月',
                            'Invalid bounded model request', 'Invalid model filters', 'Unknown catalog access mode',
                            'Conditions require field/op/value', 'Unsupported condition operator',
                            'Invalid bounded condition value', 'IN requires 1–1000 values',
                            'Expected 1–8 nonempty directory keywords', 'Invalid bounded directory request',
                            'Invalid result cursor', 'Unknown query job',
                            'Provide one business_scopes entry per business goal without business_scope',
                            'Business goal and explicit scope conflict',
                            'Provide business_goal or business_goals, not both',
                            'Select 1–6 nonempty bounded business goals',
                            'Choose single metric or batch metrics, not both',
                            'Provide metric_ids or business_metrics, not both',
                            'Select 1–8 unique source metrics',
                            'Select 1–8 unique business metrics',
                            'Provide either data_source_id or data_source_ids',
                            'Select 1–3 unique data sources',
                            'At most 6 source-window probes per call',
                            'points_limit must be an integer between 0 and 60',
                            'Select 1–8 aligned input series',
                            'Each input requires alias, job_id, and optional object_id',
                            'Invalid series alias identifier',
                            'Each input requires a valid job_id',
                            'Input object_id must be a non-empty string when provided',
                            'alignment must be inner or outer_zero_missing',
                            'include_hourly_summary must be a boolean',
                            'top_n_extremes must be an integer between 1 and 10',
                            'start_time must be earlier than end_time',
                            'Select 1–8 aligned expressions',
                            'Each expression must be an object',
                            'Each expression requires a non-empty name up to 64 chars',
                            'Complete the source task before aggregation',
                            'object_id is required for multi-object measurement jobs',
                            'Object does not belong to source task',
                            'Input series exceeds aligned analysis bound (100000 points); narrow start_time/end_time',
                            'ratio.min_denominator_abs must be non-negative',
                            'diff requires declared left and right aliases',
                            'linear requires 1–8 {alias, weight} term objects',
                        }
                        detail = str(error)
                        if (detail in safe_validation_messages
                                or detail.startswith(('Unknown expression alias:', 'Duplicate series alias:', 'Duplicate expression name:', 'Unsupported expression op:'))
                                or detail.endswith(('must list 1–8 series terms', 'requires 1–8 declared alias terms', 'requires 2–8 declared alias terms', 'must be a finite number', 'must be an alias or {alias, weight}'))):
                            details['detail'] = detail[:240]
                        else:
                            details['detail'] = message[:240]
                    elif isinstance(error, BridgeError):
                        details['phase'] = operation
                    if reason in ('measurement_catalog_changed', 'dictionary_revision_changed'):
                        details['code'] = 'revalidation_required'
                    err_data = {'code': 'revalidation_required', 'reason': reason, **details} if reason in ('measurement_catalog_changed', 'dictionary_revision_changed') else None
                    return result('error',data=err_data,gaps=[gap(reason,message,source_code=getattr(error,'source_code',None),**details)],
                                  provenance={**projection(counter),**({'data_environment':'offline_snapshot','source_accessed':False} if snapshot else {}),'provider_id':PROVIDER_ID,'retry_policy':'explicit_only','remote_cancellation_confirmed':False,'source_access_attempted':counter[0]>0,'source_requests':counter[0],'service_bus_calls':current_bus_calls(counter)})
                finally:
                    SOURCE_CALLS.reset(token)
            return handler
        handler=bind(function,name)
        if replay_path or (case_atlas and name in historical_tools):
            from .private_replay import offline
            handler=offline(handler)
        tool=make_tool(handler,name)
        available=configured
        if snapshot:
            from .offline_snapshot import TOOLS, describe_snapshot_parameters
            available=name in TOOLS
            if contract.get('version', '').endswith('-offline.2'):
                describe_snapshot_parameters(tool.parameters)
        tool.meta={'data-gateway/availability':{'status':'configured' if available else 'not_configured','live_data_verified':False}}
        if replay_path and name=='discover_national_bus':
            tool.meta['data-gateway/availability']['measurement_route']='historical_window_v1'
        bindings[item['execution']['target']]=tool
    return bindings
