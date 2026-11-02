import json
from pathlib import Path
import tempfile
import unittest
from data_gateway.business_packages import load_package,compare_catalogs


class BusinessPackageTests(unittest.TestCase):
    def write(self,root,**changes):
        manifest={'format_version':1,'package_id':'example.summer','version':'1.0.0','tools':[{'name':'example_peak_load','title':'合成峰值负荷','description':'仅使用合成数据验证','input_schema':{'type':'object','properties':{},'additionalProperties':False},'output_schema':{'type':'object'},'handler':'handlers/peak.py:query','read_only':True}]}
        manifest.update(changes);(root/'package.json').write_text(json.dumps(manifest));return root

    def test_static_check_does_not_execute_handler(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'handlers').mkdir();(root/'handlers/peak.py').write_text('raise RuntimeError("must not execute")')
            package=load_package(self.write(root))
            self.assertEqual(package['package_id'],'example.summer')
            self.assertEqual(len(package['tools']),1)

    def test_collision_and_outside_handler_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);self.write(root)
            with self.assertRaises(ValueError):load_package(root,reserved_names={'example_peak_load'})
            manifest=json.loads((root/'package.json').read_text());manifest['tools'][0]['handler']='../outside.py:query'
            (root/'package.json').write_text(json.dumps(manifest))
            with self.assertRaises(ValueError):load_package(root)

    def test_schema_and_semantic_changes_are_visible(self):
        old=[{'name':'load','title':'负荷','description':'旧口径','input_schema':{'type':'object'},'output_schema':{'type':'object'}}]
        new=[{**old[0],'description':'新口径'}]
        report=compare_catalogs(old,new)
        self.assertEqual(report['changed'],['load'])
        self.assertEqual(report['schema_changed'],[])
        new[0]['input_schema']={'type':'object','required':['region']}
        self.assertEqual(compare_catalogs(old,new)['schema_changed'],['load'])

    def test_candidate_exposes_and_executes_only_package_tools(self):
        import anyio
        from mcp.shared.memory import create_connected_server_and_client_session
        from data_gateway.package_candidate import create_candidate
        root=Path(__file__).resolve().parents[1]/'examples/business-packages/summer-demo'
        async def main():
            server=create_candidate(root)
            async with create_connected_server_and_client_session(server) as session:
                tools=(await session.list_tools()).tools
                self.assertEqual([t.name for t in tools],['example_peak_load'])
                response=await session.call_tool('example_peak_load',{})
                self.assertEqual(response.structuredContent['data']['origin'],'synthetic')
                self.assertEqual(response.structuredContent['data']['peak_load_mw'],1000)
        anyio.run(main)
