import json
from pathlib import Path
import tempfile
import unittest
from data_gateway.package_store import PackageStore

EXAMPLE=Path(__file__).resolve().parents[1]/'examples/business-packages/summer-demo'


class PackageStoreTests(unittest.TestCase):
    def test_install_activation_and_rollback_preserve_versions(self):
        import shutil
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=PackageStore(root/'instance')
            store.install(EXAMPLE)
            self.assertEqual(store.active()['packages'],{})
            with self.assertRaises(ValueError):store.install(EXAMPLE)
            store.activate('example.summer','1.0.0')
            source=root/'new';shutil.copytree(EXAMPLE,source)
            manifest=json.loads((source/'package.json').read_text());manifest['version']='1.1.0'
            (source/'package.json').write_text(json.dumps(manifest));store.install(source)
            self.assertEqual(store.activate('example.summer','1.1.0')['previous_version'],'1.0.0')
            store.activate('example.summer','1.0.0')
            self.assertEqual(store.active()['packages']['example.summer'],'1.0.0')
            self.assertTrue((store.root/'packages/example.summer/1.1.0/package.json').exists())

    def test_conflict_and_path_escape_leave_active_state_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            store=PackageStore(directory);store.install(EXAMPLE)
            with self.assertRaises(ValueError):store.activate('example.summer','1.0.0',reserved_names={'example_peak_load'})
            with self.assertRaises(ValueError):store.activate('../outside','1.0.0')
            self.assertEqual(store.active()['packages'],{})

    def test_selected_version_drives_actual_mcp_results_after_restart(self):
        import shutil
        import anyio
        from mcp.shared.memory import create_connected_server_and_client_session
        from data_gateway.package_candidate import create_candidates
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=PackageStore(root/'instance');store.install(EXAMPLE)
            source=root/'new';shutil.copytree(EXAMPLE,source)
            manifest=json.loads((source/'package.json').read_text());manifest['version']='1.1.0'
            (source/'package.json').write_text(json.dumps(manifest))
            handler=source/'handlers/peak.py';handler.write_text(handler.read_text().replace('1000','2000'))
            store.install(source)
            async def read():
                server=create_candidates(store.selected_directories())
                async with create_connected_server_and_client_session(server) as session:
                    value=await session.call_tool('example_peak_load',{})
                    return value.structuredContent['data']['peak_load_mw']
            for version,expected in [('1.0.0',1000),('1.1.0',2000),('1.0.0',1000)]:
                store.activate('example.summer',version)
                self.assertEqual(anyio.run(read),expected)
