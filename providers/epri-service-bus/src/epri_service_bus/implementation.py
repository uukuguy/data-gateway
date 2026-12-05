"""MCP bindings for service bus investigations."""
from epri_service_bus.measurement_batch import BatchRequest
from epri_service_bus.computation_contracts import FeatureOptions, DerivedOptions, AggregateOptions, PeriodOptions
from data_gateway.measurement_api import MeasurementRequest
from data_gateway.contracts import Result
from mcp.types import ToolAnnotations
from typing import Literal
from .query_contracts import BusStructuredQuery
from .record_series import RecordSeriesMapping
from .client_contracts import BusResult, CatalogSearchResult, EmptyOptions, EventOptions, SimilarityOptions, DecomposeOptions, SelectionOptions, ModelFilter, AnalysisStep, plain, ProductionKeysResult, DirectorySearchResult, ExplorationBudget, ProductionExplorationResult, ProductionCoverageResult
from typing import Annotated
from pydantic import Field

ANNOTATIONS = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

async def discover_measurement_services() -> BusResult:
    """发现已配置服务总线的可调用量测方法及请求约束。"""
    raise RuntimeError('Unbound investigation tool')

async def discover_bus_models() -> BusResult:
    """发现连接源标识、数据环境、已整理对象名录和四类字典进度，不读取业务记录。sources.tables只是已配置名录入口，不是源全部表。仅按用户当前目标补缺失证据；已知对象/时间的量测任务先核对适配与准确键，不先遍历指标、表和字段。只有定义或表级需求未知时才做对应限定检索；search_bus_catalog只定位对象，不将对象词转为指标词。跟随返回provenance.next_actions和exploration_guidance继续核验，不凭绑定数量判断报告范围。"""
    raise RuntimeError('Unbound model tool')

async def refresh_bus_directory(source: str, kind: Literal['tables','types','fields','metrics'], max_pages: int=1, page_size: int=100, reset: bool=False) -> BusResult:
    """通过ConModel读取源端对象类型、表、字段或指标字典；无数据库连接，无客户端SQL。显式刷新最多8页，每页200条；保持page_size续取，失败保留旧完整目录。目录登记不等于业务表可调用。"""
    raise RuntimeError('Unbound directory tool')

async def search_bus_directory(source: str, kind: Literal['tables','types','fields','metrics'], query: str='', table: str | None=None, limit: Annotated[int,Field(strict=True,ge=1,le=100)]=20, offset: Annotated[int,Field(strict=True,ge=0,le=10000000)]=0, object_code: str | None=None, metric_id: str | None=None, access_mode: Literal['auto','source','cache']='auto') -> DirectorySearchResult:
    """检索总线字典：kind=metrics查业务指标（负荷/温度等），tables查全源表及历史年分表，fields按table查实际列，types查业务类别。query用于定义名称或编码，不能用对象名录替代指标检索。结果provenance.next_actions提供实际参数的下一步；无匹配先检查目录类别和同义名称，定义存在和实际数值覆盖分开验证。网关无表级黑白名单。access_mode默认auto：索引未完整或无匹配时有界直查源；source强制直查，cache仅查缓存；read_from/source_accessed标明实际来源。"""
    raise RuntimeError('Unbound directory tool')

async def discover_production_measurements() -> BusResult:
    """查看已配置的时序快捷适配、年表、时间槽和单位登记；不是全部生产数据或指标清单，metric_units不是指标白名单。已知对象和时间时复用该范围，仅在量测键缺失时调用discover_production_measurement_keys，键已知则准备取数。未知对象或时点且用户允许任意样本时才选择样本发现；二者是替代任务分支。仅需原始表或路由不满足需求时查限定表字段。其它表可走prepare_bus_query/execute_bus_query，原始records经convert_bus_records_to_measurements显式转换后分析。没有专用路由不是报告章节不可分析的证据。live_data_verified=false只表示本次发现未验证取值。"""
    raise RuntimeError('Unbound production measurement tool')

