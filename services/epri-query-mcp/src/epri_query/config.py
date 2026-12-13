"""Explicit service-local configuration; no gateway state or environment fallback."""
from pathlib import Path
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .database.backend import DatabaseBackend
from .database.drivers import SQLiteDriver, DamengDriver

KnownEnvironment = Literal['live_production', 'historical_copy', 'historical', 'synthetic', 'recorded_sample']
DataEnvironment = Literal[KnownEnvironment, 'unknown']


class Settings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    driver: Literal['sqlite', 'dameng']
    source_id: str = Field(min_length=1, max_length=128)
    instance_id: str = 'development'
    provider_id: str = Field(default='epri-query', pattern=r'^[A-Za-z0-9_-]{1,64}$')
    data_environment: DataEnvironment = 'unknown'
    require_read_constraints: bool = Field(default=False, strict=True)
    require_query_ref: bool = Field(default=False, strict=True)
    schemas: list[str] = Field(min_length=1)
    allowed_tables: list[str] = Field(min_length=1)
    catalog_schema: str = 'SG_DATACENTER'
    data_path: str | None = None
    metadata_path: str | None = None
    credentials_file: str | None = None
    jdbc_jar: str | None = None
    timeout_seconds: float = Field(default=20, gt=0, le=120)
    request_timeout_seconds: float = Field(default=60, gt=0, le=180)
    metadata_ttl_seconds: int = Field(default=300, ge=0, le=3600)
    token_file: str | None = None
    allowed_hosts: list[str] = Field(default_factory=lambda: ['127.0.0.1:*','localhost:*','[::1]:*'])

    @model_validator(mode='after')
    def paths(self):
        if self.require_read_constraints and (
                self.data_environment == 'unknown' or not self.source_id.strip()
                or not self.instance_id.strip() or 'instance_id' not in self.model_fields_set):
            raise ValueError('Required read constraints need a declared environment, source and explicit instance_id')
        if self.driver == 'sqlite' and not (self.data_path or self.metadata_path):
            raise ValueError('SQLite requires data_path or metadata_path')
        if self.driver == 'dameng' and not self.credentials_file:
            raise ValueError('Dameng requires a credentials_file')
        if any(not p or '.' not in p or p.startswith('*') for p in self.allowed_tables):
            raise ValueError('allowed_tables requires explicit schema-qualified patterns')
        return self

def create_backend(config):
    c = Settings.model_validate(config)
    driver = (SQLiteDriver(c.data_path, c.metadata_path, c.timeout_seconds) if c.driver == 'sqlite'
        else DamengDriver(c.credentials_file, c.jdbc_jar, c.timeout_seconds))
    return c, DatabaseBackend(driver, source_id=c.source_id, schemas=c.schemas, allowed_tables=c.allowed_tables)
