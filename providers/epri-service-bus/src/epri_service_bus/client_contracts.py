"""Typed client contracts for deterministic bus operations and saved results."""
from typing import Annotated, Any, Literal, Union
from pydantic import BaseModel, ConfigDict, Field, create_model
from data_gateway.contracts import StrictModel, Result
from .computation_contracts import DerivedOptions, AggregateOptions, PeriodOptions, FeatureOptions

Ref=Annotated[str,Field(min_length=1,max_length=512)]
class EmptyOptions(StrictModel):pass
class RuleEventOptions(StrictModel):
    type:Literal['threshold','change','deviation','flatline']
    threshold:float=Field(allow_inf_nan=False)
    min_points:int=Field(default=1,strict=True,ge=1,le=50000)
class MissingEventOptions(StrictModel):
    type:Literal['missing']
    min_points:int=Field(default=1,strict=True,ge=1,le=50000)
EventOptions=Annotated[RuleEventOptions|MissingEventOptions,Field(discriminator='type')]
class SimilarityOptions(StrictModel):
    window_points:int=Field(strict=True,ge=2,le=50000)
    mode:Literal['absolute','shape']='absolute'
    top_k:int=Field(default=10,strict=True,ge=1,le=100)
class DecomposeOptions(StrictModel):
    parent:Ref
    children:list[Ref]=Field(min_length=1,max_length=5000)
    additive:Literal[True]
    disjoint:Literal[True]
    relationship_evidence:str=Field(min_length=1,max_length=4000)
SelectionField=Literal['object_id','time','value','valid','count','mean','min','max','delta','percent_delta','start_time','end_time','type','distance','coverage','expected','residual']
class SelectionFilter(StrictModel):
    field:SelectionField
    op:Literal['eq','ne','lt','le','gt','ge','in']
    value:str|int|float|bool|list[str|int|float|bool|None]|None
class SelectionOptions(StrictModel):
    filters:list[SelectionFilter]=Field(default_factory=list,max_length=50)
    sort:SelectionField|None=None
    descending:bool=False
    top_k:int=Field(default=50000,strict=True,ge=0,le=50000)
class ModelFilter(StrictModel):
    field:str=Field(min_length=1,max_length=128)
    op:Literal['eq']
    value:str=Field(max_length=256)
class OverviewOptions(StrictModel):
    bucket_seconds:int=Field(strict=True,ge=1,le=366*86400)
class WindowOptions(StrictModel):
    before_seconds:int=Field(default=0,strict=True,ge=0)
    after_seconds:int=Field(default=0,strict=True,ge=0)
class PatternOptions(StrictModel):
    window_points:int=Field(strict=True,ge=2,le=50000)
    stride:int=Field(default=1,strict=True,ge=1)
    mode:Literal['shape','absolute']='shape'
    radius:float=Field(default=.25,ge=0,allow_inf_nan=False)
    max_candidates:int=Field(default=128,strict=True,ge=1,le=256)
    max_work:int=Field(default=2000000,strict=True,ge=1,le=2000000)
    max_representatives:int=Field(default=12,strict=True,ge=1,le=20)

SPECS={'align':(EmptyOptions,1,8),'summarize':(EmptyOptions,1,1),'compare':(EmptyOptions,2,2),'quality':(EmptyOptions,1,1),
 'detect_events':(EventOptions,1,1),'find_similar':(SimilarityOptions,2,2),'decompose':(DecomposeOptions,2,2),
 'select':(SelectionOptions,1,1),'extract_windows':(WindowOptions,2,2),'overview':(OverviewOptions,1,1),
 'profile_patterns':(PatternOptions,1,1),'derive':(DerivedOptions,2,8),'aggregate':(AggregateOptions,1,128),
 'compare_periods':(PeriodOptions,2,2),'features':(FeatureOptions,1,128)}
_steps=[]
for operation,(options,lo,hi) in SPECS.items():
    fields={'id':(Annotated[str,Field(pattern=r'^[A-Za-z][A-Za-z0-9_]{0,47}$')],...),
            'operation':(Literal[operation],...),
            'inputs':(Annotated[list[Ref],Field(min_length=lo,max_length=hi)],...)}
    fields['options']=(options,Field(default_factory=options)) if options in {EmptyOptions,SelectionOptions,WindowOptions} else (options,...)
    _steps.append(create_model('Analysis'+operation.title().replace('_','')+'Step',__base__=StrictModel,**fields))