async def discover_production_measurement_samples(route_id: str, limit: Annotated[int,Field(strict=True,ge=1,le=3)]=3) -> BusResult:
    """不知道设备和实际时点时，对明确生产路由读取第一页最多3条源小时记录，返回实际有数值的设备/指标/数据源/时间及prepare_arguments。单次源请求，5秒/64KiB，不排序、不续页、不重试。返回result_ref可作prepare的key_ref。只证明样本行数值存在，不证明全表/全年覆盖；无样本不证明未装载。源扫描成本未知，不能靠提高预算反复盲探。"""
    raise RuntimeError('Unbound production sample tool')

async def discover_production_measurement_keys(route_id: str, object_id: str, start_time: str, end_time: str, metric_id: str | None=None, limit: Annotated[int,Field(strict=True,ge=1,le=20)]=5) -> ProductionKeysResult:
    """对准确源对象和显式最多一小时时窗发现实际指标/数据源组合；可按已知指标过滤。不要求先知道data_source_id，只读ID/指标/数据源/行时间，单次最多20行、1次源请求、5秒/64KiB保护，不取数值、不自动重试。返回可用于prepare的准确条件；键存在不证明有效值、整窗覆盖或全季可用，截断明确保留。仅适用于已配置路由年表。"""
    raise RuntimeError('Unbound production key discovery tool')

async def prepare_production_measurement_query(route_id: str, object_id: str, metric_id: str, data_source_id: str, start_time: str, end_time: str, split_long_range: bool=False, key_ref: Annotated[str,Field(pattern='^[0-9a-f]{64}$',description='Gateway result_ref issued by discover_production_measurement_keys or discover_production_measurement_samples, stored as production_keys in this instance/provider. Not a Capstone observation/program-call ref, query_ref or dataset_ref.')] | None=None) -> BusResult:
    """准备独立生产量测查询；必须指定源返回的对象/指标/数据源编码和带时区时间窗，默认单查询最多7天；split_long_range=true可准备同一显式年分表内最多366天，返回不重叠query_refs列表，先准备再规划预算或检查点聚合。七天不是报告分析跨度上限。不同指标分别规划；跨年按已配置对应年表分别准备。可选key_ref关联已保存量测键发现，校验当前来源与准确组合并保留父引用；键证据不证明新窗口覆盖。只准备不取数，不自动回退测试源。"""
    raise RuntimeError('Unbound production measurement tool')

async def fetch_production_measurements(query_ref: str, dataset_ref: str | None=None, page_size: Annotated[int,Field(strict=True,ge=1,le=120,description='Source hourly records per page, not minute points. Resume with dataset_ref and unchanged page_size; no page_index.')]=24, exploration_ref: str | None=None) -> BusResult:
    """从生产模型总线显式读取一页（最多120源行），保存可复用dataset_ref供统计/质量等工具使用；保持page_size并传dataset_ref续取，失败不重试。映射、单位、质量未知均保留缺口。"""
    raise RuntimeError('Unbound production measurement tool')

async def plan_production_measurement_exploration(query_refs: Annotated[list[str],Field(min_length=1,max_length=128)], budget: ExplorationBudget | None=None) -> ProductionExplorationResult:
    """规划准确生产查询的源小时请求、分钟网格与槽位估算，保存生产探索plan_ref。不取源、不凭分钟分辨率判断超限。fetch传exploration_ref且保持计划page_size后，共享max_source_attempts；失败/未知仍计额度，同页不自动重试。只管关联fetch，不是所有研究或聚合任务的全局配额。"""
    raise RuntimeError('Unbound production exploration tool')

async def read_production_measurement_coverage(plan_ref: str, dataset_refs: Annotated[list[str],Field(max_length=128)] | None=None) -> ProductionCoverageResult:
    """读取生产探索账本与采样覆盖，不访问源。默认使用每查询最新已提交数据，也可显式每查询选一个累计分支；区分本计划未执行、进行/中断未知、失败、部分、完整空结果与完整有缺测。保留已存引用、尝试额度及剩余预算，页完成不等于采样齐全。"""
    raise RuntimeError('Unbound production coverage tool')

