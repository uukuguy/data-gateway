"""Bounded projections of provider declarations, without business-name inference."""
from copy import deepcopy
import hashlib
import json
import math
import re

OPERATION_ROLE = 'data-gateway/operation-role'


def operation_role(value):
    # Transport versioned provider semantics without guessing from tool names.
    if isinstance(value, str) and re.fullmatch(r'[a-z][a-z0-9-]{0,63}/[1-9][0-9]{0,3}', value):
        return value
    return None


FIELDS=('purpose','exploration','applicable_questions','prerequisites','input_reference_kinds','output_reference_kinds',
        'composition_constraints','pagination','budgets','data_access','execution_choice','out_of_scope','search_aliases','companion_tools')

def bounded(value,path,truncated,depth=0):
    if depth>5:
        truncated.append(path);return None
    if value is None or isinstance(value,bool) or isinstance(value,int):return value
    if isinstance(value,float):return value if math.isfinite(value) else None
    if isinstance(value,str):
        if len(value)>512:truncated.append(path)
        return value[:512]
    if isinstance(value,list):
        if len(value)>6:truncated.append(path)
        return [bounded(v,f'{path}/{i}',truncated,depth+1) for i,v in enumerate(value[:6])]
    if isinstance(value,dict):
        if len(value)>10:truncated.append(path)
        return {str(k)[:128]:bounded(v,f'{path}/{k}',truncated,depth+1) for k,v in list(value.items())[:10]}
    return None

def published_summary(tool, runtime):
    """Resolve structured suggestions against this caller's published tools."""
    summary = (tool.contract or {}).get('capability_summary')
    if not isinstance(summary, dict) or 'companion_tools' not in summary:
        return summary
    declared = summary['companion_tools']
    if not isinstance(declared, list):
        return {**summary, 'companion_tools': None}
    provider = (tool.provider_metadata or {}).get('provider_id')
    execution = tool.definition.execution
    by_alias = {}
    for name in runtime.published:
        candidate = runtime.tools[name]
        if not provider or (candidate.provider_metadata or {}).get('provider_id') != provider:
            continue
        definition = candidate.definition
        if execution.kind == 'mcp':
            if (definition.execution.kind != 'mcp'
                    or definition.execution.environment_id != execution.environment_id):
                continue
            connection, _, native = definition.execution.target.partition('/')
            if connection != execution.target.partition('/')[0]:
                continue
            aliases = (native,)
        else:
            aliases = (name, definition.tool_id)
        for alias in aliases:
            by_alias.setdefault(alias, set()).add(name)
    resolved = []
    for alias in declared:
        matches = by_alias.get(alias) if isinstance(alias, str) else None
        if matches and len(matches) == 1:
            name = next(iter(matches))
            if name != tool.definition.name and name not in resolved:
                resolved.append(name)
    return {**summary, 'companion_tools': resolved}


def capability_for(tool,contract_revision=None, *, runtime=None):
    declared=published_summary(tool, runtime) if runtime is not None else (tool.contract or {}).get('capability_summary')
    declared=declared if isinstance(declared,dict) else {}
    truncated=[];semantics={k:bounded(declared.get(k),k,truncated) for k in FIELDS}
    role = operation_role(declared.get('operation_role'))
    if role:
        semantics['operation_role'] = role
    if semantics['purpose'] is None:semantics['purpose']=tool.definition.description[:512]
    # Enforce a byte budget as well as per-field bounds; omitted fields stay unknown.
    for field in reversed(FIELDS[1:]):
        if len(json.dumps(semantics,ensure_ascii=False).encode())<=6144:break
        if semantics[field] is not None:semantics[field]=None;truncated.append(field)
    identity={'name':tool.definition.name,'id':tool.definition.tool_id,'toolset_id':tool.definition.toolset_id,
              'registration_id':tool.registration_id,'provider_id':(tool.provider_metadata or {}).get('provider_id')}
    revision=hashlib.sha256(json.dumps({'identity':identity,'declaration':declared,'description':tool.definition.description},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    response={**identity,'summary_version':'capability-summary/1','summary_revision':revision,
              'semantics':semantics,'declaration_basis':'provider_declared' if declared else 'tool_description_only',
              'unknown_fields':[k for k,v in semantics.items() if v is None],'truncated_fields':sorted(set(truncated))}
    if contract_revision is not None:response['contract_revision']=contract_revision
    return response


def contract_section(service,tool_name,section,expected_revision):
    if expected_revision is not None and expected_revision!=service.revision:raise ValueError('Contract revision changed')
    if tool_name in service.platform:
        tool=service.platform[tool_name]
        identity={'name':tool_name,'id':tool_name,'registration_id':None,'toolset_id':None,'scope':'platform'}
        input_schema=tool.inputSchema;output_schema=tool.outputSchema;contract={}
        if section == 'usage':
            from .derived_trial import slice_usage

            usage = slice_usage(tool_name, service.platform.keys() | service.runtime.published)
            if usage is not None:
                contract = {'usage': usage}
    else:
        if tool_name not in service.runtime.published:raise ValueError('Unknown or disabled tool')
        tool=service.runtime.tools[tool_name]
        identity={'name':tool_name,'id':tool.definition.tool_id,'registration_id':tool.registration_id,
                  'toolset_id':tool.definition.toolset_id,'provider_id':(tool.provider_metadata or {}).get('provider_id')}
        input_schema=tool.definition.input_schema;output_schema=tool.definition.output_schema;contract=tool.contract or {}
    response={**identity,'section':section,'contract_revision':service.revision}
    if section in {'input_schema','output_schema'}:
        response[section]=deepcopy(input_schema if section=='input_schema' else output_schema)
    else:
        truncated=[]
        for key in ['usage','capability_summary','input_bindings','composition']:
            value=deepcopy(contract.get(key))
            if key == 'capability_summary' and tool_name not in service.platform:
                value = published_summary(tool, service.runtime)
            if key=='input_bindings' and isinstance(value,dict):
                for binding in value.values():
                    if not isinstance(binding,dict):continue
                    candidates=[]
                    for candidate in binding.get('candidates',[]):
                        if not isinstance(candidate,dict):continue
                        if candidate.get('tool_id') is not None:
                            match=next((t for t in service.runtime.tools.values() if t.definition.tool_id==candidate['tool_id']),None)
                            if match is None:continue
                            candidate['tool']=match.definition.name
                        if candidate.get('tool') in service.runtime.published:candidates.append(candidate)
                    binding['candidates']=candidates
            response[key]=bounded(value,key,truncated)
        if len(json.dumps(response,ensure_ascii=False).encode())>24576:
            response['input_bindings']=None;response['composition']=None;truncated+=['input_bindings','composition']
        response.update(truncated_fields=sorted(set(truncated)),unknown_fields=[k for k in ['usage','capability_summary','input_bindings','composition'] if response[k] is None])
        response['complete_contract']={'tool':'describe_gateway_contract','arguments':{'tool_name':tool_name,'expected_revision':service.revision}}
    return response


DISCOVERY_ENTRY = 'data-gateway/discovery-entry'
DISCOVERY_ROLE = 'data-gateway/discovery-role'
SOURCE_DESCRIPTION = 'source-description/1'


def discovery_entry(declared, effects):
    """Only explicit non-destructive read declarations can be discovery hints."""
    if hasattr(effects, 'model_dump'):
        effects = effects.model_dump(exclude_none=True)
    return (declared is True and isinstance(effects, dict)
            and effects.get('readOnlyHint') is True and effects.get('destructiveHint') is False)
