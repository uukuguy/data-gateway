"""Turn an installed toolset contract into an extension registration.

The tool identities, schemas, annotations, and declared metadata stay the same.
Only the execution binding changes: local factory, MCP service, or HTTP API.
"""
from copy import deepcopy
import json

from .default_installation import DIRECTORY
from .registration_contract import validate_contract


def installed_contract(toolset_id):
    path = DIRECTORY / f'{toolset_id}.json'
    if not path.is_file():
        raise ValueError('Unknown installed toolset')
    return validate_contract(json.loads(path.read_text()))


def contract_identity(document):
    """Fields that must stay identical for every execution binding."""
    document = validate_contract(document)
    tools = []
    for tool in document['tools']:
        tools.append({
            'id': tool.get('id', tool['name']),
            'name': tool['name'],
            'description': tool['description'],
            'input_schema': deepcopy(tool['input_schema']),
            'output_schema': deepcopy(tool['output_schema']),
            'annotations': deepcopy(tool['annotations']),
            'environment_required': tool.get('environment_required', True),
            'contract': deepcopy(tool.get('contract', {})),
            'metadata': deepcopy(tool.get('metadata', {})),
        })
    return {
        'registration_id': document['registration_id'],
        'id': document['id'],
        'title': document['title'],
        'description': document['description'],
        'provider': document['provider'],
        'version': document['version'],
        'metadata': deepcopy(document.get('metadata', {})),
        'schemas': deepcopy(document.get('schemas', {})),
        'concepts': deepcopy(document.get('concepts', {})),
        'tools': tools,
    }


def extension_contract(document, execution, *, url=None, environment_id=None, auth_env=None, connection_id='provider'):
    if execution not in {'local', 'http', 'mcp'}:
        raise ValueError('Extension execution must be local, http, or mcp')
    source = validate_contract(deepcopy(document))
    if source.get('scope') != 'complete':
        raise ValueError('Externalization requires the complete toolset registration')
    if any(tool['execution']['kind'] != 'local' for tool in source['tools']):
        raise ValueError('Externalization starts from the local installed contract')
    converted = deepcopy(source)
    if execution == 'local':
        converted.pop('connections', None)
    else:
        if not isinstance(url, str) or not url or not isinstance(environment_id, str) or not environment_id:
            raise ValueError('Remote extension requires a service URL and data environment')
        if not isinstance(connection_id, str) or not connection_id:
            raise ValueError('Connection identity is required')
        names = [tool['name'] for tool in converted['tools']]
        connection = {
            'kind': execution,
            'environment_id': environment_id,
            'headers_env': {'Authorization': auth_env} if auth_env else {},
            'timeout_seconds': 30,
        }
        if execution == 'mcp':
            connection['url'] = url
        else:
            connection['base_url'] = url
            connection['operations'] = {name: {'method': 'POST', 'path': '/api/' + name} for name in names}
        converted.pop('implementation', None)
        converted['connections'] = {connection_id: connection}
        for tool in converted['tools']:
            tool['execution'] = {
                'kind': execution,
                'target': connection_id + '/' + tool['name'],
                'environment_id': environment_id,
            }
    if contract_identity(converted) != contract_identity(source):
        raise ValueError('Extension contract changed the installed definition')
    return validate_contract(converted)