async def convert_bus_records_to_measurements(result_refs: list[str], mapping: RecordSeriesMapping) -> BusResult:
    """将已保存源端records显式转换为时序dataset_ref；不访问源。必须明确字段、槽秒偏移、对象/指标/数据源、时区/窗口/步长及单位和映射依据；不猜口径或补零。最多128个原始记录页、5万点网格，核对来源、分页完整性与缺测，拒绝重复样本和派生records。分窗转换后可接质量/统计/检查点特征；历史副本身份和原记录引用保留。"""
    raise RuntimeError('Unbound record conversion tool')

async def prepare_bus_query(source: str, tables: Annotated[dict[str,str|list[str]],Field(description='Keys are query-local aliases used by query.from/select/joins or SQL; values are exact source TABLE identifiers, artifact:<gateway result_ref>, or lists of artifact:<ref> page bindings. Not source IDs, service names, or FROM expressions.')], query: BusStructuredQuery, max_rows: Annotated[int,Field(strict=True,ge=1,le=5000)]=200, execution: Literal['auto','source','gateway']='auto') -> BusResult:
    """准备受控结构化查询。tables将本次逻辑表绑定源表或artifact:<result_ref>（可为页引用列表）；query明确from/select/where/joins/group_by/order_by。源表走总线，制品复用网关共享计算；不自动拉全表。返回执行位置、计划/成本未知项和预算，准备不访问总线。LIMIT不保证扫描成本；历史大表须准确身份和时间窗。"""
    raise RuntimeError('Unbound autonomous query tool')

async def execute_bus_query(query_ref: str, page_index: Annotated[int,Field(strict=True,ge=1,le=1000000)]=1, page_size: Annotated[int,Field(strict=True,ge=1,le=200)]=100) -> BusResult:
    """执行已准备的结构化查询并保存result_ref。源端单页最多200条，按next_page续取；网关制品计算执行一次，再用read_measurement_result分页。保留执行位置、范围、截断及来源。失败返回诊断和修改建议，不自动重试或扩大范围。"""
    raise RuntimeError('Unbound autonomous query tool')

async def prepare_bus_readonly_sql(source: str, sql: str, tables: Annotated[dict[str,str|list[str]],Field(description='Keys are query-local aliases used by query.from/select/joins or SQL; values are exact source TABLE identifiers, artifact:<gateway result_ref>, or lists of artifact:<ref> page bindings. Not source IDs, service names, or FROM expressions.')], parameters: dict[str,str|int|float|bool|None] | None=None, max_rows: Annotated[int,Field(strict=True,ge=1,le=5000)]=200, execution: Literal['auto','source','gateway']='auto') -> BusResult:
    """准备只读SQL自主探索，逻辑表经tables绑定，值使用命名参数。源端已验证聚合/受限关联/子查询/窗口，但拒绝WITH；有界制品绑定可在网关复用共享SQL引擎执行WITH、关联和窗口。先读execution_location/成本与预算，源大表性能未经整体保证，LIMIT仅限结果。准备不访问总线。"""
    raise RuntimeError('Unbound autonomous query tool')

async def execute_bus_readonly_sql(query_ref: str, page_index: Annotated[int,Field(strict=True,ge=1,le=1000000)]=1, page_size: Annotated[int,Field(strict=True,ge=1,le=200)]=100) -> BusResult:
    """执行已准备的只读SQL，遵守来源、字段版本、行数与时间预算。结果留网关并返回引用，不把大量输入下载给客户端。失败附阶段、源错误/耗时、执行不确定性和建议；超时后先缩小/分片或复用制品，避免原样盲重试。"""
    raise RuntimeError('Unbound autonomous query tool')

async def query_bus_model_records(source: str, table: str, columns: list[str] | None=None, filters: Annotated[list[ModelFilter], Field(max_length=10)] | None=None, page_index: Annotated[int,Field(strict=True,ge=1,le=1000000)]=1, page_size: Annotated[int,Field(strict=True,ge=1,le=200)]=50) -> BusResult:
    """按来源和已配置表分页查询模型记录。filters只接受field/op=eq/value字符串；每页最多200条，保留原编码和值，无任意SQL。"""
    raise RuntimeError('Unbound model tool')

