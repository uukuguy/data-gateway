"""Platform contract queries depend only on registrations, never on data domains."""
from copy import deepcopy
import hashlib
import json
from .gateway_contracts import LEVEL_PREFERENCE, TOOL_LEVELS, selection_for
from .platform_contracts import concepts as platform_concepts

SELECTION_MEANING = '业务工具优先。全局工具是提供方的跨业务入口。业务工具、结构化查询与高级探索可组合使用，按语义、执行预算和已保存结果选择；同类补充入口遵守声明顺序。未标明层级的工具不套用此顺序。'


def published_runtime_rules(revision=None):
    """Gateway runtime text. The broad catalog revision is attached only for callers that ask."""
    rules = {'multiple_providers': True,
 'provider_namespaces': '提供方标识是工具名字空间。以发现结果的完整工具标识调用；该提供方返回的关联工具名在同一名字空间内解析，不改写业务参数、对象标识或查询引用。工具输入、输出和行为边界以实际契约为准，未声明的信息不得猜测。',
 'native_service_access': '普通提供方工具统一在主网关会话调用。仅需要原生资源、提示词或直接服务会话时，使用mcp_services目录或gateway://mcp-services中的授权route；这是可选连接细节，不是目录和结构化查询工具集的必需调用步骤。原生服务目录版本使用mcp_services_revision。',
 'gateway_tools': '发现本实例并读取契约，不取业务数据。',
 'admission': 'providers 只列出当前凭据可用且已发布工具的提供方。每家提供方的用途、关系和工具层级以发现结果及契约声明为准。',
 'roles': '提供方声明主或扩展关系时按其关系使用。未声明此关系的提供方按工具集用途选择；目录和结构化查询是可组合的数据能力，不因关系未声明而被忽略。',
 'provider_selection': '先按任务确定目录定位、业务取数或结构化查询等需要，再从已发布的工具集中选择；已声明主/扩展优先级的同类访问路径遵守其策略。不要按后端协议决定业务工具用途。',
 'selection_policy_version': 'provider-selection/1',
 'binding_contract': 'gateway-binding/1',
 'provider_strategy': '选定提供方后，按它返回的 preference 使用工具；补充入口按它给出的 fallback 顺序。',
 'overlap': '可组合目录定位、查询与业务取数结果，但必须验证对象、来源、时间和单位。相同底层数据经不同访问路径返回不能视为两份独立证据；明确主/扩展优先级的同类取数遵守其选择策略。',
 'contract_sections': '发现结果和tools/list元数据中的capability摘要只含提供方声明的用途/前提/引用及分页预算，不含完整Schema；unknown_fields保持未知，truncated_fields需读详情。摘要足够时直接读所需精确input_schema；仅用途或组合不清楚时补usage，需要解析结果时读output_schema；完整默认响应保留。分段用expected_revision核对同一契约，摘要不证明业务有数或实时连通。',
 'publication': '工具已发布不表示数据在线、时段有数或口径已确认。',
 'unknown_arguments': '未在该工具 input_schema.properties 中声明的顶层参数，在 additionalProperties 不是 true '
                      '时于处理函数之前拒绝。不丢弃，也不改写后执行。唯一建议只在大小写相同，或编辑距离恰好为 1 '
                      '且只有一个候选时给出。多个候选时说明没有唯一改法，并列出这些候选。合法参数名来自 describe_gateway_contract 的 '
                      'input_schema.properties。',
 'contract_time': 'contract_updated_at 是本实例对外契约的发布时间。它只在工具说明、参数或输出 '
                  'Schema、提供方选择、运行规则变化时更新。普通请求和业务数据变化不更新。比较时调用 check_gateway_contract，不要用 '
                  'queried_at。读取失败不是契约未变化。',
 'contracts': '工具输入、输出、执行流程与引用语义以对应提供方和工具契约为准，网关不定义统一业务状态或调用顺序。',
 'provider_descriptions': '发现结果组合网关公共规则与各可见提供方声明的self_description。业务说明只适用于声明方；缺失声明保持未知。',
 'exploration_navigation': '按已发布工具声明的exploration_entrypoints选择入口；具体探索步骤、参数来源和结果解释以该提供方契约为准。'}
    if revision is not None:
        rules['selection_policy_revision'] = revision
    return rules