AnalysisStep=Annotated[Union[tuple(_steps)],Field(discriminator='operation')]

class OpenFields(BaseModel):
    model_config=ConfigDict(extra='allow')
class NextAction(StrictModel):
    applicable_when:str|None=None
    addresses_missing_inputs:list[str]=Field(default_factory=list)
    alternative_group:str|None=None
    tool:str
    arguments:dict[str,Any]=Field(default_factory=dict)
    purpose:str
class ExecutionDiagnostic(OpenFields):
    transport_phase:Literal['connect','send','receive']|None=None
    connection_established:bool|None=None
    request_sent:bool|None=None
    remote_execution_possible:bool|None=None
    bytes_received:int|None=None
    source_endpoint:str|None=None
    reason:str
    message:str
    stage:str
    source_accessed:bool|None=None
    source_outcome:str='unknown'
    result_state:str='unknown'
    automatic_retry:bool=False
    remote_cancellation_confirmed:bool=False
    retry_policy:str
    recommendations:list[dict[str,Any]]
    source_code:str|int|None=None
    source_message:str|None=None
    elapsed_ms:float|None=None
    timeout_seconds:float|None=None
    query_ref:str|None=None
    result_ref:str|None=None
class BusData(OpenFields):
    """Stable result navigation; dynamic model columns live in rows and metadata."""
    result_ref:str|None=None
    dataset_ref:str|None=None
    exploration_ref:str|None=None
    query_ref:str|None=None
    query_refs:list[str]|None=None
    query_count:int|None=None
    estimated_points:int|None=None
    source_accessed:bool|None=None
    plan_ref:str|None=None
    job_ref:str|None=None
    kind:str|None=None
    row_count:int|None=None
    returned_rows:int|None=None
    rows:list[dict[str,Any]]|None=None
    metadata:dict[str,Any]|None=None
    state:Literal['preparing','queued','running','interrupted','succeeded','failed','cancelled']|None=None
    outputs:dict[str,str]|None=None
    error:dict[str,Any]|None=None
    next_offset:int|None=None
    next_page:int|None=None
    execution_location:Literal['source','gateway']|None=None
    next_actions:list[NextAction]|None=None
class ExplorationGuidance(StrictModel):
    scope:str
    evidence_rule:str
    notes:list[str]
    missing_inputs:list[str]
    parameter_sources:dict[str,str]
class BusProvenance(OpenFields):
    request_id:str
    exploration_guidance:ExplorationGuidance|None=None
    queried_at:str|None=None
    execution_diagnostics:ExecutionDiagnostic|None=None
    next_actions:list[NextAction]|None=None
class BusResult(Result):
    data:BusData|None=None
    provenance:BusProvenance


def plain(value):
    if isinstance(value,BaseModel):return plain(value.model_dump(mode='json',by_alias=True,exclude_unset=True))
    if isinstance(value,list):return [plain(v) for v in value]
    if isinstance(value,dict):return {k:plain(v) for k,v in value.items()}
    return value


class ExplorationBudget(StrictModel):
    page_size:int=Field(default=24,strict=True,ge=1,le=120,description='源小时记录/页；不是分钟点数')
    max_source_attempts:int=Field(default=128,strict=True,ge=1,le=128,description='本计划关联生产fetch的共享尝试额度，未知/失败不自动返还')
    max_estimated_points:int=Field(default=1000000,strict=True,ge=1,le=1000000,description='计划内各查询包围小时槽位的估算上限，非全局研究配额')
class ProductionScope(OpenFields):
    query_ref:str
    source_fingerprint:str
    route_id:str
    object_id:str
    metric_id:str
    data_source_id:str
    start_time:str
    end_time:str
    expected_grid_points:int
    estimated_source_hours:int
    estimated_source_requests:int
    unit:str|None=None
class ExplorationAttempt(OpenFields):
    diagnostics:ExecutionDiagnostic|None=None
    elapsed_ms:float|None=None
    timeout_seconds:float|None=None
    attempt_id:str
    query_ref:str
    page:int
    page_size:int
    state:Literal['started','succeeded','failed']
    started_at:float
    source_outcome:str
    dataset_ref:str|None=None
    request_id:str|None=None
    reason:str|None=None
    message:str|None=None
