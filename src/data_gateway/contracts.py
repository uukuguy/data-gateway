"""Configuration and common result contracts. All query intervals are [start, end)."""
from datetime import datetime, timedelta, timezone
import re
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

CHINA = timezone(timedelta(hours=8))


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class MeasurementConfig(StrictModel):
    source_environment: Literal['test', 'production', 'unknown'] = 'unknown'
    mode: Literal['disabled', 'dubbo_diagnostic'] = 'disabled'
    host: str = '192.168.40.232'
    port: int = Field(default=2030, ge=1, le=65535)
    group: str = 'sh.BDP.epria.v2.ConMeasureHis'
    timeout_seconds: float = Field(default=20, gt=0, le=120)
    discovery_manifest: str | None = Field(default=None, min_length=1)
    max_response_bytes: int = Field(default=8 * 1024 * 1024, gt=0)


class Limits(StrictModel):
    max_output_points: int = Field(default=5000, ge=1)
    max_scan_points: int = Field(default=6_000_000, ge=1)
    chunk_days: int = Field(default=7, ge=1, le=31)
    max_query_seconds: float = Field(default=120, gt=0)
    cache_ttl_seconds: float | None = Field(default=365 * 24 * 3600, ge=0)
    cache_path: str | None = '.cache/statistics.sqlite3'
    cache_max_bytes: int = Field(default=16 * 1024 * 1024, ge=1)
    max_batch_queries: int = Field(default=32, ge=1, le=128)
    cache_entries: int = Field(default=64, ge=0)
    max_local_bytes: int = Field(default=16 * 1024 * 1024, gt=0)


class Dataset(StrictModel):
    id: str = Field(min_length=1)
    template_ref: str | None = None
    metadata_source: str | None = None
    data_revision: str | None = None
    kind: Literal['timeseries', 'records', 'snapshot', 'documents'] = 'timeseries'
    object_name: str = Field(min_length=1)
    indicator: str = Field(min_length=1)
    definition: str = ''
    aliases: list[str] = Field(default_factory=list)
    unit: str | None = None
    value_kind: Literal['power', 'energy', 'temperature', 'capacity', 'other'] = 'other'
    semantics_confirmed: bool = False
    backend: Literal['unavailable', 'measurement', 'local', 'database'] = 'unavailable'
    origin: Literal['source', 'synthetic', 'recorded_sample'] = 'source'
    path: str | None = None
    database_mapping: str | None = None
    sample_seconds: int | None = Field(default=None, ge=1, le=86400)
    record_type: str | None = None
    step_minutes: int = Field(default=1, ge=1, le=1440)
    interval_minutes: Literal[1, 5, 15, 60] = 1
    service_group: str | None = None
    service: str = 'dcloud.bigdata.measure.ConMeasureHis'
    method: str = 'PwrgridConMeasure'
    object_id: str | None = None
    station_id: str | None = None
    measurement_id: str | None = None
    source_id: str | None = None
    data_type: Literal[0, 1, 2, 9, 10, 11] = 0
    available_start: str | None = None
    available_end: str | None = None

    @model_validator(mode='after')
    def consistent(self):
        if self.backend == 'local' and not self.path:
            raise ValueError('local dataset requires path')
        if self.backend == 'database' and (self.kind != 'timeseries' or not self.database_mapping or not self.object_id or not self.measurement_id):
            raise ValueError('Database dataset requires mapping and exact source identifiers')
        if self.backend == 'measurement':
            if self.kind != 'timeseries' or not self.object_id or not self.measurement_id:
                raise ValueError('measurement dataset requires object and measurement IDs')
            if self.service == 'dcloud.bigdata.measure.DevMeasureHis' and self.method in {'AclineDevMeasure', 'DclineDevMeasure'} and self.station_id:
                raise ValueError('Line measurements use line-end/segment ID without station_id')
            if self.step_minutes % self.interval_minutes:
                raise ValueError('step must be a multiple of source interval')
        if self.kind == 'records' and not self.record_type:
            raise ValueError('record dataset requires record_type')
        if self.available_start:
            parse_time(self.available_start)
        if self.available_end:
            parse_time(self.available_end)
        if self.available_start and self.available_end:
            validate_window(self.available_start, self.available_end)
        return self


class SourceMetadataConfig(StrictModel):
    directory: str
    encoding: str = 'utf-8-sig'
    dialect: Literal['standard', 'sql_export'] = 'standard'
    max_file_bytes: int = Field(default=64*1024*1024, ge=1)
    max_rows: int = Field(default=100000, ge=1)