def full_contract_rules():
    return [
        '复用当前授权视图的目录及同版本契约缓存；按握手声明发现工具。',
        '全部已发布工具在当前网关会话调用，完整标识来自发现结果。',
        published_runtime_rules()['provider_descriptions'],
        published_runtime_rules()['contracts'],
        published_runtime_rules()['contract_sections'],
        published_runtime_rules()['contract_time'],
        '跨提供方组合前核对身份、来源和语义；未声明兼容性保持未知。',
    ]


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
            'self_description': deepcopy(entry['metadata'].get('self_description')),
            'preference': [level for level in LEVEL_PREFERENCE if level in entry['levels']],
            'fallback': [{'order': order, 'tools': sorted(tools)} for order, tools in sorted(entry['fallback'].items())],
        })
    return {
        'relations': {item['id']: item['relation'] for item in admitted},
        'levels': [dict(item) for item in TOOL_LEVELS],
        'preference_order': list(LEVEL_PREFERENCE),
        'meaning': SELECTION_MEANING,
        'admitted': admitted,
    }


def _provider_relation(provider_id, metadata):
    relation = {}
    for key in ('role', 'coexistence', 'access', 'extends', 'same_data'):
        if key in metadata and metadata.get(key) is not None:
            relation[key] = metadata[key]
    if relation.get('role') == '扩展':
        relation['mark'] = '扩展'
    return relation


def _public_metadata(metadata):
    if metadata is None:
        return None
    internal = {'mcp_refresh', 'mcp_service_id', 'mcp_adapter'}
    return {key: deepcopy(value) for key, value in metadata.items() if key not in internal}


