"""Platform contract queries depend only on registrations, never on data domains."""
from copy import deepcopy
import hashlib
import json
from .gateway_contracts import LEVEL_PREFERENCE, PROVIDER_RELATIONS, TOOL_LEVELS, selection_for
from .platform_contracts import concepts as platform_concepts

SELECTION_MEANING = '业务工具优先。全局工具是提供方的跨业务入口。补充入口仅在二者都表达不了时按声明顺序使用。未标明层级的工具不套用此顺序。'


def published_runtime_rules(revision=None):
    """Gateway runtime text. The broad catalog revision is attached only for callers that ask."""
    rules = {
        'multiple_providers': True,
        'gateway_tools': '发现本实例并读取契约，不取业务数据。',
        'admission': '一个实例绑定一个主提供方，并可以有零到多个扩展提供方。providers 只列出这次同时开通的提供方。与主提供方互斥的提供方不会出现。',
        'roles': 'role 为主的是本实例的主提供方，只有一家。role 为扩展的提供方标记为扩展，用另一条访问路径补充主提供方没有的业务工具。',
        'provider_selection': '业务结果优先使用主提供方的工具。主提供方表达不了时，再使用标记为扩展的提供方。',
        'selection_policy_version': 'provider-selection/1',
        'binding_contract': 'gateway-binding/1',
        'provider_strategy': '选定提供方后，按它返回的 preference 使用工具；补充入口按它给出的 fallback 顺序。',
        'overlap': '主提供方和扩展提供方都能表达同一次请求时，使用主提供方的业务工具。不为同一请求同时调用两边的业务工具，也不合并结果。',
        'identifiers': '同一套数据上的扩展提供方可以接受主提供方全局工具定位到的标识。访问路径不同的扩展提供方不默认接用这些标识。取数只发生在选定的那一家。',
        'contracts': '工具参数和输出以 describe_gateway_contract 为准。异步任务、分页和后续读取以当次返回的 next_action 或 provenance.agent_guidance.next_actions 为准，不要求每个业务工具登记操作角色。任务状态是 preparing、queued、running、succeeded、failed。视图载荷的 state 为 ready 时表示视图已就绪，读取入口在 streams 和 agent_guidance.next_actions。',
        'publication': '工具已发布不表示数据在线、时段有数或口径已确认。',
        'unknown_arguments': '未在该工具 input_schema.properties 中声明的顶层参数，在 additionalProperties 不是 true 时于处理函数之前拒绝。不丢弃，也不改写后执行。唯一建议只在大小写相同，或编辑距离恰好为 1 且只有一个候选时给出。多个候选时说明没有唯一改法，并列出这些候选。合法参数名来自 describe_gateway_contract 的 input_schema.properties。',
        'ambiguous_source': '同一窗口出现多个数据源且调用未给出 source_id 时返回 ambiguous_data_source，不替调用方选择。候选由 list_object_metrics 再 discover_metric_sources 或 get_metric_availability 给出。子查询状态为 error 或 unavailable 时，外层 gaps 复制子缺口的 reason、message 和 scope，并带上 query_index。partial 仍保留 query_partial 摘要。',
        'contract_time': 'contract_updated_at 是本实例对外契约的发布时间。它只在工具说明、参数或输出 Schema、提供方选择、运行规则变化时更新。普通请求和业务数据变化不更新。比较时调用 check_gateway_contract，不要用 queried_at。读取失败不是契约未变化。',
    }
    if revision is not None:
        rules['selection_policy_revision'] = revision
    return rules


def full_contract_rules():
    return ['先发现已启用工具集，再读取工具契约；工具注册不证明数据完整或在线。',
            '缺口保留原样；不得把未配置、无记录和连接失败相互推断。',
            '比较本实例契约是否变化时使用 contract_updated_at 或 check_gateway_contract。不要用 queried_at。读取失败不是契约未变化。']