async def search_bus_catalog(source: str, query: str='', table: str | None=None, limit: Annotated[int,Field(strict=True,ge=1,le=100)]=20, offset: Annotated[int,Field(strict=True,ge=0,le=10000000)]=0, access_mode: Literal['auto','source','cache']='auto', filters: Annotated[list[ModelFilter],Field(max_length=10,description='AND equality filters using actual configured source field names and string codes; e.g. parent source key plus exact device NAME. Not authorization.')] | None=None) -> CatalogSearchResult:
    """按名称或编码查具体电网、厂站、设备等对象名录，返回准确对象ID；不是指标检索。寻找负荷、功率、温度等业务指标应调用search_bus_directory(kind=metrics)，再查关联表/字段与有界数据；本工具零匹配不证明没有该指标或时序。access_mode默认auto：索引未完整或无匹配时有界直查源；source强制直查，cache仅查缓存。不自动构建全表索引。保留来源、目录完整性和原编码。filters为源字段eq条件的AND；先定位父对象，再用实际关系字段的source_codes和准确设备NAME筛选，不能只靠同名。返回data.objects含object_id/name/table/attributes/source_codes/match_evidence；total是当前条件匹配数，total=1才表示本次唯一。分页仅读offset/next_offset，不传page_index。"""
    raise RuntimeError('Unbound model tool')

async def refresh_bus_catalog(source: str, table: str, max_pages: int=1, page_size: int=100, reset: bool=False) -> BusResult:
    """显式刷新指定源的一张模型表，每次最多8页/每页200条；同page_size续取next_page。失败保留已有索引；reset重新开始，完成后替换旧完整目录。"""
    raise RuntimeError('Unbound model tool')

async def find_bus_organizations(source: str, query: str='', organization_type: Literal['dispatch','grid_company']='dispatch', parent_id: str | None=None, limit: Annotated[int,Field(strict=True,ge=1,le=100)]=20, offset: Annotated[int,Field(strict=True,ge=0,le=10000000)]=0) -> BusResult:
    """从总线构建的本地目录检索调度机构或电网公司，不访问总线。parent_id按原编码查直接下级；索引完整性和更新时间随结果返回。未建索引先显式refresh_bus_catalog。"""
    raise RuntimeError('Unbound organization tool')

async def get_bus_organization(source: str, organization_id: str, organization_type: Literal['dispatch','grid_company']='dispatch', include_parent: bool=True) -> BusResult:
    """按已知机构编码直接调用OrgModel精确读取，最多再回读1个上级机构，不扫描全目录。保留原编码、名称、层级；上级失败不丢弃已读机构。下级检索由find_bus_organizations完成。"""
    raise RuntimeError('Unbound organization tool')

async def query_measurement_history(service: str, method: str, request: MeasurementRequest) -> BusResult:
    """按已发现服务和准确源编码读取单次历史量测；保留源记录与缺口。"""
    raise RuntimeError('Unbound investigation tool')

async def query_measurement_batch(service: str, method: str, request: BatchRequest, max_chunks: int=4, offset: int=0, plan_id: str | None=None) -> BusResult:
    """分片读取量测；续取时保持请求不变并传回 plan_id 与 next_offset。"""
    raise RuntimeError('Unbound investigation tool')

# Investigation tools use a provider-scoped resource, independent of database contexts.
import logging
import anyio
from functools import wraps, partial
from mcp.server.fastmcp.tools import Tool
from data_gateway.contracts import result, gap

async def prepare_measurement_query(service: str, method: str, request: BatchRequest, unit: str | None=None, unit_evidence: str | None=None) -> BusResult:
    """按本地适配器约束验证服务、方法与批量请求并保存查询计划；取数时才验证实时服务。单位必须附明确证据；未知单位留空。"""
    raise RuntimeError("Unbound investigation tool")

async def fetch_measurements(query_ref: str, max_chunks: int=4, dataset_ref: str | None=None) -> BusResult:
    """按查询引用读取有限数量的分片并保存数据集；续取传回 dataset_ref，检查 next_offset 与缺口，不自动重试失败分片。"""
    raise RuntimeError("Unbound investigation tool")

