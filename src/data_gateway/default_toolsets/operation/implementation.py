"""运行量测数据工具实现。"""
from ..shared import (ANNOTATIONS, CacheMode, Result, StatisticName, StatisticsResolution, bind_implementations, current_context, tool_definition)

@tool_definition(annotations=ANNOTATIONS)
async def align_object_metrics(queries: list[dict], bin_seconds: int, start_time: str | None=None, end_time: str | None=None) -> Result:
    """把最多5项{metric_ref,source_id}量测放到共同时间桶，最多24小时/2000桶；桶宽必须为各原生周期的整数倍，起点对齐原生采样，窗口为整桶。各指标分别返回均值/最小/最大及覆盖、重复、冲突；不插值、不跨源补值，不计算电量或跨对象合计。开始和结束时间可省略：开始取当前已登记来源的最早记录，结束取调用时当前时间；不自动缩短为近期窗口，现有扫描、时长和输出预算仍适用。结果provenance.effective_time_bounds返回实际使用范围。missing_points 只计未观测位置，详见 usage.sample_quality。分段合并须固定来源顺序和 source_revision。共同完整桶索引加此前各段 total_bins 之和，包含不完整桶。详见 usage.split_alignment。"""
    context = current_context()
    return await context.execute('align_object_metrics', queries=queries, start_time=start_time, end_time=end_time, bin_seconds=bin_seconds)

@tool_definition(annotations=ANNOTATIONS)
async def discover_metric_sources(metric_ref: dict, start_time: str | None=None, end_time: str | None=None) -> Result:
    """按发现的指标引用和带时区的左闭右开时间窗，扫描实际数据来源，返回源编号、非空样本数、首末时间和缺失年表。最多10万样本、30秒，超限请缩短窗口；逐来源返回预期点、有效/缺测/空值/重复/冲突、覆盖率和最长无效段，不跨来源凑覆盖。随后显式选择source_id调用query_object_series。开始和结束时间可省略：开始取当前已登记来源的最早记录，结束取调用时当前时间；不自动缩短为近期窗口，现有扫描、时长和输出预算仍适用。结果provenance.effective_time_bounds返回实际使用范围。missing_points 只计未观测位置，详见 usage.sample_quality。核对 data.source_revision 与 metric_ref.revision。遇到 source_changed 或 metric_revision_changed 时重新调用 list_object_metrics，核对单位和采样后重查整个范围。"""
    context = current_context()
    return await context.execute('discover_metric_sources', metric_ref=metric_ref, start_time=start_time, end_time=end_time)

@tool_definition(annotations=ANNOTATIONS)
async def get_metric_availability(metric_ref: dict, start_year: int, end_year: int, source_id: str | None=None) -> Result:
    """按指标查1..10年各来源记录数与首末时间。缺表或未连接返回partial、scan_complete=false，无匹配行返回no_matching_records。record_span_slots含首末端点。minimum_missing_record_slots 仅计首末之间。calendar_year_bounds 按本地年列出 record_slots 全年位置数、leading_missing_slots 年初缺口、trailing_missing_slots 年末缺口、minimum_missing_slots 全年缺口下界。端点未知、未对齐或越年时为 null。零下界不证明连续或有效。宽表按桶计，样本用discover_metric_sources核对。每年最多100来源，共60秒。按对象和测点过滤，时间列前导索引可能导致年表扫描。核对 data.source_revision 与 metric_ref.revision。遇到 source_changed 或 metric_revision_changed 时重新调用 list_object_metrics，核对单位和采样后重查整个范围。"""
    context = current_context()
    return await context.execute('get_metric_availability', metric_ref=metric_ref, start_year=start_year, end_year=end_year, source_id=source_id)

@tool_definition(annotations=ANNOTATIONS)
async def get_metric_coverage_report(queries: list[dict], start_time: str | None=None, end_time: str | None=None, cache_mode: CacheMode='use') -> Result:
    """批量逐日覆盖报告，queries每项{metric_ref:已发现引用}。最多10指标/31日/64指标日，按上海时区切日，逐来源保留缺测/重复/冲突；单项失败仍返回其它结果。按快照和请求指纹缓存300秒，仅索引请求窗口。开始和结束时间可省略：开始取当前已登记来源的最早记录，结束取调用时当前时间；不自动缩短为近期窗口，现有扫描、时长和输出预算仍适用。结果provenance.effective_time_bounds返回实际使用范围。按来源版本、指标和起止时间核对日报与索引的 observation_ref。重新扫描生成新标识，缓存命中沿用原标识。标识不同或缺失时保留原回执，不拼接。index_ref 只锁定索引分页。cache_written 和 index_written 仅表示本次写入。cache_storage 为 memory 时仅进程内缓存，已配置索引仍独立读写。旧观测不覆盖新观测，保留原回执。"""
    context = current_context()
    return await context.execute('get_metric_coverage_report', queries=queries, start_time=start_time, end_time=end_time, cache_mode=cache_mode)

