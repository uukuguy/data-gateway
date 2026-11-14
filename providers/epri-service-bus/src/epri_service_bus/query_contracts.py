"""Explicit schemas for autonomous structured queries; no code expressions."""
from typing import Literal
from pydantic import Field,model_validator
from data_gateway.contracts import StrictModel

class BusSelection(StrictModel):
    column:str=Field(min_length=1,max_length=256)
    aggregate:Literal['count','sum','avg','min','max']|None=None
    as_:str|None=Field(default=None,alias='as',max_length=128)
class BusCondition(StrictModel):
    column:str=Field(min_length=1,max_length=256)
    op:Literal['eq','ne','gt','gte','lt','lte','like','in','is_null','not_null']
    value:str|int|float|bool|list[str|int|float|bool|None]|None=None
    @model_validator(mode='after')
    def supplied_value(self):
        if self.op not in {'is_null','not_null'} and 'value' not in self.model_fields_set:raise ValueError('Condition requires an explicit value')
        return self
class BusJoinPair(StrictModel):
    left:str=Field(min_length=1,max_length=256)
    right:str=Field(min_length=1,max_length=256)
class BusJoin(StrictModel):
    table:str=Field(min_length=1,max_length=128)
    type:Literal['inner','left']='inner'
    on:list[BusJoinPair]=Field(min_length=1,max_length=8)
class BusOrder(StrictModel):
    column:str=Field(min_length=1,max_length=256)
    direction:Literal['asc','desc']='asc'
class BusStructuredQuery(StrictModel):
    from_:str=Field(alias='from',min_length=1,max_length=128)
    select:list[str|BusSelection]=Field(min_length=1,max_length=128)
    joins:list[BusJoin]=Field(default_factory=list,max_length=8)
    where:list[BusCondition]=Field(default_factory=list,max_length=50)
    group_by:list[str]=Field(default_factory=list,max_length=128)
    order_by:list[BusOrder]=Field(default_factory=list,max_length=128)
    limit:int|None=Field(default=None,ge=0,le=5000)