async def read_measurement_result(result_ref: str, offset: Annotated[int,Field(strict=True,ge=0)]=0, limit: Annotated[int,Field(strict=True,ge=1,le=500)]=100) -> BusResult:
    """按引用分页读取已保存的结果；offset 与 limit 控制页，保留来源、质量和缺口。"""
    raise RuntimeError("Unbound investigation tool")

async def align_measurements(dataset_refs: list[str], options: EmptyOptions | None=None) -> BusResult:
    """合并同源同指标同单位、相同时间窗和步长的对象/时间网格，不插值。不能用于拼接前后不同时段，也不能直接对齐负荷与温度等异指标。长时段按检查点任务支持的输入/跨片语义计算，异指标关系需显式核验身份、时间与单位。"""
    raise RuntimeError("Unbound investigation tool")

async def summarize_measurements(dataset_ref: str, options: EmptyOptions | None=None) -> BusResult:
    """按对象统计有效值；保留缺测、质量和可验证的覆盖信息。"""
    raise RuntimeError("Unbound investigation tool")

async def compare_measurements(dataset_ref: str, baseline_ref: str, options: EmptyOptions | None=None) -> BusResult:
    """比较数据集与基线；检查对象、时间、来源、指标和单位口径。"""
    raise RuntimeError("Unbound investigation tool")

async def detect_measurement_events(dataset_ref: str, options: EventOptions | None=None) -> BusResult:
    """options 指定 type（threshold、change、deviation、flatline、missing）、min_points；除 missing 外还须给 threshold。"""
    raise RuntimeError("Unbound investigation tool")

async def find_similar_windows(dataset_ref: str, candidate_ref: str, options: SimilarityOptions | None=None) -> BusResult:
    """options 指定 window_points（至少2），mode 为 absolute 或 shape，top_k 限制返回数量；只匹配完整有效窗口。"""
    raise RuntimeError("Unbound investigation tool")

async def decompose_measurement_change(dataset_ref: str, baseline_ref: str, options: DecomposeOptions | None=None) -> BusResult:
    """options 指定 parent、互不重复的 children、additive=true、disjoint=true 和非空 relationship_evidence；要求确认单位与证据，保留残差。"""
    raise RuntimeError("Unbound investigation tool")

async def assess_measurement_quality(dataset_ref: str, options: EmptyOptions | None=None) -> BusResult:
    """核验数据质量与覆盖；未知采样周期不推导覆盖率，保留缺口。"""
    raise RuntimeError("Unbound investigation tool")

async def select_measurement_results(result_ref: str, options: SelectionOptions | None=None) -> BusResult:
    """options 支持 filters（field、op、value）、sort、descending、top_k；保存筛选结果供分页读取。"""
    raise RuntimeError("Unbound investigation tool")

async def extract_measurement_windows(dataset_ref: str, event_ref: str, before_seconds: int=0, after_seconds: int=0) -> BusResult:
    """根据事件引用截取前后指定秒数的窗口，保留原始时间和质量。"""
    raise RuntimeError("Unbound investigation tool")

async def prepare_measurement_analysis(steps: Annotated[list[AnalysisStep], Field(min_length=1,max_length=20)]) -> BusResult:
    """保存最多20步的受限分析计划；步骤只能调用登记操作，可引用前序结果。"""
    raise RuntimeError("Unbound investigation tool")

async def start_measurement_analysis(plan_ref: str) -> BusResult:
    """从计划创建可续进任务；不会自动在后台运行。"""
    raise RuntimeError("Unbound investigation tool")

async def advance_measurement_analysis(job_ref: str, max_steps: int=1) -> BusResult:
    """显式推进任务，max_steps 限制本次执行步数；读取状态与缺口后再决定是否续进。"""
    raise RuntimeError("Unbound investigation tool")

async def get_measurement_analysis_job(job_ref: str) -> BusResult:
    """读取任务状态、已完成步骤和结果引用。"""
    raise RuntimeError("Unbound investigation tool")

async def cancel_measurement_analysis(job_ref: str) -> BusResult:
    """取消任务并禁止后续步骤执行。"""
    raise RuntimeError("Unbound investigation tool")