class DatabaseConfig(StrictModel):
    driver: Literal['sqlite', 'dameng']
    origin: Literal['source', 'recorded_sample', 'synthetic'] = 'source'
    source_id: str = Field(min_length=1)
    schemas: list[str] = Field(default_factory=list, max_length=64)
    snapshot_id: str | None = None
    data_path: str | None = None
    metadata_path: str | None = None
    credentials_file: str | None = None
    jdbc_jar: str | None = None
    timeout_seconds: float = Field(default=20, gt=0, le=120)
    max_rows: int = Field(default=1000, ge=1, le=5000)

    @model_validator(mode='after')
    def configured_driver(self):
        if self.driver == 'sqlite' and not (self.data_path or self.metadata_path):
            raise ValueError('SQLite requires data_path or metadata_path')
        if self.driver == 'dameng' and (not self.credentials_file or not self.schemas):
            raise ValueError('Dameng requires credentials_file and explicit schemas')
        return self


class DatabaseSeriesMapping(StrictModel):
    id: str = Field(min_length=1)
    table_pattern: str = Field(min_length=1)
    object_table: str | None = None
    object_type: str | None = None
    object_column: str = 'ID'
    measurement_column: str = 'MEAS_TYPE'
    source_column: str | None = 'DATASOURCE_ID'
    time_column: str = 'CREATE_TIME'
    value_columns: list[str] = Field(default_factory=list, max_length=1440)
    value_column: str | None = None
    sample_seconds: int = Field(default=60, ge=1, le=86400)
    bucket_seconds: int = Field(default=3600, ge=1, le=86400)
    timezone: Literal['Asia/Shanghai', 'UTC'] = 'Asia/Shanghai'

    @model_validator(mode='after')
    def verified_layout(self):
        import string
        if bool(self.value_columns) == bool(self.value_column):
            raise ValueError('Choose value_column or value_columns')
        if self.value_columns and (len(set(self.value_columns)) != len(self.value_columns) or len(self.value_columns)*self.sample_seconds != self.bucket_seconds):
            raise ValueError('Wide values must exactly cover the declared bucket')
        if 86400 % self.bucket_seconds:
            raise ValueError('Bucket must divide a source-local day')
        for literal, field, spec, conversion in string.Formatter().parse(self.table_pattern):
            if field is not None and (field != 'year' or spec or conversion):
                raise ValueError('Table pattern only supports {year}')
        return self


class NetworkModelConfig(StrictModel):
    cache_path: str = Field(min_length=1)
    rules_path: str = Field(min_length=1)
    schema_name: str = 'SG_DATACENTER'
    scope_catalog_path: str | None = None
    max_cache_bytes: int = Field(default=2_000_000_000, ge=1000000)
    ttl_seconds: int = Field(default=604800, ge=60)
    max_source_rows: int = Field(default=500000, ge=100, le=2000000)
    max_build_seconds: int = Field(default=600, ge=10, le=3600)
    cache_dataset_id: str | None = Field(default=None, min_length=1)
    source_cache_max_bytes: int = Field(default=512_000_000, ge=1000000)


class ToolSelection(StrictModel):
    toolsets: dict[str, StrictBool] = Field(default_factory=dict)
    tools: dict[str, StrictBool] = Field(default_factory=dict)


class ExternalMCPProvider(StrictModel):
    """One reviewed native MCP. The adapter module holds the schema fingerprint."""
    provider_id: str = Field(min_length=1, max_length=128)
    label: str = Field(min_length=1)
    endpoint: str = Field(min_length=1)
    headers_env: dict[str, str] = Field(default_factory=dict)
    timeout_seconds: float = Field(default=30, gt=0, le=120)
    source_id: str | None = Field(default=None, min_length=1)
    adapter: str = Field(min_length=1)
    origin: Literal['source', 'synthetic'] = 'source'

    @model_validator(mode='after')
    def explicit_adapter(self):
        if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', self.provider_id):
            raise ValueError('External MCP provider id is invalid')
        module, separator, name = self.adapter.partition(':')
        if not separator or not module or not name or name.startswith('_') or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.]*', module):
            raise ValueError('external_mcp adapter must be module:function')
        from .connection_secrets import validate_credential_variable
        for header, variable in self.headers_env.items():
            if not re.fullmatch(r'[A-Za-z0-9-]{1,64}', header):
                raise ValueError('external_mcp credential must name a header and an environment variable')
            validate_credential_variable(variable)
        return self


from .default_installation import sources as default_toolset_sources, includes_defaults


