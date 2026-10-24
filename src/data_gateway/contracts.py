"""Configuration and common result contracts. All query intervals are [start, end)."""
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

CHINA = timezone(timedelta(hours=8))


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class MeasurementConfig(StrictModel):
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


class Settings(StrictModel):
    data_backend: Literal['service_bus', 'database'] = 'service_bus'
    database: DatabaseConfig | None = None
    metadata_database: DatabaseConfig | None = None
    database_series: list[DatabaseSeriesMapping] = Field(default_factory=list)
    source_metadata: SourceMetadataConfig | None = None
    measurement: MeasurementConfig = Field(default_factory=MeasurementConfig)
    limits: Limits = Field(default_factory=Limits)
    datasets: list[Dataset] = Field(default_factory=list)

    @model_validator(mode='after')
    def unique_ids(self):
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
    trace = {'request_id': str(uuid4()), 'queried_at': datetime.now(CHINA).isoformat(), **(provenance or {})}
    return Result(status=status, data=data, gaps=gaps or [], provenance=trace, calculation=calculation).model_dump(mode='json')


def gap(reason, message, data_ref=None, **scope):
    return Gap(reason=reason, message=message, data_ref=data_ref, scope=scope).model_dump()
