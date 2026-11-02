"""Adapter operation revisions are independent of public MCP tool versions."""
from collections.abc import Callable
from dataclasses import asdict, dataclass
import re


@dataclass(frozen=True)
class OperationBinding:
    provider_id: str
    operation: str
    revision: str

    def __post_init__(self):
        for value in (self.provider_id, self.operation, self.revision):
            if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',value):
                raise ValueError('Operation binding requires explicit provider, operation and revision identifiers')


@dataclass(frozen=True)
class OperationDefinition:
    handler: Callable
    revision: str
    replaces: OperationBinding | None = None

    def __post_init__(self):
        if not callable(self.handler):
            raise ValueError('Operation handler must be callable')
        OperationBinding('validation','validation',self.revision)
        if self.replaces is not None and not isinstance(self.replaces,OperationBinding):
            raise ValueError('Replacement requires an explicit operation binding')

    def describe(self):
        return {'revision':self.revision, 'replaces':asdict(self.replaces) if self.replaces else None,
                'compatibility_verified':False, 'replacement_policy':'explicit_binding_only'}


def normalize_operation(value):
    if isinstance(value,OperationDefinition):
        return value.handler,value.describe()
    if not callable(value):
        raise ValueError('Operation requires a callable or OperationDefinition')
    return value,{'revision':None,'replaces':None,'compatibility_verified':False,'replacement_policy':'explicit_binding_only'}