class Settings(StrictModel):
    toolset_sources: list[str] = Field(default_factory=default_toolset_sources)
    data_environment: str | None = None
    tool_connections: dict[str, dict[str, Any]] = Field(default_factory=dict)
    external_mcp: list[ExternalMCPProvider] = Field(default_factory=list)
    tool_selection: ToolSelection = Field(default_factory=ToolSelection)
    network_models: NetworkModelConfig | None = None
    data_backend: Literal['service_bus', 'database'] = 'service_bus'
    database: DatabaseConfig | None = None
    metadata_database: DatabaseConfig | None = None
    database_series: list[DatabaseSeriesMapping] = Field(default_factory=list)
    source_metadata: SourceMetadataConfig | None = None
    measurement: MeasurementConfig = Field(default_factory=MeasurementConfig)
    service_bus_queries: dict[str, dict[str, Any]] = Field(default_factory=dict, description="总线只读查询的生产源与运行预算配置；不设置表级访问名单，支持源端及有界网关制品计算。")
    service_bus_measurements: dict[str, dict[str, Any]] = Field(default_factory=dict, description="独立生产量测访问映射；不替换研发测试量测连接。")
    service_bus_models: dict[str, dict[str, Any]] = Field(default_factory=dict, description="独立模型服务源配置，由bus provider验证；不替换量测连接。")
    limits: Limits = Field(default_factory=Limits)
    datasets: list[Dataset] = Field(default_factory=list)

    @model_validator(mode='after')
    def unique_ids(self):
        # Existing installation defaults; explicitly empty/custom sources stay independent.
        if includes_defaults(self.toolset_sources):
            origins = [source.origin for source in (self.database, self.metadata_database) if source is not None]
            origins += [dataset.origin for dataset in self.datasets if dataset.backend != 'unavailable']
            synthetic = 'synthetic' in origins
            if synthetic and any(origin != 'synthetic' for origin in origins):
                raise ValueError('Synthetic and historical data cannot share a data environment')
            if self.data_environment is None:
                self.data_environment = 'synthetic' if synthetic else 'historical'
            if (synthetic and self.data_environment == 'historical') or (origins and not synthetic and self.data_environment == 'synthetic'):
                raise ValueError('Data origin conflicts with the selected data environment')
        if self.network_models is not None and self.data_backend != 'database':
            raise ValueError('Model builds require a database backend')
        if self.data_backend == 'database' and self.database is None:
            raise ValueError('Database backend requires database configuration')
        mappings = {m.id for m in self.database_series}
        if len(mappings) != len(self.database_series):
            raise ValueError('Duplicate database mapping')
        for dataset in self.datasets:
            if dataset.backend == 'database':
                if self.data_backend != 'database' or dataset.database_mapping not in mappings:
                    raise ValueError('Database dataset requires an enabled, declared mapping')
                mapping = next(m for m in self.database_series if m.id == dataset.database_mapping)
                if dataset.sample_seconds is not None and dataset.sample_seconds != mapping.sample_seconds:
                    raise ValueError('Dataset sample grain must match its database mapping')
        ids = [d.id for d in self.datasets]
        if len(ids) != len(set(ids)):
            raise ValueError('duplicate data_ref')
        providers = [item.provider_id for item in self.external_mcp]
        if len(providers) != len(set(providers)):
            raise ValueError('Duplicate external MCP provider')
        return self


StatisticName = Literal['min', 'max', 'mean', 'sum', 'count', 'above_count', 'above_days']
StatisticsResolution = Literal['period', 'hour', 'day', 'month']
CacheMode = Literal['use', 'refresh', 'bypass']


class StatisticsQuery(StrictModel):
    data_ref: str = Field(min_length=1)
    start_time: str
    end_time: str
    statistics: list[StatisticName] = Field(default_factory=lambda: ['max', 'min', 'mean', 'count'], min_length=1)
    resolution: StatisticsResolution = 'period'
    threshold: float | None = None

    @model_validator(mode='after')
    def valid_window_and_threshold(self):
        validate_window(self.start_time, self.end_time)
        if any(s.startswith('above_') for s in self.statistics) and self.threshold is None:
            raise ValueError('threshold is required for above_count/above_days')
        return self


class Gap(StrictModel):
    reason: str
    message: str
    data_ref: str | None = None
    scope: dict[str, Any] = Field(default_factory=dict)


class Result(StrictModel):
    status: Literal['ok', 'partial', 'unavailable', 'error']
    data: Any = None
    gaps: list[Gap] = Field(default_factory=list)
    provenance: dict[str, Any] = Field(default_factory=dict)
    calculation: dict[str, Any] | None = None


