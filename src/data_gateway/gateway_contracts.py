"""Backend-aware MCP contracts built from the actual tool registry and semantic rules."""
import copy
import hashlib
import json
from pathlib import Path
import jsonschema
from .gateway_semantics import VERSION, CONCEPTS, BINDINGS, ERROR_RECOVERY, concepts_for

SCHEMAS = {'object-ref':'identity','metric-ref':'measurements','route-ref':'plans',
           'structured-query':'tables','electrical-view-v1':'models','electrical-view-v2':'models'}
STRUCTURED_QUERY_TOOLS = frozenset({'prepare_data_query', 'execute_data_query','prepare_bus_query','execute_bus_query'})
NATIVE_SQL_TOOLS = frozenset({'prepare_readonly_sql', 'execute_readonly_sql','prepare_bus_readonly_sql','execute_bus_readonly_sql'})
GLOBAL_TOOLS = frozenset({
    'discover_data_inventory', 'describe_data_table', 'describe_source_table',
    'profile_data_table', 'search_data_catalog', 'check_data_relation',
    'discover_object_catalog', 'discover_region_scopes', 'resolve_region_scope', 'get_region_members',
    'list_region_objects'})
TOOL_LEVELS = (
    {'id': 'gateway', 'title': '网关级', 'order': 0,
     'use': '发现本实例、读取契约。不取业务数据。'},
    {'id': 'business', 'title': '业务工具', 'order': 1,
     'use': '常见业务的快捷入口，保留业务口径；执行成本仍需核验。'},
    {'id': 'provider_global', 'title': '全局工具', 'order': 2,
     'use': '该提供方跨业务的正常入口，用来定位对象、表、字段或服务。'},
    {'id': 'provider_fallback', 'title': '补充入口', 'order': 3,
     'use': '结构化与高级探索入口，按任务表达、证据及执行成本选择，先准备再执行。'},
)
LEVEL_PREFERENCE = ('business', 'provider_global', 'provider_fallback')
# One instance has one 主提供方. Every other admitted provider is marked 扩展.
PROVIDER_RELATIONS = {}  # Relations are declared by each registration.



def selection_for(name, *, provider_id=None, declared=None, is_gateway=False):
    """Tool level is contract content. It does not grant or remove publication."""
    if is_gateway:
        return {'level': 'gateway', 'provider_id': None, 'fallback_order': None}
    declared = declared or {}
    if declared.get('level') in {'business', 'provider_global', 'provider_fallback'}:
        return {'level': declared['level'], 'provider_id': provider_id, 'fallback_order': declared.get('fallback_order')}
    return {'level': 'unspecified', 'provider_id': None, 'fallback_order': None}


def is_provider_global_document(document):
    """A provider's global toolset stays open with that provider."""
    tools = document.get('tools') or []
    if not tools:
        return False
    provider_id = (document.get('metadata') or {}).get('provider_id')
    levels = {selection_for(tool['name'], provider_id=provider_id, declared=tool.get('selection') or {})['level'] for tool in tools}
    return levels == {'provider_global'}
SCHEMA_DIR = Path(__file__).parent/'assets/contracts'