async def plan_measurement_exploration(query_refs: list[str], max_requests: int=128) -> BusResult:
    """依据已保存查询引用生成有界探索计划；max_requests 只限制预计业务量测分片调用数。发现与连接开销另计且可能未知；这不是跨客户端全局执行配额。仅规划，不访问源数据。"""
    raise RuntimeError('Unbound investigation tool')

async def read_measurement_exploration_coverage(plan_ref: str, dataset_refs: list[str]) -> BusResult:
    """仅根据显式提供的数据集引用核对计划覆盖和缺口，不检索全部数据集；每个查询只选一个所需数据集（通常选最新累计结果），不要同时传入祖先和分支。已获取不等于有数据或完整覆盖。"""
    raise RuntimeError('Unbound investigation tool')

async def overview_measurements(dataset_ref: str, bucket_seconds: int) -> BusResult:
    """按指定秒数分桶概览已保存量测；保留有效性、缺测及时间口径，检查返回的缺口和来源。"""
    raise RuntimeError('Unbound investigation tool')

async def profile_measurement_patterns(dataset_ref: str, window_points: int, stride: int=1, mode: str='shape', radius: float=0.25, max_candidates: int=128, max_work: int=2000000, max_representatives: int=12) -> BusResult:
    """以指定窗口、步长、距离模式和半径描述有限候选样本的代表性模式；结果不是总体聚类或因果结论。max_candidates、max_work 和 max_representatives 限制计算与输出。"""
    raise RuntimeError('Unbound investigation tool')

async def derive_measurements(dataset_refs: list[str], options: DerivedOptions) -> BusResult:
    """对2至8个同源同单位时序执行sum/difference/ratio；options含operation、object_map（object_id与按输入顺序的inputs）、mapping_evidence。严格对齐，不插值；零分母与缺失保留缺口，返回数据引用。"""
    raise RuntimeError('Unbound investigation tool')

async def aggregate_measurements(dataset_refs: list[str], options: AggregateOptions) -> BusResult:
    """同指标同单位时序按显式分组和固定秒宽时间桶归并统计；默认UTC，options.bucket_origin可给带时区起点以对齐当地午夜，不自动处理日历/DST。options含group_map、mapping_evidence、bucket_seconds，可设max_groups。返回count/sum/mean/min/max和质量；拒绝重复输入，不把样本sum当电量。"""
    raise RuntimeError('Unbound investigation tool')

async def compare_measurement_periods(dataset_ref: str, baseline_ref: str, options: PeriodOptions) -> BusResult:
    """按明确秒偏移比较同源同指标两个周期；options含baseline_offset_seconds、timezone（IANA）。保留双方时间、逐点差值与百分比，零基线百分比未知，不默认插值或日历等价。"""
    raise RuntimeError('Unbound investigation tool')

async def prepare_measurement_aggregation(options: AggregateOptions, dataset_refs: list[str] | None=None, max_total_rows: int=1000000, query_refs: list[str] | None=None, max_source_requests: int=128) -> BusResult:
    """准备有界检查点聚合：dataset_refs（已保存制品）与query_refs（准确查询）二选一；最多128分片、100万行，options同aggregate_measurements。query_refs分支须明确单位、规则分钟时序且窗口不重叠；max_source_requests限制业务源请求，发现开销另计。start/advance/get/cancel显式推进；逐片取源后本地聚合，不拼全量大表，不下推源扫描。已保存页只重算本地；失败或取源结果不确定时停止，不自动重试。"""
    raise RuntimeError('Unbound investigation tool')

async def calculate_measurement_features(dataset_refs: list[str], options: FeatureOptions) -> BusResult:
    """对最多5万行已存时序计算时间特征。options.mode：ramp须rate_period_seconds=1/60/3600，只对相邻有效点算后向差分，输出有速率单位/新指标标识的时序，可继续接事件或滚动；rolling须window_seconds（整采样槽，全有效窗口才返回均值/极值/总体标准差）；duration须operator/threshold及sample_semantics=left_hold，缺测打断且标记删失；integral须method=left_hold或trapezoid，仅已知功率单位可积分为电量，不跨缺口或补零。返回可分页的制品引用。"""
    raise RuntimeError('Unbound investigation tool')