def parse_time(value: str | datetime) -> datetime:
    result = datetime.fromisoformat(value.replace('Z', '+00:00')) if isinstance(value, str) else value
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError('time must include timezone, e.g. +08:00')
    return result.astimezone(CHINA)


def validate_window(start, end):
    start, end = parse_time(start), parse_time(end)
    if start >= end:
        raise ValueError('start_time must be earlier than end_time')
    return start, end


def result(status, data=None, gaps=None, provenance=None, calculation=None):
    from .diagnostics import current_trace
    trace = {**current_trace(), 'request_id': current_trace().get('request_id') or str(uuid4()), 'queried_at': datetime.now(CHINA).isoformat(), **(provenance or {})}
    return Result(status=status, data=data, gaps=gaps or [], provenance=trace, calculation=calculation).model_dump(mode='json')


def gap(reason, message, data_ref=None, **scope):
    return Gap(reason=reason, message=message, data_ref=data_ref, scope=scope).model_dump()


def subquery_gaps(response, data_ref, query_index):
    """Copy an error or unavailable child onto the outer gap list.

    A partial child keeps the query_partial summary. Coverage warnings stay inside the child.
    """
    status = response.get('status') if isinstance(response, dict) else None
    if status == 'ok':
        return []
    summary = gap('query_' + str(status), 'See this subquery result for details', data_ref, query_index=query_index)
    if status not in {'error', 'unavailable'}:
        return [summary]
    children = [item for item in (response.get('gaps') or []) if isinstance(item, dict)]
    if not children:
        return [summary]
    copied = []
    for child in children:
        scope = {key: value for key, value in dict(child.get('scope') or {}).items() if key not in {'reason', 'message', 'data_ref'}}
        scope['query_index'] = query_index
        copied.append(gap(child.get('reason') or ('query_' + status),
                          child.get('message') or 'See this subquery result for details',
                          child.get('data_ref') if child.get('data_ref') is not None else data_ref,
                          **scope))
    return copied


class ArgumentRejection(ValueError):
    """A call was rejected before execution. scope is returned on the existing gap."""

    def __init__(self, message, *, path, value=None, executed=False, correctable=None, legal_value_source=None, suggestion=None, example=None, next_action=None):
        super().__init__(message)
        self.scope = {'path': path, 'executed': executed}
        for key, item in (('value', value), ('correctable', correctable), ('legal_value_source', legal_value_source), ('suggestion', suggestion), ('example', example), ('next_action', next_action)):
            if item is not None:
                self.scope[key] = item


def edit_distance_at_most(left, right, limit):
    if abs(len(left) - len(right)) > limit:
        return False
    previous = list(range(len(right) + 1))
    for character in left:
        current = [previous[0] + 1]
        best = current[0]
        for index, other in enumerate(right, 1):
            cost = 0 if character == other else 1
            current.append(min(previous[index] + 1, current[-1] + 1, previous[index - 1] + cost))
            best = min(best, current[-1])
        if best > limit:
            return False
        previous = current
    return previous[-1] <= limit


def close_names(requested, names):
    """Published spellings that differ only by case, or by an edit distance of 1.

    The list keeps every match. It does not choose one.
    """
    if not isinstance(requested, str) or not requested:
        return []
    folded = requested.casefold()
    published = [name for name in names if isinstance(name, str)]
    case_match = [name for name in published if name != requested and name.casefold() == folded]
    if case_match:
        return case_match
    return [name for name in published if name.casefold() != folded and edit_distance_at_most(folded, name.casefold(), 1)]


def unique_near_name(requested, names):
    """Return one exact published spelling. Never choose among several candidates."""
    found = close_names(requested, names)
    return found[0] if len(found) == 1 else None


def unique_table_ref(requested, tables):
    """Return one schema.table. Never choose among several candidates.

    tables is an iterable of (key, name). A matching bare name is returned as its key.
    """
    if not isinstance(requested, str) or not requested:
        return None
    pairs = [(key, name) for key, name in tables if isinstance(key, str) and isinstance(name, str)]
    by_key = unique_near_name(requested, [key for key, _name in pairs])
    if by_key:
        return by_key
    grouped = {}
    for key, name in pairs:
        grouped.setdefault(name, []).append(key)
    unique = {name: keys[0] for name, keys in grouped.items() if len(keys) == 1}
    bare = unique_near_name(requested, list(unique))
    if bare:
        return unique[bare]
    if requested.count('.') != 1:
        return None
    tail = requested.split('.', 1)[1]
    exact = [unique[name] for name in unique if name.casefold() == tail.casefold()]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        return None
    near = unique_near_name(tail, list(unique))
    return unique[near] if near else None