class GatewayContracts:
    def __init__(self, tools, profile):
        self.tools={t.name:t.model_dump(mode='json',exclude_none=True) for t in tools}
        self.profile=profile
        self.revision=hashlib.sha256(json.dumps({'tools':self.tools,'semantics':CONCEPTS,'bindings':BINDINGS,
            'schemas':{s:self._schema(s) for s in SCHEMAS}},sort_keys=True,ensure_ascii=False).encode()).hexdigest()

    @staticmethod
    def _schema(name):
        if name not in SCHEMAS:raise ValueError('Unknown schema; use discover_gateway')
        return json.loads((SCHEMA_DIR/(name+'.json')).read_text())

    @staticmethod
    def lookup(**args):
        return {'tool':'describe_gateway_contract','arguments':args}

    def concepts(self):
        return sorted(set(c for tool in self.tools for c in concepts_for(tool)))

    def tool_selection(self, name):
        gateway = set(self.profile.get('platform_tools') or ())
        known = {tool for group in self.profile.get('toolsets') or () for tool in group.get('tools') or ()}
        if name in gateway:
            return selection_for(name, is_gateway=True)
        if name not in known:
            return selection_for(name)
        if name in STRUCTURED_QUERY_TOOLS:
            return selection_for(name, provider_id='grid-default', declared={'level': 'provider_fallback', 'fallback_order': 1})
        if name in NATIVE_SQL_TOOLS:
            return selection_for(name, provider_id='grid-default', declared={'level': 'provider_fallback', 'fallback_order': 2})
        if name in GLOBAL_TOOLS:
            return selection_for(name, provider_id='grid-default', declared={'level': 'provider_global'})
        return selection_for(name, provider_id='grid-default', declared={'level': 'business'})

    def discover(self):
        return {'contract_version':VERSION,'contract_revision':self.revision,'backend':self.profile['label'],
            'tool_availability':copy.deepcopy(self.profile.get('tool_availability',{})),
            'toolsets':copy.deepcopy(self.profile.get('toolsets', [])),
            'platform_tools':list(self.profile.get('platform_tools', [])),
            'tool_levels': {'levels': [dict(item) for item in TOOL_LEVELS],
                'providers': [{'id': 'grid-default', 'name': '电科院达梦数据库',
                    'preference': list(LEVEL_PREFERENCE),
                    'fallback': [{'order': 1, 'level': 'provider_fallback', 'tools': sorted(STRUCTURED_QUERY_TOOLS)},
                                 {'order': 2, 'level': 'provider_fallback', 'tools': sorted(NATIVE_SQL_TOOLS)}]}],
                'meaning': '业务工具、全局目录与自主查询协同使用；按语义、表达能力及实测成本选择，层级顺序是导航提示，不是强制调用链。'},
            'live_data_verified':False,'publication_basis':self.profile.get('publication_basis','configured_tools'),
            'tools':[{'name':n,'purpose':t.get('description','').split('。')[0],
                      'concepts':concepts_for(n),'selection':self.tool_selection(n),
                      'contract':self.lookup(tool_name=n)} for n,t in self.tools.items()],
            'concepts':[{'id':c,'contract':self.lookup(concept=c)} for c in self.concepts()],
            'schemas':[{'id':s,'contract':self.lookup(schema_ref=s)} for s,c in SCHEMAS.items() if c in self.concepts()],
            'guide':self.lookup(),'resource':'gateway://guide',
            'availability_details':{'tool':'discover_data_capabilities','arguments':{}} if 'discover_data_capabilities' in self.tools else None,
            'composition_policy':'Read tool_levels and actual contracts. Business shortcuts, catalogs and autonomous queries are complementary; choose by semantics, expression and measured execution cost. Prepare expensive queries first. The level order is navigation guidance, not a forced workflow.'}

    def describe(self, tool_name=None, concept=None, schema_ref=None, record_type=None):
        if sum(x is not None for x in (tool_name,concept,schema_ref))>1:
            raise ValueError('Choose one of tool_name, concept, schema_ref')
        if record_type is not None and schema_ref is None:raise ValueError('record_type requires schema_ref')
        if schema_ref is not None:
            if schema_ref not in SCHEMAS or SCHEMAS[schema_ref] not in self.concepts():
                raise ValueError('Schema not available for this backend; use discover_gateway')
            schema=self._schema(schema_ref)
            if record_type is not None:
                if record_type not in schema.get('$defs',{}):raise ValueError('Unknown record_type; inspect the full schema definitions')
                def expand(value, seen=()):
                    if isinstance(value,list):return [expand(v,seen) for v in value]
                    if not isinstance(value,dict):return value
                    if '$ref' in value:
                        ref=value['$ref']
                        if not ref.startswith('#/$defs/') or ref in seen:
                            raise ValueError('Recursive fragment requires the full schema')
                        return expand(schema['$defs'][ref.split('/')[-1]],(*seen,ref))
                    return {k:expand(v,seen) for k,v in value.items()}
                schema={'$schema':schema['$schema'],**expand(schema['$defs'][record_type])}
            return {'schema_ref':schema_ref,'record_type':record_type,'json_schema':schema,'contract_revision':self.revision}
        if concept is not None:
            if concept not in CONCEPTS:raise ValueError('Unknown concept; use discover_gateway')
            return {'id':concept,**copy.deepcopy(CONCEPTS[concept]),
                    'available_tools':[n for n in self.tools if concept in concepts_for(n)],'contract_revision':self.revision}
        if tool_name is not None:
            if tool_name not in self.tools:raise ValueError('Tool not published by this connection; use discover_gateway')
            t=self.tools[tool_name];props=t['inputSchema'].get('properties',{})
            bindings={}
            for parameter in props:
                candidates=BINDINGS.get(parameter,[])
                if parameter=='source_id' and 'measurements' not in concepts_for(tool_name):candidates=[]
                if parameter=='expected_query_ref':
                    expected={'execute_data_query':'prepare_data_query','execute_readonly_sql':'prepare_readonly_sql'}.get(tool_name)
                    candidates=[(n,p) for n,p in candidates if n==expected]
                links=[{'tool':n,'output_path':p} for n,p in candidates if n in self.tools]
                if parameter=='query_ref' and tool_name in {'execute_bus_query','execute_bus_readonly_sql'}:
                    expected='prepare_bus_query' if tool_name=='execute_bus_query' else 'prepare_bus_readonly_sql'
                    links=[{'tool':expected,'output_path':'data.query_ref'}] if expected in self.tools else []
                if links:bindings[parameter]={'candidates':links,'selection':'Select evidence matching required object type, source, revision, time and task; never auto-select first candidate.'}
            schema_refs=[]
            for parameter,ref in [('object_ref','object-ref'),('metric_ref','metric-ref'),('route_ref','route-ref')]:
                if parameter in props:schema_refs.append({'parameter':parameter,**self.lookup(schema_ref=ref)})
            if tool_name in {'prepare_data_query','execute_data_query'}:schema_refs.append({'parameter':'request',**self.lookup(schema_ref='structured-query')})
            outputs=[s for s in SCHEMAS if s.startswith('electrical-view') and tool_name in {'open_network_model_view','read_network_model_view'}]
            return {'name':tool_name,'description':t.get('description'),'selection':self.tool_selection(tool_name),
                    'input_schema':t['inputSchema'],
                    'output_schema':t.get('outputSchema'),'annotations':t.get('annotations'),
                    'contract_revision':self.revision,'concepts':concepts_for(tool_name),
                    'semantic_contracts':{c:copy.deepcopy(CONCEPTS[c]) for c in concepts_for(tool_name)},
                    'input_bindings':bindings,'input_schema_details':schema_refs,
                    'payload_schemas':[self.lookup(schema_ref=s) for s in outputs],
                    'output_contract':{'envelope':'status/data/gaps/provenance/calculation',
                        'payload_shape':'versioned_schema' if outputs else 'tool_specific_and_source_dependent',
                        'schema_precision':'The registered output schema validates the Result envelope. It does not by itself type arbitrary data payloads.',
                        'dynamic_resolution':[{'tool':n,'arguments_require':'Use discovered source identifiers; do not invent table/field names.'} for n in ['describe_data_table','describe_source_table','discover_data_capabilities'] if n in self.tools],
                        'semantics':'Use this tool description, semantic_contracts and returned field descriptors/quality flags. Source record columns and selected query outputs are dynamic.'},
                    'guidance_location':'provenance.agent_guidance; optional valid operations, not a required workflow'}
        return {'contract_version':VERSION,'contract_revision':self.revision,
                'rules':{c:copy.deepcopy(CONCEPTS[c]) for c in ['gateway','identity','time','quality','pagination','performance']},
                'usage':'Discover the current tool inventory, inspect relevant contracts and concepts, discover exact source identities/schema, then compose only when identity/time/unit/version constraints agree.',
                'details':self.discover()['concepts'],
                'response_guidance':'provenance.agent_guidance links contracts and bounded optional next_actions. Business payload data is unchanged.',
                'not_verified':'Availability discovery does not verify live connectivity, records, solver readiness or unrestricted agent reasoning quality.'}

    def guidance(self, name, args, response):
        actions=[]
        def add(tool, arguments, purpose):
            if not isinstance(tool,str) or tool not in self.tools:return
            if self.profile.get('tool_availability',{}).get(tool,{}).get('status')=='not_configured':return
            try:jsonschema.Draft202012Validator(self.tools[tool]['inputSchema']).validate(arguments)
            except jsonschema.ValidationError:return
            action={'tool':tool,'arguments':arguments,'purpose':purpose}
            if action not in actions:actions.append(action)
        data=response.get('data');props=self.tools[name]['inputSchema'].get('properties',{})
        if response.get('status') in {'ok','partial'} and isinstance(data,dict):
            for result_key,input_key in [('next_offset','offset'),('next_cursor','cursor')]:
                if data.get(result_key) is not None and input_key in props:
                    next_args={**args,input_key:data[result_key]}
                    for returned,expected in [('query_ref','expected_query_ref'),('scope_ref','expected_scope_ref'),('plan_id','plan_id')]:
                        if data.get(returned) and expected in props:next_args[expected]=data[returned]
                    add(name,next_args,'next_page; preserve filters and baseline')
            if isinstance(data.get('next_action'),dict):
                raw_record_tools = {
                    'query_source_records', 'execute_data_query', 'execute_readonly_sql',
                    'execute_bus_query', 'execute_bus_readonly_sql', 'read_measurement_result',
                    'query_source_metadata', 'query_operation_records',
                }
                if name not in raw_record_tools:
                    a=data['next_action'];hinted=a.get('tool')
                    # A source payload must not promote provider-fallback or arbitrary SQL/query tools.
                    if (isinstance(hinted,str)
                            and hinted not in (NATIVE_SQL_TOOLS | STRUCTURED_QUERY_TOOLS)
                            and self.tool_selection(hinted).get('level')!='provider_fallback'):
                        add(hinted,a.get('arguments',{}),'suggested_by_result')
                        if actions and data.get('poll_after_seconds'):
                            actions[-1]['not_before_seconds'] = data['poll_after_seconds']
            if data.get('next_page') is not None and 'page_index' in props:
                add(name,{**args,'page_index':data['next_page']},'next_source_page; preserve preparation and page_size')
            if name in {'prepare_bus_query','prepare_bus_readonly_sql'} and data.get('query_ref'):
                add('execute_bus_query' if name=='prepare_bus_query' else 'execute_bus_readonly_sql',{'query_ref':data['query_ref']},'execute reviewed prepared scope; inspect execution_location and budget first')
            if name in {'execute_bus_query','execute_bus_readonly_sql'} and data.get('result_ref'):
                add('read_measurement_result',{'result_ref':data['result_ref'],'limit':100},'read bounded saved result page without reexecuting source')
            if name=='find_business_objects':
                for obj in data.get('objects',[])[:8]:
                    if obj.get('object_ref'):
                        add('get_business_object',{'object_ref':obj['object_ref']},'inspect_selected_identity; names may be ambiguous')
            if name=='get_business_object' and isinstance(data.get('object'),dict) and data['object'].get('object_ref'):
                add('list_object_metrics',{'object_ref':data['object']['object_ref']},'discover_metric_definitions; does not assert data coverage')
            if name=='get_network_model_artifact' and data.get('artifact_ref'):
                add('read_network_model_artifact',{'artifact_ref':data['artifact_ref']},'download_first_chunk; verify complete bytes and sha256')
            if name=='get_network_model_job' and data.get('state')=='succeeded' and data.get('artifact_ref'):
                add('get_network_model_artifact',{'artifact_ref':data['artifact_ref']},'inspect_completed_artifact')
            if name=='open_network_model_view' and data.get('view_ref') and data.get('streams'):
                add('read_network_model_view',{'view_ref':data['view_ref'],'stream':data.get('default_stream')},'read_default_stream')
            if name=='summarize_region_resources':
                for group in data.get('groups', [])[:8]:
                    action = group.get('members_action', {})
                    add(action.get('tool'), action.get('arguments', {}), 'read_exact_primary_classification_members')
            if name=='locate_network_model_objects':
                for result in data.get('results', [])[:8]:
                    for match in result.get('matches', [])[:1]:
                        action = match.get('read_action', {})
                        add(action.get('tool'), action.get('arguments', {}), 'read_located_frozen_structure')
            if name=='read_network_model_view' and data.get('schema')=='gateway-electrical-view/2':
                for r in data.get('records',[])[:8]:
                    if r.get('expand_target'):
                        add('open_network_model_view',{'model_ref':data['model_ref'],'parent_view_ref':data['view_ref'],
                            'expected_model_revision':data['model_revision'],'target':r['expand_target']},'expand_selected_member; inherit schema and selection')
        recovery=[]
        recovery_actions=[]
        if response.get('status') in {'error','unavailable','partial'}:
            for item in response.get('gaps',[]):
                code=item.get('reason','unknown')
                recovery.append({'reason':code, **ERROR_RECOVERY.get(code, {
                    'retry_policy':'unknown',
                    'instruction':'Inspect the gap message and tool contract. Determine the cause before retrying; no automatic recovery is asserted.'})})
                diagnostics=(item.get('scope') or {}).get('diagnostics')
                if isinstance(diagnostics,dict):
                    recovery[-1].update(diagnostics=copy.deepcopy(diagnostics),recommendations=copy.deepcopy(diagnostics.get('recommendations',[])))
            if recovery:
                for action in [self.lookup(tool_name=name), self.lookup(concept='quality')]:
                    if action['tool'] in self.tools:
                        recovery_actions.append(action)
        return {'contract':self.lookup(tool_name=name),'contract_revision':self.revision,
                'recovery':recovery,'recovery_actions':recovery_actions,
                'next_actions':actions[:10],'suggestions_exhaustive':False,
                'composition_is_optional':True,'status_semantics':self.lookup(concept='quality')}
