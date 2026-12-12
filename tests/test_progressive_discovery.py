from copy import deepcopy
from types import SimpleNamespace
import unittest
from test_capability_discovery_sections import fixture
from data_gateway.progressive_discovery import Snapshot, ProtocolError, encode_request, decode_request

class ProgressiveTests(unittest.TestCase):
    def snapshot(self):
        service,tool=fixture();tool.annotations=None
        return Snapshot(service,{'instance_id':'test'},'view'),tool
    def test_catalog_is_light_exact_versions_and_output_state(self):
        snap,tool=self.snapshot();page=snap.catalog({'view':'tools'})
        self.assertEqual(page['entry_tools'], [])
        row=page['items'][0]
        self.assertNotIn('input_schema',row);self.assertNotIn('output_schema',row)
        self.assertEqual(row['output_schema_state'],'declared')
        selected=snap.contracts({'publication_revision':snap.revision,'requests':[{'tool_key':row['tool_key'],'tool_contract_revision':row['tool_contract_revision'],'sections':['input_schema','output_schema']}]})
        self.assertEqual(selected['items'][0]['sections']['input_schema'],tool.definition.input_schema)
        self.assertEqual(selected['items'][0]['sections']['output_schema'],tool.definition.output_schema)
    def test_entry_tools_only_lists_published_preferred_names(self):
        snap, tool = self.snapshot()
        runtime = snap.service.runtime
        previous = tool.definition.name
        tool.definition.name = 'search_gateway_dictionary'
        runtime.tools[tool.definition.name] = runtime.tools.pop(previous)
        runtime.published = {tool.definition.name}
        authorized = Snapshot(snap.service, {'instance_id':'test'}, 'view')
        self.assertEqual(authorized.catalog({'view':'tools'})['entry_tools'], ['search_gateway_dictionary'])

    def test_batch_partial_absent_and_budget(self):
        snap,tool=self.snapshot();tool.definition.output_schema=None
        snap=Snapshot(snap.service,{'instance_id':'test'},'view');row=snap.catalog({'view':'tools'})['items'][0]
        request={'tool_key':row['tool_key'],'tool_contract_revision':row['tool_contract_revision'],'sections':['output_schema']}
        result=snap.contracts({'publication_revision':snap.revision,'requests':[request,{**request,'tool_key':'hidden'}]})
        self.assertEqual(result['status'],'partial');self.assertEqual(result['items'][0]['output_schema_state'],'absent')
        self.assertEqual(result['items'][1]['error']['code'],'tool_not_available')
        with self.assertRaises(ProtocolError):snap.contracts({'publication_revision':snap.revision,'requests':[request]*9})
    def test_page_version_and_view_bound(self):
        snap,tool=self.snapshot();second=deepcopy(tool);second.definition.name='bus__other';second.definition.tool_id='other'
        snap.service.runtime.tools[second.definition.name]=second;snap.service.runtime.published.add(second.definition.name)
        snap=Snapshot(snap.service,{'instance_id':'test'},'view');page=snap.catalog({'view':'tools','limit':1})
        self.assertEqual(len(snap.catalog({'view':'tools','limit':1,'cursor':page['next_cursor'],'publication_revision':snap.revision})['items']),1)
        with self.assertRaises(ProtocolError):snap.catalog({'view':'toolsets','cursor':page['next_cursor'],'publication_revision':snap.revision})
        with self.assertRaises(ProtocolError):snap.catalog({'publication_revision':'old'})
        other=Snapshot(snap.service,{'instance_id':'test'},'other');self.assertNotEqual(other.revision,snap.revision)
    def test_capacity_and_authorized_fingerprint_boundaries(self):
        snap,tool=self.snapshot()
        with self.assertRaises(ProtocolError) as caught:snap.catalog({'limit':51})
        self.assertEqual(caught.exception.code,'capacity_exceeded')
        before=snap.revision
        hidden=deepcopy(tool);hidden.definition.name='hidden';snap.service.runtime.tools['hidden']=hidden
        self.assertEqual(Snapshot(snap.service,{'instance_id':'test'},'view').revision,before)
        hidden.definition.input_schema={'type':'number'}
        self.assertEqual(Snapshot(snap.service,{'instance_id':'test'},'view').revision,before)
        self.assertNotEqual(Snapshot(snap.service,{'instance_id':'other'},'view').revision,before)

    def test_summary_is_stable_across_pages_and_decoupled_from_publication_revision(self):
        snap, tool = self.snapshot()
        second = deepcopy(tool); second.definition.name = 'other'; second.definition.tool_id = 'other'
        snap.service.runtime.tools['other'] = second; snap.service.runtime.published.add('other')
        summary1 = {'version': 'verified-view-summary/1', 'total_verified': 1, 'coverage_by_entity': [{'entity_type': 'substation', 'count': 1}]}
        first = Snapshot(snap.service, {'instance_id': 'test'}, 'view', summary1, 'view-v1', view_search_aliases=['站名', '归哪个省网'])
        page = first.catalog({'view': 'tools', 'limit': 1})
        next_page = first.catalog({'view': 'tools', 'limit': 1, 'cursor': page['next_cursor'], 'publication_revision': first.revision})
        self.assertEqual(page['verified_view_summary'], next_page['verified_view_summary'])
        self.assertEqual(page['views_revision'], 'view-v1')
        self.assertEqual(page['view_search_aliases'], ['站名', '归哪个省网'])
        summary2 = {'version': 'verified-view-summary/1', 'total_verified': 2, 'coverage_by_entity': [{'entity_type': 'substation', 'count': 2}]}
        changed = Snapshot(snap.service, {'instance_id': 'test'}, 'view', summary2, 'view-v2', view_search_aliases=['站名', '归哪个省网', '省网目录'])
        self.assertEqual(first.revision, changed.revision)
        self.assertNotEqual(first.views_revision, changed.views_revision)
        continued = changed.catalog({'view': 'tools', 'limit': 1, 'cursor': page['next_cursor'], 'publication_revision': first.revision})
        self.assertEqual(continued['publication_revision'], first.revision)
        self.assertEqual(continued['views_revision'], 'view-v2')
        self.assertEqual(continued['verified_view_summary'], summary2)
        self.assertEqual(continued['view_search_aliases'], ['站名', '归哪个省网', '省网目录'])
        row = page['items'][0]
        contracts = changed.contracts({'publication_revision': first.revision, 'requests': [{'tool_key': row['tool_key'], 'tool_contract_revision': row['tool_contract_revision'], 'sections': ['input_schema']}]})
        self.assertEqual(contracts['status'], 'ok')
        changed.validate_call(row['name'], {'version': '1', 'access_view_id': 'view', 'expected_publication_revision': first.revision, 'expected_tool_contract_revision': row['tool_contract_revision']})

    def test_dispatch_guard_and_request_codec(self):
        snap,tool=self.snapshot();row=snap.catalog({'view':'tools'})['items'][0]
        meta={'version':'1','access_view_id':'view','expected_publication_revision':snap.revision,'expected_tool_contract_revision':row['tool_contract_revision']}
        snap.validate_call(row['name'],meta)
        with self.assertRaises(ProtocolError):snap.validate_call(row['name'],{**meta,'expected_tool_contract_revision':'old'})
        self.assertEqual(decode_request(encode_request({'view':'tools'})),{'view':'tools'})
        with self.assertRaises(ProtocolError):decode_request('x'*30000)
    def test_snapshot_remains_immutable_and_hidden_changes_do_not_publish(self):
        snap,tool=self.snapshot();row=snap.catalog({'view':'tools'})['items'][0]
        tool.definition.input_schema={'type':'string'}
        request={'publication_revision':snap.revision,'requests':[{'tool_key':row['tool_key'],'tool_contract_revision':row['tool_contract_revision'],'sections':['input_schema']}]}
        self.assertNotEqual(snap.contracts(request)['items'][0]['sections']['input_schema'],tool.definition.input_schema)

class ProgressiveDispatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_stale_binding_never_invokes_handler_and_valid_uses_bound_runtime(self):
        from data_gateway.server import RegisteredToolManager
        from data_gateway.progressive_discovery import EXTENSION
        service,tool=fixture();tool.annotations=None;snap=Snapshot(service,{'instance_id':'test'},'view')
        calls=[]
        async def invoke(name,args):calls.append(name);return {'ok':True}
        service.runtime.call=invoke
        manager=RegisteredToolManager(SimpleNamespace(get_tool=lambda name:None),service.runtime)
        manager.progressive_snapshot=lambda:snap
        row=snap.catalog({'view':'tools'})['items'][0]
        meta={'version':'1','access_view_id':'view','expected_publication_revision':'old','expected_tool_contract_revision':row['tool_contract_revision']}
        context=SimpleNamespace(request_context=SimpleNamespace(meta=SimpleNamespace(model_dump=lambda:{EXTENSION:meta})))
        response=await manager.call_tool(row['name'],{},context=context)
        self.assertTrue(response.isError);self.assertFalse(response.structuredContent['executed']);self.assertEqual(calls,[])
        self.assertEqual(response.structuredContent['gaps'][0]['reason'], 'publication_changed')
        self.assertFalse(response.structuredContent['gaps'][0]['scope']['executed'])
        meta['expected_publication_revision']=snap.revision
        self.assertEqual(await manager.call_tool(row['name'],{},context=context),{'ok':True});self.assertEqual(len(calls),1)

class ProgressiveSDKTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_sdk_first_execution_uses_no_tools_list(self):
        import json,os,sys,tempfile
        from pathlib import Path
        from mcp import ClientSession,StdioServerParameters
        from mcp.client.stdio import stdio_client
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
        from progressive_mcp_client import ProgressiveClient
        class Counted(ClientSession):
            async def send_request(self,request,*args,**kwargs):
                self.methods.append(request.root.method)
                return await super().send_request(request,*args,**kwargs)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);config=root/'gateway.json';config.write_text(json.dumps({'toolset_sources':[],'limits':{'cache_path':None}}))
            env={**os.environ,'DATA_GATEWAY_STATE_DIR':str(root/'state'),'DATA_GATEWAY_AGGREGATE_AUTOSTART':'0','PYTHONPATH':str(Path(__file__).resolve().parents[1]/'src')}
            params=StdioServerParameters(command=sys.executable,args=['-m','data_gateway','--config',str(config),'--transport','stdio'],env=env)
            async with stdio_client(params) as (r,w):
                async with Counted(r,w) as session:
                    session.methods=[];initialized=await session.initialize();client=ProgressiveClient(session,initialized)
                    listing=await client.catalog(view='tools');self.assertEqual(listing['verified_view_summary']['total_verified'], 0);entry=next(t for t in listing['items'] if t['name']=='check_gateway_contract')
                    response=await client.call(entry,{})
                    self.assertFalse(response.isError);self.assertNotIn('tools/list',session.methods)
                    self.assertEqual(session.methods.count('tools/call'),1)
                    before=len(session.methods);await client.load([(entry,['input_schema','output_schema'])]);self.assertEqual(len(session.methods),before)

class ProgressiveClientCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_absent_output_is_not_missing_and_does_not_repeat_probe(self):
        import json,sys
        from pathlib import Path
        from mcp import types
        from data_gateway.progressive_discovery import EXTENSION,decode_request
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
        from progressive_mcp_client import ProgressiveClient
        service,tool=fixture();tool.annotations=None;tool.definition.input_schema={'type':'object'};tool.definition.output_schema=None
        snap=Snapshot(service,{'instance_id':'test'},'view');methods=[]
        class Session:
            async def read_resource(self,uri):
                methods.append('resources/read');op,request=str(uri).removeprefix('gateway://discovery/v1/').split('/')
                response=snap.handle(op,decode_request(request))
                return SimpleNamespace(contents=[SimpleNamespace(text=json.dumps(response))])
            async def send_request(self,request,*args,**kwargs):
                methods.append(request.root.method)
                return types.CallToolResult(content=[types.TextContent(type='text',text='ok')])
        client=ProgressiveClient(Session(),SimpleNamespace(capabilities=SimpleNamespace(experimental={EXTENSION:snap.declaration()})))
        entry=snap.catalog({'view':'tools'})['items'][0]
        await client.call(entry,{});await client.call(entry,{})
        self.assertEqual(methods,['resources/read','tools/call','tools/call'])

class StandaloneReferenceClientTests(unittest.TestCase):
    def test_client_imports_without_gateway_and_codec_matches_protocol(self):
        import builtins,importlib.util
        from pathlib import Path
        from unittest.mock import patch
        from data_gateway.progressive_discovery import encode_request,fingerprint
        path=Path(__file__).resolve().parents[1]/'scripts/progressive_mcp_client.py'
        original=builtins.__import__
        def guarded(name,*args,**kwargs):
            if name=='data_gateway' or name.startswith('data_gateway.'):
                raise ImportError('Reference client must not depend on gateway server')
            return original(name,*args,**kwargs)
        spec=importlib.util.spec_from_file_location('standalone_progressive_reference',path)
        module=importlib.util.module_from_spec(spec)
        with patch('builtins.__import__',guarded):spec.loader.exec_module(module)
        value={'view':'tools','label':'负荷','limit':20}
        self.assertEqual(module.encode_request(value),encode_request(value))
        self.assertEqual(module.fingerprint(value),fingerprint(value))
        with self.assertRaises(ValueError):module.encode_request({'large':'x'*20000})