@tool_definition(annotations=ANNOTATIONS)
async def list_metric_coverage_index(metric_ref: dict | None=None, limit: int=20, offset: int=0, expected_index_ref: str | None=None) -> Result:
    """查当前版本历史覆盖，可选metric_ref。首页保留index_ref，续页保持筛选并传expected_index_ref和next_offset。coverage_index_changed时从首页重读，metric_revision_changed时重新发现指标。最多保留10000个窗口或50MB。实时复验用get_metric_coverage_report的refresh。按来源版本、指标和起止时间核对日报与索引的 observation_ref。重新扫描生成新标识，缓存命中沿用原标识。标识不同或缺失时保留原回执，不拼接。index_ref 只锁定索引分页。coverage_index_unavailable恢复后原参数重试该页，coverage_index_invalid需修复索引，coverage_index_not_configured需配置。均不代表无数据。"""
    context = current_context()
    return await context.execute('list_metric_coverage_index', metric_ref=metric_ref, limit=limit, offset=offset, expected_index_ref=expected_index_ref)

@tool_definition(annotations=ANNOTATIONS)
async def list_object_metrics(object_ref: dict[str, str], limit: int=50, offset: int=0, measurement_id: str | None=None, query: str='', expected_definition_revision: str | None=None) -> Result:
    """用业务对象引用发现指标含义、源单位及可查询粒度，返回metric_ref和下一步调用方式，无需表名。作废或未适配指标不发布可查询引用；映射可调用不表示窗口有数。返回next_offset用于分页；query按指标名称/定义/编码字面子串搜索，measurement_id用于准确编码筛选。续页保持对象和筛选条件，传入 next_offset 作为 offset、首页 data.definition_revision 作为 expected_definition_revision。遇到 metric_revision_changed 或 source_changed 时丢弃已读分页，从首页重新发现指标。"""
    context = current_context()
    return await context.execute('list_object_metrics', object_ref=object_ref, limit=limit, offset=offset, measurement_id=measurement_id, query=query, expected_definition_revision=expected_definition_revision)

@tool_definition(annotations=ANNOTATIONS)
async def query_database_series(mapping: str, object_id: str, measurement_id: str, start_time: str | None=None, end_time: str | None=None, source_id: str | None=None, statistics: list[StatisticName] | None=None, resolution: StatisticsResolution='period', threshold: float | None=None, cache_mode: CacheMode='use') -> Result:
    """按 discover_data_inventory 映射和准确源键查达梦或 SQLite，无需 data_ref。不猜对象或单位，不补零。statistics 为空返回原始秒/分钟采样，不读写缓存。统计可复用月缓存。多来源未选 source_id 返回 ambiguous_data_source。用 list_object_metrics 后的 discover_metric_sources 或 get_metric_availability 选择。带时区的 [start,end) 默认从最早记录至调用时，不缩窗，仍受预算限制。实际范围见 provenance.effective_time_bounds。missing_points 计有效点缺口，分桶与缺测见 usage.sample_quality。min/max 按 float64 比较，并列取最早时刻。above_count/above_days 只计严格大于 threshold 的样本或日期。精确复核须按来源读原始 source_value。分段 above_days 不能直接相加，按北京时间日期去重。"""
    context = current_context()
    return await context.execute('query_database_series', mapping=mapping, object_id=object_id, measurement_id=measurement_id, start_time=start_time, end_time=end_time, source_id=source_id, statistics=statistics, resolution=resolution, threshold=threshold, cache_mode=cache_mode)

@tool_definition(annotations=ANNOTATIONS)
async def query_object_series(metric_ref: dict, start_time: str | None=None, end_time: str | None=None, source_id: str | None=None, statistics: list[StatisticName] | None=None, resolution: StatisticsResolution='period', threshold: float | None=None, cache_mode: CacheMode='use') -> Result:
    """用list_object_metrics返回的metric_ref查询原生时序；statistics非空时复用通用统计。时间带时区且左闭右开。引用版本变化需重新发现，多来源要求显式选择，不猜单位、不补零、不跨区域自动加总。开始和结束时间可省略：开始取当前已登记来源的最早记录，结束取调用时当前时间；不自动缩短为近期窗口，现有扫描、时长和输出预算仍适用。结果provenance.effective_time_bounds返回实际使用范围。missing_points 计有效点缺口，分桶与缺测见 usage.sample_quality。min/max 按 float64 比较，并列取最早时刻。above_count/above_days 只计严格大于 threshold 的样本或日期。精确复核须按来源读原始 source_value。分段 above_days 不能直接相加，按北京时间日期去重。"""
    context = current_context()
    return await context.execute('query_object_series', metric_ref=metric_ref, start_time=start_time, end_time=end_time, source_id=source_id, statistics=statistics, resolution=resolution, threshold=threshold, cache_mode=cache_mode)

def load(gateway, contract):
    return bind_implementations(gateway, [align_object_metrics, discover_metric_sources, get_metric_availability, get_metric_coverage_report, list_metric_coverage_index, list_object_metrics, query_database_series, query_object_series], contract)