class ProductionCoverage(OpenFields):
    blocked_by_recorded_connection_failure:bool
    mapping_current:bool
    query_ref:str
    status:Literal['not_requested_in_plan','pending_or_interrupted','failed','partial','completed_empty','completed_with_gaps','completed']
    dataset_ref:str|None=None
    expected_grid_points:int
    observed_points:int
    valid_points:int
    on_grid_valid_points:int
    grid_coverage:float|None=None
    page_complete:bool
    next_page:int|None=None
    attempts:list[ExplorationAttempt]
    source_fingerprint:str
    metric_id:str
    unit:str|None=None
    freshness:Literal['unknown']
class ProductionExplorationData(BusData):
    plan_ref:str
    queries:list[ProductionScope]
    budget:ExplorationBudget
    expected_grid_points:int
    estimated_source_slot_reads:int
    estimated_source_requests:int
    budget_scope:Literal['linked_production_fetch_attempts_only']
    source_accessed:Literal[False]
    automatic_retry:Literal[False]
class ProductionCoverageData(BusData):
    plan_ref:str
    queries:list[ProductionCoverage]
    budget:ExplorationBudget
    budget_scope:Literal['linked_production_fetch_attempts_only']
    attempts_used:int
    attempts_remaining:int
    source_accessed:Literal[False]
    automatic_retry:Literal[False]
class ProductionExplorationResult(BusResult):
    data:ProductionExplorationData|None=None
class ProductionCoverageResult(BusResult):
    data:ProductionCoverageData|None=None

class KeyPrepareArguments(StrictModel):
    route_id:str
    object_id:str
    metric_id:str
    data_source_id:str
    start_time:str
    end_time:str
class ObservedMeasurementKey(StrictModel):
    object_id:str
    metric_id:str
    data_source_id:str
    sample_time:str
    unit:str|None=None
    unit_basis:str|None=None
    unit_evidence:str|None=None
    prepare_arguments:KeyPrepareArguments
class ProductionKeysData(OpenFields):
    result_ref:str|None=None
    route_id:str
    model_source_id:str
    origin:Literal['production']
    data_environment:str
    source_fingerprint:str
    keys:list[ObservedMeasurementKey]
    reported_rows:int
    returned_rows:int
    search_complete:bool
    source_accessed:Literal[True]
    value_coverage_verified:Literal[False]
    source_requests:Literal[1]
    timeout_seconds:float
    response_bytes_limit:int
    source_read_at:str
    scope:str
    gaps:list[dict[str,Any]]
class ProductionKeysResult(Result):
    data:ProductionKeysData|None=None
    provenance:BusProvenance
class DirectoryTableAccess(StrictModel):
    query_configured:bool
    model_binding_configured:bool
    partition_year:int|None=None
    data_coverage_verified:Literal[False]
    requires_prepare:Literal[True]
class DirectoryItem(OpenFields):
    field_count:int|None=None
    field_count_complete:bool|None=None
    field_count_updated_at:str|None=None
    attributes:dict[str,Any]
    access:DirectoryTableAccess|None=None
class DirectoryQueryPolicy(StrictModel):
    configured:bool
    enabled:bool
    max_rows:int|None=None
    source_timeout_seconds:float|None=None
    scope:str
class DirectorySearchData(BusData):
    objects:list[DirectoryItem]|None=None
    query_policy:DirectoryQueryPolicy|None=None
class DirectorySearchResult(Result):
    data:DirectorySearchData|None=None
    provenance:BusProvenance


class CatalogObject(OpenFields):
    source_id:str
    table:str
    object_id:str
    name:str
    attributes:dict[str,Any]
    source_codes:dict[str,Any]
    missing_translation_fields:list[str]
    match_evidence:dict[str,Any]
class CatalogSearchData(OpenFields):
    source_id:str
    objects:list[CatalogObject]
    total:int
    next_offset:int|None
    tables:list[dict[str,Any]]
    read_from:Literal['local_index','source']
    source_accessed:bool
    transaction_snapshot_verified:bool
class CatalogSearchResult(Result):
    data:CatalogSearchData|None=None
    provenance:BusProvenance