def provider_selection_snapshot(runtime):
    """Admitted provider selection. Display names and data-source rows are not selection."""
    providers = {}
    for name in sorted(getattr(runtime, 'published', ())):
        tool = runtime.tools.get(name)
        if tool is None:
            continue
        provider_id = (tool.provider_metadata or {}).get('provider_id')
        selection = selection_for(name, provider_id=provider_id, declared=getattr(tool, 'selection', None) or None)
        if not selection.get('provider_id'):
            continue
        entry = providers.setdefault(provider_id, {'levels': set(), 'fallback': {}, 'metadata': tool.provider_metadata or {}})
        entry['levels'].add(selection['level'])
        if selection['level'] == 'provider_fallback':
            entry['fallback'].setdefault(selection.get('fallback_order') or 1, []).append(name)
    admitted = []
    for provider_id, entry in sorted(providers.items()):
        relation = _provider_relation(provider_id, entry['metadata'])
        admitted.append({
            'id': provider_id,
            'relation': {key: relation[key] for key in sorted(relation)},
            'preference': [level for level in LEVEL_PREFERENCE if level in entry['levels']],
            'fallback': [{'order': order, 'tools': sorted(tools)} for order, tools in sorted(entry['fallback'].items())],
        })
    return {
        'relations': {key: dict(value) for key, value in sorted(PROVIDER_RELATIONS.items())},
        'levels': [dict(item) for item in TOOL_LEVELS],
        'preference_order': list(LEVEL_PREFERENCE),
        'meaning': SELECTION_MEANING,
        'admitted': admitted,
    }


def _provider_relation(provider_id, metadata):
    relation = dict(PROVIDER_RELATIONS.get(provider_id, {}))
    for key in ('role', 'coexistence', 'access', 'extends', 'same_data'):
        if key in metadata and metadata.get(key) is not None:
            relation[key] = metadata[key]
    if relation.get('role') == '扩展':
        relation['mark'] = '扩展'
    return relation