async def prepare_measurement_features(dataset_refs: list[str], options: FeatureOptions, max_total_rows: int=1000000) -> BusResult:
    """为最多128个不重叠已存时序制品准备时间特征检查点任务，options同calculate_measurement_features，最多100万行。沿用start/advance/get/cancel，跨片延续爬坡/滚动/事件/积分状态；结果按页保存，outputs.features为页索引、outputs.summary为对象摘要，不拼全量原始数据，不重新取源。"""
    raise RuntimeError('Unbound investigation tool')

QUERY_NAMES={'convert_bus_records_to_measurements','prepare_bus_query','execute_bus_query','prepare_bus_readonly_sql','execute_bus_readonly_sql'}
TEST_SOURCE_NAMES={'query_measurement_history', 'query_measurement_batch', 'discover_measurement_services', 'prepare_measurement_query', 'plan_measurement_exploration', 'fetch_measurements', 'read_measurement_exploration_coverage'}
PRODUCTION_NAMES={'discover_production_measurement_samples','discover_production_measurement_keys','discover_production_measurements','prepare_production_measurement_query','fetch_production_measurements','plan_production_measurement_exploration','read_production_measurement_coverage'}
MODEL_NAMES = {'refresh_bus_directory','search_bus_directory','find_bus_organizations','get_bus_organization','discover_bus_models','query_bus_model_records','search_bus_catalog','refresh_bus_catalog'}
INVESTIGATION_NAMES = sorted(MODEL_NAMES | PRODUCTION_NAMES | QUERY_NAMES) + ['calculate_measurement_features','prepare_measurement_features','prepare_measurement_aggregation','derive_measurements','aggregate_measurements','compare_measurement_periods','discover_measurement_services', 'query_measurement_history', 'query_measurement_batch', 'prepare_measurement_query', 'fetch_measurements', 'read_measurement_result', 'align_measurements', 'summarize_measurements', 'compare_measurements', 'detect_measurement_events', 'find_similar_windows', 'decompose_measurement_change', 'assess_measurement_quality', 'select_measurement_results', 'extract_measurement_windows', 'prepare_measurement_analysis', 'start_measurement_analysis', 'advance_measurement_analysis', 'get_measurement_analysis_job', 'cancel_measurement_analysis', 'plan_measurement_exploration', 'read_measurement_exploration_coverage', 'overview_measurements', 'profile_measurement_patterns']

def annotations_for(name):
    return ToolAnnotations(readOnlyHint=True, destructiveHint=False,
        idempotentHint=name in {'discover_production_measurements','search_bus_directory','find_bus_organizations','get_bus_organization','discover_bus_models','query_bus_model_records','search_bus_catalog','discover_measurement_services', 'query_measurement_history',
                                'query_measurement_batch', 'read_measurement_result',
                                'get_measurement_analysis_job','read_production_measurement_coverage'}, openWorldHint=False)


def make_tool(function, name):
    tool = Tool.from_function(function, annotations=annotations_for(name))
    tool.fn_metadata.arg_model.model_config['extra'] = 'forbid'
    tool.fn_metadata.arg_model.model_rebuild(force=True)
    tool.parameters = tool.fn_metadata.arg_model.model_json_schema()
    return tool