class RegisteredContracts:
    def __init__(self, runtime, platform_tools, contract_updated_at=None):
        from .controlled_read import binding_contract
        self.runtime = runtime
        self.platform_concepts = platform_concepts()
        self.platform = {t.name: t for t in platform_tools}
        self.contract_updated_at = contract_updated_at
        self.revision = hashlib.sha256(json.dumps({'catalog': runtime.catalog(), 'tools': {
            n: {'input': t.definition.input_schema, 'output': t.definition.output_schema, 'contract': t.contract,'metadata':t.metadata,'provider_metadata':t.provider_metadata,
                'operation': getattr(t, 'operation', {}) or {}, **binding_contract(t),
                'execution':{'kind':t.definition.execution.kind,'target':t.definition.execution.target,'environment_id':t.definition.execution.environment_id}}
            for n, t in runtime.tools.items()}, 'schemas': runtime.schemas, 'concepts': runtime.concepts,
            'platform_tools': {n:{'input':t.inputSchema,'output':t.outputSchema,'description':t.description} for n,t in self.platform.items()},
            'platform_concepts': self.platform_concepts, 'runtime_rules': self.runtime_rules(), 'guide_rules': full_contract_rules()}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def runtime_rules(self, revision=None):
        from .derived_trial import SLICE_TOOL_NAMES, SLICE_VIEW_GUIDANCE
        rules = published_runtime_rules(revision)
        if SLICE_TOOL_NAMES <= self.platform.keys():
            rules["slice_views"] = SLICE_VIEW_GUIDANCE
        return rules

    def tool_selection(self, name):
        if name in self.platform:
            return selection_for(name, is_gateway=True)
        tool = self.runtime.tools.get(name)
        if tool is None:
            return selection_for(name)
        provider_id = (tool.provider_metadata or {}).get('provider_id')
        return selection_for(name, provider_id=provider_id, declared=getattr(tool, 'selection', None))

    def describe(self, tool_name=None, concept=None, schema_ref=None, record_type=None, operation=None, provider_id=None, expected_revision=None, section='complete'):
        if section not in {'complete','usage','input_schema','output_schema'}:raise ValueError('Unknown contract section')
        if section!='complete':
            if tool_name is None or any(v is not None for v in (concept,schema_ref,record_type,operation,provider_id)):
                raise ValueError('A contract section requires only tool_name and optional expected_revision')
            from .capability_summary import contract_section
            return contract_section(self,tool_name,section,expected_revision)
        return self._describe_complete(tool_name,concept,schema_ref,record_type,operation,provider_id,expected_revision)

    def _describe_complete(self, tool_name=None, concept=None, schema_ref=None, record_type=None, operation=None, provider_id=None, expected_revision=None):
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
            if 'capability_summary' in contract:
                from .capability_summary import published_summary
                contract['capability_summary'] = deepcopy(published_summary(tool, self.runtime))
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
                    'provider_metadata':_public_metadata(tool.provider_metadata),
                    'metadata':_public_metadata(tool.metadata),
                    'toolset_metadata':_public_metadata(self.runtime.groups[tool.definition.toolset_id].metadata),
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
                **({'self_description': deepcopy(entry['metadata']['self_description'])} if isinstance(entry['metadata'].get('self_description'), dict) else {}),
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
            relation = _provider_relation(provider_id, self.runtime.tools[entries[0][0]].provider_metadata or {})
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
        catalog = self.runtime.catalog().copy()
        from .instance_identity import published_data_environment
        catalog['instance_default_data_environment']=catalog.get('data_environment')
        catalog['data_environment']=published_data_environment(self.runtime)
        catalog['data_environment_scope']='currently published providers; source freshness, coverage and availability require provider evidence'
        if not any(getattr(t.definition.execution,'environment_id',None) is not None and t.definition.execution.environment_id==getattr(self.runtime,'environment_id',None) for name,t in self.runtime.tools.items() if name in self.runtime.published):
            catalog['data_sources']=[]
        groups = []
        for group in catalog['toolsets']:
            if not group.get('enabled'):
                continue
            tools = [name for name in group['tools'] if name in visible]
            if not tools:
                continue
            members = [self.runtime.tools[name] for name in tools]
            registrations = {member.registration_id for member in members}
            group = {**group, 'tools': tools, 'published_tools': list(tools),
                     'providers': sorted({member.provider for member in members}),
                     'metadata': _public_metadata(group.get('metadata')),
                     'registrations': [
                         {**item, 'metadata': _public_metadata(item.get('metadata'))}
                         for item in group.get('registrations', [])
                         if item['registration_id'] in registrations
                     ]}
            group.pop('provider_lifecycle', None)
            for field in ('configured_tools', 'inactive_tools'):
                group[field] = [name for name in group.get(field, []) if name in tools]
            groups.append(group)
        catalog['toolsets'] = groups
        catalog['tool_availability'] = {name: item for name, item in catalog.get('tool_availability', {}).items()
                                        if name in visible and item.get('status') == 'configured'}
        catalog['published_tools'] = [name for name in catalog.get('published_tools', []) if name in visible]
        catalog['configured_tools'] = [name for name in catalog.get('configured_tools', []) if name in visible]
        catalog['unpublished_tools'] = []
        catalog['tool_states'] = {name: state for name, state in catalog.get('tool_states', {}).items() if name in visible}
        levels = self.tool_levels(names)
        from .capability_summary import capability_for
        discovered = {**catalog, 'contract_version': 'toolset/1', 'contract_revision': self.revision,
                'runtime': self.runtime_rules(self.revision),
                'providers': levels['providers'],
                'operations': self.operations(),
                'tool_levels': levels,
                'tools': [{'name': name, 'purpose': self.describe(tool_name=name).get('description', ''),
                           'selection': self.tool_selection(name),
                           **({'capability':capability_for(self.runtime.tools[name],self.revision,runtime=self.runtime),
                               'usage_contract':{'tool':'describe_gateway_contract','arguments':{'tool_name':name,'section':'usage','expected_revision':self.revision}}} if name in self.runtime.tools else {}),
                           'contract': {'tool': 'describe_gateway_contract', 'arguments': {'tool_name': name}}} for name in names],
                'concepts': [{'id': key} for key in sorted(self.runtime.concepts)],
                'schemas': [{'id': key, 'contract': {'tool': 'describe_gateway_contract', 'arguments': {'schema_ref': key}}} for key in sorted(self.runtime.schemas)],
                'resource': 'gateway://guide'}
        discovered['exploration_entrypoints']=[{**item['capability']['semantics']['exploration'],'tool':item['name'],'provider_id':item['capability'].get('provider_id'),'input_contract':{'tool':'describe_gateway_contract','arguments':{'tool_name':item['name'],'section':'input_schema','expected_revision':self.revision}}} for item in discovered['tools'] if isinstance(item.get('capability',{}).get('semantics',{}).get('exploration'),dict)]
        if getattr(self.runtime, 'access_providers', None) is not None:
            discovered['access'] = {'providers': sorted(self.runtime.access_providers),
                                    'scope': 'provider', 'management': False}
            discovered['runtime'].update(
                admission='providers 只列出当前凭据获授权且已开通的提供方。',
                roles='role 保留实例中的角色；当前授权范围可能不包含主提供方。',
                provider_selection='只使用当前发现列表中的提供方；在获授权提供方内遵循工具层级与选择策略。')
        if self.contract_updated_at is not None:
            discovered['contract_updated_at'] = self.contract_updated_at
        return discovered