class RegisteredContracts:
    def __init__(self, runtime, platform_tools, contract_updated_at=None):
        self.runtime = runtime
        self.platform_concepts = platform_concepts()
        self.platform = {t.name: t for t in platform_tools}
        self.contract_updated_at = contract_updated_at
        self.revision = hashlib.sha256(json.dumps({'catalog': runtime.catalog(), 'tools': {
            n: {'input': t.definition.input_schema, 'output': t.definition.output_schema, 'contract': t.contract,'metadata':t.metadata,
                'operation': getattr(t, 'operation', {}) or {},
                'execution':{'kind':t.definition.execution.kind,'target':t.definition.execution.target,'environment_id':t.definition.execution.environment_id}}
            for n, t in runtime.tools.items()}, 'schemas': runtime.schemas, 'concepts': runtime.concepts}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def tool_selection(self, name):
        if name in self.platform:
            return selection_for(name, is_gateway=True)
        tool = self.runtime.tools.get(name)
        if tool is None:
            return selection_for(name)
        provider_id = (tool.provider_metadata or {}).get('provider_id')
        return selection_for(name, provider_id=provider_id, declared=getattr(tool, 'selection', None))

    def describe(self, tool_name=None, concept=None, schema_ref=None, record_type=None, operation=None, provider_id=None, expected_revision=None):
        if expected_revision is not None and expected_revision != self.revision:
            raise ValueError('Contract revision changed')
        if sum(x is not None for x in (tool_name, concept, schema_ref, operation)) > 1:
            raise ValueError('Select one tool, concept, schema or operation')
        if operation is not None:
            matches = [item for item in self.operations() if item['operation'] == operation and (provider_id is None or item['provider_id'] == provider_id)]
            if not matches:
                raise ValueError('Unknown operation')
            if len(matches) != 1 or not matches[0]['callable']:
                raise ValueError('Ambiguous operation')
            return matches[0]
        if record_type is not None and schema_ref is None:
            raise ValueError('record_type requires schema_ref')
        if tool_name is not None:
            if tool_name in self.platform:
                tool = self.platform[tool_name]
                return {'name': tool_name, 'scope': 'platform', 'selection': self.tool_selection(tool_name), 'input_schema': tool.inputSchema,
                        'output_schema': tool.outputSchema, 'contract_revision': self.revision,
                        'concepts': sorted(self.platform_concepts), 'semantic_contracts': deepcopy(self.platform_concepts), 'input_bindings': {}}
            if tool_name not in self.runtime.published:
                raise ValueError('Unknown or disabled tool')
            tool = self.runtime.tools[tool_name]
            contract = deepcopy(tool.contract)
            for name in contract.get('concepts', []):
                if name in self.platform_concepts:
                    contract.setdefault('semantic_contracts', {})[name] = deepcopy(self.runtime.concepts[name])
            for binding in contract.get('input_bindings', {}).values():
                resolved=[]
                for candidate in binding.get('candidates', []):
                    stable_id=candidate.get('tool_id')
                    if stable_id is not None:
                        match=next((t for t in self.runtime.tools.values() if t.definition.tool_id==stable_id),None)
                        if match is None:continue
                        candidate['tool']=match.definition.name
                    if candidate['tool'] in self.runtime.published:resolved.append(candidate)
                binding['candidates']=resolved
            return {**contract, 'name': tool_name, 'selection': self.tool_selection(tool_name),
                    'toolset_id': tool.definition.toolset_id, 'provider': tool.provider,
                    'id':tool.definition.tool_id,'registration_id':tool.registration_id,
                    'provider_metadata':deepcopy(tool.provider_metadata),
                    'metadata':deepcopy(tool.metadata),
                    'toolset_metadata':deepcopy(self.runtime.groups[tool.definition.toolset_id].metadata),
                    'metadata_verification':'provider_declared',
                    'execution_kind':tool.definition.execution.kind,
                    'description': tool.definition.description, 'input_schema': deepcopy(tool.definition.input_schema),
                    'output_schema': deepcopy(tool.definition.output_schema), 'contract_revision': self.revision}
        if schema_ref is not None:
            if schema_ref not in self.runtime.schemas:
                raise ValueError('Unknown registered schema')
            schema = deepcopy(self.runtime.schemas[schema_ref])
            if record_type is not None:
                if record_type not in schema.get('$defs', {}):
                    raise ValueError('Unknown record_type')
                def expand(value, seen=()):
                    if isinstance(value, list):
                        return [expand(x, seen) for x in value]
                    if not isinstance(value, dict):
                        return value
                    if '$ref' in value:
                        ref = value['$ref']
                        if not ref.startswith('#/$defs/') or ref in seen:
                            raise ValueError('Recursive fragment requires full schema')
                        return expand(schema['$defs'][ref.split('/')[-1]], (*seen, ref))
                    return {k: expand(v, seen) for k, v in value.items()}
                schema = {'$schema': schema.get('$schema', 'https://json-schema.org/draft/2020-12/schema'), **expand(schema['$defs'][record_type])}
            return {'schema_ref': schema_ref, 'record_type': record_type, 'json_schema': schema, 'contract_revision': self.revision}
        if concept is not None:
            if concept not in self.runtime.concepts:
                raise ValueError('Unknown registered concept')
            is_platform = concept in self.platform_concepts
            return {'id': concept, 'definition': deepcopy(self.runtime.concepts[concept]),
                    'scope': 'platform' if is_platform else 'registered',
                    'available_tools': sorted(self.runtime.published | self.platform.keys()) if is_platform else sorted(n for n in self.runtime.published if concept in self.runtime.tools[n].contract.get('concepts', [])),
                    'contract_revision': self.revision}
        described = {'contract_version': 'toolset/1', 'contract_revision': self.revision,
                     'discovery_tool': 'discover_gateway', 'tool_contract': 'describe_gateway_contract',
                     'rules': full_contract_rules()}
        if self.contract_updated_at is not None:
            described['contract_updated_at'] = self.contract_updated_at
        return described

    def tool_levels(self, names):
        providers = {}
        for name in names:
            selection = self.tool_selection(name)
            provider_id = selection.get('provider_id')
            if not provider_id:
                continue
            tool = self.runtime.tools.get(name)
            metadata = getattr(tool, 'provider_metadata', None) or {}
            entry = providers.setdefault(provider_id, {'id': provider_id, 'name': getattr(tool, 'provider', None) or provider_id, 'levels': set(), 'fallback': {}, 'metadata': metadata})
            entry['levels'].add(selection['level'])
            if selection['level'] == 'provider_fallback':
                entry['fallback'].setdefault(selection.get('fallback_order') or 1, []).append(name)
        described = []
        for provider_id, entry in sorted(providers.items()):
            described.append({'id': provider_id, 'name': entry['name'], **_provider_relation(provider_id, entry['metadata']),
                'preference': [level for level in LEVEL_PREFERENCE if level in entry['levels']],
                'fallback': [{'order': order, 'tools': sorted(tools)} for order, tools in sorted(entry['fallback'].items())]})
        return {'levels': [dict(item) for item in TOOL_LEVELS], 'providers': described,
            'meaning': SELECTION_MEANING}

    def operations(self):
        """Gateway-level follow-up bindings. A business tool without one remains a normal tool."""
        grouped = {}
        for name in sorted(self.runtime.published):
            tool = self.runtime.tools.get(name)
            declared = getattr(tool, 'operation', None) or {}
            if not declared.get('id'):
                continue
            provider_id = (tool.provider_metadata or {}).get('provider_id')
            grouped.setdefault((provider_id, declared['id']), []).append((name, declared))
        published = []
        for (provider_id, operation_id), entries in sorted(grouped.items(), key=lambda item: (item[0][0] or '', item[0][1])):
            relation = _provider_relation(provider_id, {})
            if len(entries) != 1:
                published.append({'operation': operation_id, 'provider_id': provider_id, 'status': 'ambiguous',
                                  'callable': False, 'tools': [name for name, _ in entries], 'reason': 'ambiguous_operation',
                                  'contract_revision': self.revision, 'selection_policy': 'provider-selection/1'})
                continue
            name, declared = entries[0]
            published.append({**declared, 'operation': operation_id, 'status': 'available', 'callable': True,
                              'tool': name, 'provider_id': provider_id, 'provider_role': relation.get('role'),
                              'provider_mark': relation.get('mark'),
                              'same_data': relation.get('same_data', relation.get('role') == '主'),
                              'selection': self.tool_selection(name), 'selection_policy': 'provider-selection/1',
                              'contract_revision': self.revision,
                              'contract': {'tool': 'describe_gateway_contract', 'arguments': {'tool_name': name}},
                              'lifetime': 'valid while this contract_revision is current and the tool stays published on this instance',
                              'ownership': 'view, job and page references belong to this gateway instance and this provider_id; unknown or foreign references are rejected'})
        return published

    def discover(self):
        """Agent catalog: admitted providers and their published tools only."""
        names = sorted(self.runtime.published | self.platform.keys())
        visible = set(names)
        catalog = self.runtime.catalog()
        groups = []
        for group in catalog['toolsets']:
            if not group.get('enabled'):
                continue
            tools = [name for name in group['tools'] if name in visible]
            if not tools:
                continue
            group = {**group, 'tools': tools, 'published_tools': [name for name in group.get('published_tools', []) if name in visible]}
            groups.append(group)
        catalog['toolsets'] = groups
        catalog['tool_availability'] = {name: item for name, item in catalog.get('tool_availability', {}).items()
                                        if name in visible and item.get('status') == 'configured'}
        catalog['published_tools'] = [name for name in catalog.get('published_tools', []) if name in visible]
        catalog['configured_tools'] = [name for name in catalog.get('configured_tools', []) if name in visible]
        catalog['unpublished_tools'] = []
        catalog['tool_states'] = {name: state for name, state in catalog.get('tool_states', {}).items() if name in visible}
        levels = self.tool_levels(names)
        discovered = {**catalog, 'contract_version': 'toolset/1', 'contract_revision': self.revision,
                'runtime': published_runtime_rules(self.revision),
                'providers': levels['providers'],
                'operations': self.operations(),
                'tool_levels': levels,
                'tools': [{'name': name, 'purpose': self.describe(tool_name=name).get('description', ''),
                           'selection': self.tool_selection(name),
                           'contract': {'tool': 'describe_gateway_contract', 'arguments': {'tool_name': name}}} for name in names],
                'concepts': [{'id': key} for key in sorted(self.runtime.concepts)],
                'schemas': [{'id': key, 'contract': {'tool': 'describe_gateway_contract', 'arguments': {'schema_ref': key}}} for key in sorted(self.runtime.schemas)],
                'resource': 'gateway://guide'}
        if self.contract_updated_at is not None:
            discovered['contract_updated_at'] = self.contract_updated_at
        return discovered
