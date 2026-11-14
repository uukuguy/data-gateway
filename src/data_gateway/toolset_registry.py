"""Transport-neutral data-tool registration. No built-in domain assumptions."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class ExecutionBinding:
    kind:str
    target:str
    environment_id:str | None=None
    def __post_init__(self):
        if self.kind not in {'local','http','mcp','service_bus'} or not self.target:
            raise ValueError('Explicit local, HTTP, MCP, or service-bus binding required')
        if self.environment_id is not None and (not isinstance(self.environment_id,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',self.environment_id)):
            raise ValueError('Invalid data environment identifier')


@dataclass(frozen=True)
class ToolDefinition:
    tool_id:str
    name:str
    toolset_id:str
    description:str
    input_schema:dict
    output_schema:dict | None
    execution:ExecutionBinding
    requires:tuple[str,...]=()
    enabled:bool=True
    environment_required:bool=True


@dataclass(frozen=True)
class ToolsetDefinition:
    toolset_id:str
    title:str
    tools:tuple[ToolDefinition,...]=()
    references:tuple[str,...]=()
    enabled:bool=True


class ToolsetRegistry:
    def __init__(self,*,environment_id=None):
        if environment_id is not None and (not isinstance(environment_id,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',environment_id)):
            raise ValueError('Invalid instance data environment identifier')
        self.environment_id=environment_id
        self.toolsets={};self.tools={};self.names={}

    def register(self,toolset):
        if not toolset.toolset_id or toolset.toolset_id in self.toolsets:
            raise ValueError('Duplicate or empty toolset identity')
        ids=set();names=set()
        for tool in toolset.tools:
            if self.environment_id is not None and tool.execution.environment_id != self.environment_id:
                raise ValueError('Execution binding must explicitly belong to the instance data environment')
            if tool.toolset_id!=toolset.toolset_id or not tool.tool_id or not tool.name:
                raise ValueError('Tool identity or ownership invalid')
            if tool.tool_id in self.tools or tool.tool_id in ids or tool.name in self.names or tool.name in names:
                raise ValueError('Tool identity or MCP name collision')
            ids.add(tool.tool_id);names.add(tool.name)
        self.toolsets[toolset.toolset_id]=toolset
        for tool in toolset.tools:
            self.tools[tool.tool_id]=tool;self.names[tool.name]=tool.tool_id

    def validate(self):
        for group in self.toolsets.values():
            if any(ref not in self.tools for ref in group.references):raise ValueError('Unknown shared tool reference')
        visited=set();active=set()
        def visit(tool_id):
            if tool_id not in self.tools:raise ValueError('Unknown tool dependency')
            if tool_id in active:raise ValueError('Cyclic tool dependency')
            if tool_id in visited:return
            active.add(tool_id)
            for required in self.tools[tool_id].requires:visit(required)
            active.remove(tool_id);visited.add(tool_id)
        for tool_id in self.tools:visit(tool_id)

    def states(self,*,toolsets=None,tools=None):
        self.validate();group_policy=toolsets or {};tool_policy=tools or {}
        if set(group_policy)-self.toolsets.keys() or set(tool_policy)-self.tools.keys():raise ValueError('Unknown policy identity')
        if any(type(v) is not bool for v in [*group_policy.values(),*tool_policy.values()]):raise ValueError('Enable flags must be boolean')
        result={}
        def resolve(tool_id):
            if tool_id in result:return result[tool_id]
            tool=self.tools[tool_id];group=self.toolsets[tool.toolset_id]
            reason=None
            if not group_policy.get(group.toolset_id,group.enabled):reason='toolset_disabled'
            elif not tool_policy.get(tool_id,tool.enabled):reason='tool_disabled'
            elif any(not resolve(dep)['enabled'] for dep in tool.requires):reason='dependency_disabled'
            result[tool_id]={'enabled':reason is None,'reason':reason}
            return result[tool_id]
        for tool_id in self.tools:resolve(tool_id)
        return result

    def published(self,**policies):
        states=self.states(**policies)
        return [tool for key,tool in self.tools.items() if states[key]['enabled']]
