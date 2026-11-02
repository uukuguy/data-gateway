"""Plain in-process functions. Metadata and schemas come from the contract file."""
from .operations import TableOperations
from .partition import tool_names


def load(context,contract):
    backend=context.data_sources.metadata()
    if backend is None:raise ValueError('Local table tools require an instance database source')
    operations=TableOperations(backend)
    return {'table_data_provider.operations:TableOperations.'+name:getattr(operations,name) for name in tool_names()}
