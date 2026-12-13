"""Discoverable structured-query grammar; no SQL strings or inferred identifiers."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, StrictStr, StrictInt, StrictFloat, StrictBool

Scalar = StrictStr | StrictInt | StrictFloat | StrictBool | None
class StrictModel(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
class Filter(StrictModel):
    field: str = Field(description='Discovered alias.field; base alias is t')
    op: Literal['eq','ne','gt','gte','lt','lte','range','in']
    value: Scalar | list[Scalar]
class JoinPair(StrictModel):
    left: str
    right: str
class Join(JoinPair):
    table: str
    alias: str = Field(pattern='^[a-z][a-z0-9_]{0,15}$')
    kind: Literal['inner','left']
    foreign_key_direction: Literal["left_to_right","right_to_left"] | None = Field(default=None,
        description="Require an outgoing FK declared on the indicated source side. Use every pair in describe_data_table foreign_keys order. Omit for an unverified explicit join.")
    additional_pairs: list[JoinPair] = Field(default_factory=list, max_length=39,
        description='Extra equality pairs combined with AND in this same ON clause. Use distinct fields from the original left and right aliases. Verify mappings from metadata, never infer them from names.')
class Aggregate(StrictModel):
    op: Literal['count','count_distinct','min','max','sum','avg']
    field: str = Field(description='alias.field; * is allowed only for count')
    output: str = Field(alias='as',pattern='^[A-Za-z][A-Za-z0-9_]{0,31}$')
class QueryRequest(StrictModel):
    expected_field_context_sha256: str | None = Field(default=None, pattern="^[0-9a-f]{64}$",
        description="Copy field_context_sha256 from the base table description after column keyword selection. Rechecks base columns, primary key and visible Dameng column comments before and after execution. Requires expected_query_ref.")
    table: str
    columns: list[str] | None = Field(default=None,max_length=40)
    filters: list[Filter] = Field(default_factory=list,max_length=30)
    joins: list[Join] = Field(default_factory=list,max_length=2)
    join_key_check: list[str] | None = Field(default=None, min_length=2, max_length=40,
        description='Optional separate joined key count. Copy one join_review.composite_key_projections entry over the original request. Keep joins and filters, clear columns, group_by and aggregates, and preflight again.')
    base_key_check: list[str] | None = Field(default=None, min_length=2, max_length=40,
        description='Separate pre-join composite key count. Use join_review.base_count_check with only the retained base filters and no joins, columns, grouping or aggregates. Preflight separately.')
    join_coverage_check: list[str] | None = Field(default=None, min_length=1, max_length=40,
        description='Optional one-statement base and joined counts. Review omitted right predicates and scan cost. Copy join_review.coverage_projection over the original joined request, keep all filters, then preflight again. Requires expected_query_ref.')
    group_by: list[str] = Field(default_factory=list,max_length=40)
    aggregates: list[Aggregate] = Field(default_factory=list,max_length=40)
    limit: int = Field(default=100,strict=True,ge=1,le=1000)

def query_dict(value):
    # Python callers and MCP callers use the same validation and default behavior.
    model=QueryRequest.model_validate(value)
    result=model.model_dump(by_alias=True,exclude_unset=True)
    if result.get('columns',1) is None:
        result.pop('columns')
    return result