def load(gateway, contract):
    from epri_service_bus.investigation import Investigation
    provider_id = contract.get('metadata', {}).get('provider_id', 'epri-service-bus')
    if hasattr(gateway, 'resource'):
        service = gateway.resource(provider_id, lambda: Investigation(gateway, provider_id=provider_id))
    else:  # Legacy in-process Gateway does not expose the instance resource API.
        resources = getattr(gateway, '_bus_investigations', None)
        if resources is None:
            resources = gateway._bus_investigations = {}
        if provider_id not in resources:
            resources[provider_id] = Investigation(gateway, provider_id=provider_id)
        service = resources[provider_id]
    enabled = gateway.catalog.settings.measurement.mode != 'disabled'
    model_config = gateway.catalog.settings.service_bus_models
    model_valid = bool(model_config)
    if model_valid:
        from .model_sources import ModelSources
        try:
            ModelSources(model_config, gateway.catalog.root/'runtime/bus-model-catalog')
        except (ValueError,TypeError,KeyError):
            model_valid = False
    model_online = model_valid and any(c.get('enabled',True) and c.get('tables') for c in model_config.values())
    directory_online=model_valid and any(c.get('enabled',True) for c in model_config.values())
    from .organizations import TABLES as organization_tables
    def has_organizations(config):
        return any(name in organization_tables_names and entry['service'].endswith('.OrgModel') for name,entry in config.get('tables',{}).items())
    organization_tables_names={entry[0] for entry in organization_tables.values()}
    organizations_valid=model_valid and any(has_organizations(c) for c in model_config.values())
    organizations_online=organizations_valid and any(c.get('enabled',True) and has_organizations(c) for c in model_config.values())
    production_valid=False
    if model_valid and gateway.catalog.settings.service_bus_measurements:
        try:
            from .production_measurements import ProductionMeasurements
            ProductionMeasurements(service.models,gateway.catalog.settings.service_bus_measurements,service.store)
            production_valid=True
        except (ValueError,TypeError,KeyError):pass
    production_online=production_valid and any(model_config[r['source_id']].get('enabled',True) for r in gateway.catalog.settings.service_bus_measurements.values())
    query_valid=False
    if model_valid and gateway.catalog.settings.service_bus_queries:
        try:
            service.queries
            query_valid=any(p.get('enabled',True) for p in gateway.catalog.settings.service_bus_queries.values())
        except (ValueError,TypeError,KeyError):pass
    query_online=query_valid and any(model_config[source].get('enabled',True) and p.get('enabled',True) for source,p in gateway.catalog.settings.service_bus_queries.items())
    bindings = {}
    for item in contract['tools']:
        target = item['execution']['target']
        name = target.rsplit(':', 1)[-1]
        if name not in INVESTIGATION_NAMES:
            continue
        function = globals()[name]
        def bind(fn, operation):
            @wraps(fn)
            async def invoke(**kwargs):
                kwargs = plain(kwargs)
                try:
                    response = await anyio.to_thread.run_sync(partial(getattr(service, operation), **kwargs))
                    from .response_guidance import attach
                    return Result.model_validate(attach(operation,kwargs,response)).model_dump(mode='json')
                except (ValueError, KeyError, TypeError) as exc:
                    from .failure_guidance import failure
                    return failure(operation,exc,kwargs,stage='adapter_validation')
                except Exception:
                    logging.getLogger('data_gateway').exception('Investigation tool failed: %s', operation)
                    from .failure_guidance import failure
                    from data_gateway.source_errors import SourceError
                    return failure(operation,SourceError('internal_error','Internal adapter failure; retain provenance.request_id for diagnostics'),kwargs,stage='adapter_internal')
            return invoke
        tool = make_tool(bind(function, name), name)
        configured = (model_valid if name in {'discover_bus_models','search_bus_catalog','search_bus_directory'} else model_online) if name in MODEL_NAMES else enabled
        if production_valid and name not in MODEL_NAMES | PRODUCTION_NAMES | QUERY_NAMES | {'discover_measurement_services','query_measurement_history','query_measurement_batch','prepare_measurement_query','fetch_measurements','plan_measurement_exploration','read_measurement_exploration_coverage'}:configured=True
        if name in QUERY_NAMES:configured=query_valid if name.startswith('prepare') else query_online
        if name == 'read_measurement_result' and query_valid: configured = True
        if name=='convert_bus_records_to_measurements':configured=model_valid
        if name in PRODUCTION_NAMES:configured=production_online if name in {'fetch_production_measurements','discover_production_measurement_keys','discover_production_measurement_samples'} else production_valid
        if name=='refresh_bus_directory':configured=directory_online
        if name=='find_bus_organizations':configured=organizations_valid
        if name=='get_bus_organization':configured=organizations_online
        tool.meta = {**(tool.meta or {}), 'data-gateway/target': target, 'data-gateway/availability': {'status': 'configured' if configured else 'not_configured', 'live_data_verified': False}}
        if name in TEST_SOURCE_NAMES and not enabled:
            tool.meta['data-gateway/availability'].update(inactive=True,reason='test_source_disabled',source_environment='test')
        bindings[target] = tool
    return bindings
