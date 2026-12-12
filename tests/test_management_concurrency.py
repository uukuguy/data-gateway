import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import httpx
from mcp.types import CallToolResult
from data_gateway.service import Gateway
from data_gateway.server import create_server


class ManagementConcurrencyTests(unittest.TestCase):
    def test_activation_checks_rendered_generation_under_publication_lock(self):
        from test_registration_contract import document

        async def run(root):
            (root/'team.json').write_text(json.dumps(document()))
            config = root/'gateway.json'
            config.write_text(json.dumps({'limits': {'cache_path': None}, 'toolset_sources': ['team.json']}))
            servers = [create_server(Gateway.from_file(config)) for _ in range(2)]

            async def post(server, **payload):
                transport = httpx.ASGITransport(app=server.streamable_http_app())
                async with httpx.AsyncClient(transport=transport, base_url='http://localhost') as client:
                    return await client.post('/admin/toolsets', json=payload)

            first, second = servers
            original = (await post(first, action='catalog')).json()['generation']
            toggle = dict(action='set_activation', provider_id='team')
            offline = await post(second, **toggle, enabled=False, generation=original)
            self.assertEqual(offline.status_code, 200)
            current = offline.json()['generation']
            self.assertNotEqual(current, original)
            stale = await post(first, **toggle, enabled=True, generation=original)
            self.assertEqual(stale.status_code, 409)
            self.assertIn('刷新', stale.json()['error'])
            self.assertNotIn('contract_read', first.toolset_runtime.published)
            refreshed = (await post(first, action='catalog')).json()
            self.assertEqual(refreshed['generation'], current)
            self.assertFalse(refreshed['toolsets'][0]['provider_enabled'])
            invalid = await post(first, **toggle, enabled=True, generation=None)
            self.assertEqual(invalid.status_code, 400)
            online = await post(first, **toggle, enabled=True, generation=current)
            self.assertEqual(online.status_code, 200)
            self.assertIn('contract_read', first.toolset_runtime.published)
            # The same visible state after two changes is still a different publication.
            late = await post(second, action='set_activation', toolset_id='contract_team',
                              enabled=False, generation=original)
            self.assertEqual(late.status_code, 409)
            self.assertIn('contract_read', second.toolset_runtime.published)
            self.assertEqual((await post(second, action='catalog')).json()['generation'], online.json()['generation'])

        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ', {'DATA_GATEWAY_STATE_DIR': str(Path(tmp)/'state')}):
            asyncio.run(run(Path(tmp)))

    def test_slow_verification_does_not_block_catalog(self):
        async def run(root):
            (root/'gateway.json').write_text(json.dumps({'limits':{'cache_path':None},'toolset_sources':[]}))
            from test_registration_contract import document
            (root/'team.json').write_text(json.dumps(document()))
            (root/'gateway.json').write_text(json.dumps({'limits':{'cache_path':None},'toolset_sources':['team.json']}))
            server=create_server(Gateway.from_file(root/'gateway.json'))
            started, release=asyncio.Event(),asyncio.Event()
            async def slow(*args,**kwargs):
                started.set()
                await release.wait()
                return CallToolResult(content=[])
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.streamable_http_app()),base_url='http://localhost') as client:
                with patch.object(server.toolset_runtime,'call',slow):
                    pending=asyncio.create_task(client.post('/admin/toolsets',json={'action':'verify_tool','name':'slow','arguments':{}}))
                    await started.wait()
                    try:
                        response=await asyncio.wait_for(client.post('/admin/toolsets',json={'action':'catalog'}),.3)
                        self.assertEqual(response.status_code,200)
                        changed=await asyncio.wait_for(client.post('/admin/toolsets',json={'action':'set_activation','toolset_id':'contract_team','enabled':False}),.5)
                        self.assertEqual(changed.status_code,200)
                    finally:
                        release.set()
                        await pending
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ',{'DATA_GATEWAY_STATE_DIR':str(Path(tmp)/'state')}):
            asyncio.run(run(Path(tmp)))

    def test_import_preparation_allows_activation_and_rejects_stale_publish(self):
        async def run(root):
            from test_registration_contract import document
            (root/'team.json').write_text(json.dumps(document()))
            (root/'gateway.json').write_text(json.dumps({'data_environment':'synthetic','limits':{'cache_path':None},'toolset_sources':['team.json']}))
            server=create_server(Gateway.from_file(root/'gateway.json'))
            started, release=asyncio.Event(),asyncio.Event()
            async def slow(*args,**kwargs):
                started.set()
                await release.wait()
                return document()
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.streamable_http_app()),base_url='http://localhost') as client:
                with patch('data_gateway.toolset_import.installation_contract',slow):
                    pending=asyncio.create_task(client.post('/admin/toolsets',json={'action':'import_mcp','url':'http://localhost:9999/mcp'}))
                    await started.wait()
                    try:
                        changed=await asyncio.wait_for(client.post('/admin/toolsets',json={'action':'set_activation','toolset_id':'contract_team','enabled':False}),.5)
                        self.assertEqual(changed.status_code,200)
                    finally:
                        release.set()
                        response=await pending
                    self.assertEqual(response.status_code,400)
                    self.assertIn('preview again',response.json()['error'])
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ',{'DATA_GATEWAY_STATE_DIR':str(Path(tmp)/'state')}):
            asyncio.run(run(Path(tmp)))

    def test_discovery_and_previews_do_not_block_activation(self):
        for action, target in [('discover','data_gateway.toolset_import.discover'),('refresh_mcp','data_gateway.toolset_import.inspect_mcp'),('preview_mcp_provider','data_gateway.mcp_provider_registration.inspect_mcp')]:
            with self.subTest(action=action):
                async def run(root):
                    from test_registration_contract import document
                    (root/'team.json').write_text(json.dumps(document()))
                    (root/'gateway.json').write_text(json.dumps({'data_environment':'synthetic','limits':{'cache_path':None},'toolset_sources':['team.json']}))
                    server=create_server(Gateway.from_file(root/'gateway.json'))
                    started, release=asyncio.Event(),asyncio.Event()
                    async def slow(*args,**kwargs):
                        started.set()
                        await release.wait()
                        tool={'name':'read','description':'read','inputSchema':{'type':'object'},'outputSchema':None,'annotations':{}}
                        return {'read':tool} if action=='discover' else {'tools':{'read':tool},'server':{'name':'remote'},'descriptor':None}
                    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.streamable_http_app()),base_url='http://localhost') as client:
                        with patch(target,slow):
                            pending=asyncio.create_task(client.post('/admin/toolsets',json={'action':action,'url':'http://localhost:9999/mcp','provider_id':'remote','provider_name':'Remote'}))
                            await started.wait()
                            try:
                                response=await asyncio.wait_for(client.post('/admin/toolsets',json={'action':'set_activation','toolset_id':'contract_team','enabled':False}),.5)
                                self.assertEqual(response.status_code,200)
                            finally:
                                release.set()
                                outcome=await pending
                            self.assertEqual(outcome.status_code,200 if action=='discover' else 400)
                with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ',{'DATA_GATEWAY_STATE_DIR':str(Path(tmp)/'state')}):
                    asyncio.run(run(Path(tmp)))

    def test_provider_maintenance_observes_disable_without_blocking_it(self):
        import threading
        from types import SimpleNamespace
        async def run(root):
            from test_registration_contract import document
            (root/'team.json').write_text(json.dumps(document()))
            (root/'gateway.json').write_text(json.dumps({'limits':{'cache_path':None},'toolset_sources':['team.json']}))
            gateway=Gateway.from_file(root/'gateway.json')
            started, release=threading.Event(),threading.Event()
            def maintain(*args,source_access_allowed,**kwargs):
                started.set()
                release.wait(3)
                return {'allowed':source_access_allowed()}
            gateway._resources={'team':SimpleNamespace(manage_data=maintain)}
            server=create_server(gateway)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.streamable_http_app()),base_url='http://localhost') as client:
                pending=asyncio.create_task(client.post('/admin/toolsets',json={'action':'provider_data','provider_id':'team','operation':'status'}))
                await asyncio.wait_for(asyncio.to_thread(started.wait),1)
                try:
                    response=await asyncio.wait_for(client.post('/admin/toolsets',json={'action':'set_activation','provider_id':'team','enabled':False}),.5)
                    self.assertEqual(response.status_code,200)
                finally:
                    release.set()
                    outcome=await pending
                self.assertFalse(outcome.json()['allowed'])
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ',{'DATA_GATEWAY_STATE_DIR':str(Path(tmp)/'state')}):
            asyncio.run(run(Path(tmp)))
