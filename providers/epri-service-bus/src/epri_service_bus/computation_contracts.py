"""Published, bounded request schemas for server computations."""
from typing import Annotated, Literal
from pydantic import Field, field_validator
from data_gateway.contracts import StrictModel

Identity = Annotated[str, Field(min_length=1, max_length=256)]
Evidence = Annotated[str, Field(min_length=1, max_length=4000)]


class ObjectMapping(StrictModel):
    object_id: Identity
    inputs: list[Identity] = Field(min_length=2, max_length=8)


class DerivedOptions(StrictModel):
    operation: Literal['sum','difference','ratio']
    object_map: list[ObjectMapping] = Field(min_length=1, max_length=500)
    mapping_evidence: Evidence


class AggregateOptions(StrictModel):
    group_map: dict[Identity, Identity] = Field(min_length=1, max_length=5000)
    mapping_evidence: Evidence
    bucket_seconds: int = Field(strict=True, ge=1, le=366*86400)
    max_groups: int = Field(default=10000, strict=True, ge=1, le=10000)
    bucket_origin: str | None = Field(default=None, min_length=1, max_length=100)


class PeriodOptions(StrictModel):
    baseline_offset_seconds: int = Field(strict=True, ge=-366*86400, le=366*86400)
    timezone: str = Field(min_length=1, max_length=100)


class RollingFeatureOptions(StrictModel):
    mode: Literal['rolling']
    window_seconds: int = Field(strict=True, ge=1, le=366*86400)


class DurationFeatureOptions(StrictModel):
    mode: Literal['duration']
    operator: Literal['gt','gte','lt','lte']
    threshold: float = Field(strict=True)
    sample_semantics: Literal['left_hold']


class IntegralFeatureOptions(StrictModel):
    mode: Literal['integral']
    method: Literal['left_hold','trapezoid']


class RampFeatureOptions(StrictModel):
    mode: Literal['ramp']
    rate_period_seconds: Literal[1,60,3600]

    @field_validator('rate_period_seconds',mode='before')
    @classmethod
    def strict_period(cls,value):
        if type(value) is not int:raise ValueError('rate_period_seconds must be an integer')
        return value


FeatureOptions = Annotated[RollingFeatureOptions | DurationFeatureOptions | IntegralFeatureOptions | RampFeatureOptions, Field(discriminator='mode')]
