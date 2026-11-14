"""One contract for tool metadata and execution bindings, independent of transport."""
from copy import deepcopy
import json
import hashlib
import re
from pathlib import Path
from urllib.parse import urlsplit
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

SCHEMA_PATH=Path(__file__).parent/'assets/toolsets/registration.schema.json'


def validate_contract(document):
    from .toolset_runtime import validate_schema,validate_effects
    if isinstance(document,dict) and 'registrations' in document:
        if set(document)-{'contract_version','registrations'} or document.get('contract_version')!=1 or not isinstance(document['registrations'],list):
            raise ValueError('Invalid registration bundle')
        registrations=[validate_contract(d) for d in document['registrations']]
        ids=[d['registration_id'] for d in registrations]
        if len(ids)!=len(set(ids)):raise ValueError('Duplicate registration identity in bundle')
        return {'contract_version':1,'registrations':registrations}

    document = deepcopy(document)
    if isinstance(document,dict) and isinstance(document.get('tools'),list):
        for tool in document['tools']:
            if isinstance(tool,dict):
                if tool.get('execution', {}).get('kind') == 'mcp':
                    tool.setdefault('output_schema', None)
                    tool.setdefault('annotations', {})
                else: validate_effects(tool.get('annotations'))
    try:
        Draft202012Validator(json.loads(SCHEMA_PATH.read_text())['$defs']['toolset']).validate(document)
    except ValidationError as exc:
        location='.'.join(map(str,exc.absolute_path)) or 'contract'
        raise ValueError('Invalid registration contract at '+location+': '+exc.message) from None
    task_contract=document.get('metadata',{}).get('task_contract')
    if task_contract:
        validate_schema(task_contract['schema'])
        if set(task_contract['returned_by']) - {tool['name'] for tool in document['tools']}:
            raise ValueError('Task contract references unknown tools')
    artifact_contract=document.get('metadata',{}).get('artifact_contract')
    if artifact_contract:
        validate_schema(artifact_contract['metadata_schema'])
        validate_schema(artifact_contract['chunk_schema'])
        if {artifact_contract['describe_tool'], artifact_contract['read_tool']} - {tool['name'] for tool in document['tools']}:
            raise ValueError('Artifact contract references unknown tools')
    sources=document.get('metadata',{}).get('data_sources',[])
    ids=[s['id'] for s in sources]
    if len(ids)!=len(set(ids)):raise ValueError('Duplicate data source identity')
    names=[];tool_ids=[]
    for tool in document['tools']:
        names.append(tool['name']);tool_ids.append(tool.get('id',tool['name']))
        is_mcp = tool['execution']['kind'] == 'mcp'
        if not is_mcp: validate_effects(tool['annotations'])
        validate_schema(tool['input_schema'])
        if tool['output_schema'] is not None: validate_schema(tool['output_schema'])
        elif not is_mcp: raise ValueError('Output schema required')
        adapter=tool.get('metadata',{}).get('mcp_adapter')
        if adapter is not None:
            from .mcp_adaptation import validate_adapter
            if tool['execution']['kind'] != 'mcp':raise ValueError('MCP adapter requires MCP execution')
            validate_adapter(adapter,tool)
        if tool['input_schema'].get('type')!='object' or (tool['output_schema'] is not None and tool['output_schema'].get('type')!='object'):
            raise ValueError('Tool input and output root schemas must explicitly declare an object')
        if set(tool.get('metadata',{}).get('source_ids',[]))-set(ids):
            raise ValueError('Tool references unknown data source')
        execution=tool['execution']
        if tool.get('environment_required',True) is False and (execution.get('environment_id') is not None or 'environment_ref' in execution):
            raise ValueError('Independent tools cannot bind a data environment')
        if 'environment_id' in execution and 'environment_ref' in execution:
            raise ValueError('Choose an environment identity or instance reference')
        if execution['kind'] in {'mcp','http'}:
            connection,separator,operation=execution['target'].partition('/')
            if not separator or not operation:raise ValueError('Remote target must be connection/operation')
            definition=document.get('connections',{}).get(connection)
            if definition is not None:
                if definition['kind']!=execution['kind'] or ('environment_ref' not in execution and definition['environment_id']!=execution.get('environment_id')):
                    raise ValueError('Connection kind or environment mismatch')
                if execution['kind']=='http' and operation not in definition['operations']:
                    raise ValueError('Unknown HTTP API operation')
    if len(tool_ids)!=len(set(tool_ids)):raise ValueError('Duplicate stable tool identity')
    if len(names)!=len(set(names)):raise ValueError('Duplicate public tool name')
    for connection in document.get('connections',{}).values():
        value=connection.get('url') or connection.get('base_url')
        url=urlsplit(value)
        if url.scheme not in {'http','https'} or not url.hostname or url.username or url.password or url.fragment or url.query:
            raise ValueError('Connection requires explicit HTTP(S) URL without embedded credentials')
        if connection['kind']=='http':
            for operation in connection['operations'].values():
                path=operation['path']
                if not path.startswith('/') or path.startswith('//') or urlsplit(path).netloc or '?' in path or '#' in path:
                    raise ValueError('API operation must use a fixed relative path')
    document=deepcopy(document)
    if 'registration_id' not in document:
        owner=document.get('metadata',{}).get('provider_id') or hashlib.sha256(document['provider'].encode()).hexdigest()[:12]
        if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',owner) or len(owner)+1+len(document['id'])>160:
            owner=hashlib.sha256(owner.encode()).hexdigest()[:12]
        document['registration_id']=owner+':'+document['id']
    document.setdefault('scope','complete')
    return document


def provider_contract(group):
    """Python providers and file imports are checked against the same definition."""
    document={'contract_version':1,'id':group.definition.toolset_id,'title':group.definition.title,
        'description':group.description,'provider':group.provider,'version':group.version,
        'extend':group.extend,'metadata':group.metadata,'schemas':group.schemas,'concepts':group.concepts,
        'tools':[{'name':t.definition.name,'description':t.definition.description,
                  'input_schema':t.definition.input_schema,'output_schema':t.definition.output_schema,
                  'execution':{'kind':t.definition.execution.kind,'target':t.definition.execution.target,
                               'environment_id':t.definition.execution.environment_id},
                  'environment_required':t.definition.environment_required,
                  'annotations':t.annotations.model_dump(exclude_none=True),
                  'contract':t.contract,'metadata':t.metadata} for t in group.tools]}

    if group.registration_id:document['registration_id']=group.registration_id
    for output,tool in zip(document['tools'],group.tools):output['id']=tool.definition.tool_id
    return document
