import unittest
from data_gateway.toolset_registry import ToolsetRegistry,ToolsetDefinition,ToolDefinition,ExecutionBinding


def tool(identity,group,requires=(),kind='local'):
    return ToolDefinition(identity,identity,group,'fixture',{'type':'object'},{'type':'object'},ExecutionBinding(kind,'fixture'),requires)


class ToolsetRegistryTests(unittest.TestCase):
    def test_zero_external_and_mixed_use_same_registry(self):
        r=ToolsetRegistry();self.assertEqual(r.published(),[])
        r.register(ToolsetDefinition('external','外部',tools=(tool('ext','external',kind='mcp'),)))
        self.assertEqual([t.name for t in r.published()],['ext'])
        r.register(ToolsetDefinition('local','现有',tools=(tool('existing','local'),)))
        r.register(ToolsetDefinition('bus','总线',tools=(tool('native','bus',kind='service_bus'),)))
        self.assertEqual(len(r.published()),3)

    def test_dependency_and_reference_do_not_override_owner_disable(self):
        r=ToolsetRegistry()
        r.register(ToolsetDefinition('objects','对象',tools=(tool('object','objects'),)))
        r.register(ToolsetDefinition('weather','气象',tools=(tool('weather','weather',('object',)),),references=('object',)))
        states=r.states(toolsets={'objects':False},tools={'object':True})
        self.assertEqual(states['object']['reason'],'toolset_disabled')
        self.assertEqual(states['weather']['reason'],'dependency_disabled')
        self.assertEqual(len(r.published()),2)

    def test_collision_and_missing_or_cyclic_dependencies_rejected(self):
        r=ToolsetRegistry();r.register(ToolsetDefinition('a','A',tools=(tool('one','a',('two',)),)))
        with self.assertRaises(ValueError):r.validate()
        r.register(ToolsetDefinition('b','B',tools=(tool('two','b',('one',)),)))
        with self.assertRaises(ValueError):r.validate()
        with self.assertRaises(ValueError):r.register(ToolsetDefinition('c','C',tools=(tool('one','c'),)))
        self.assertNotIn('c',r.toolsets)

    def test_same_environment_accepts_local_and_mcp_tools(self):
        from dataclasses import replace
        r=ToolsetRegistry(environment_id='historical')
        local=replace(tool('existing','local'),execution=ExecutionBinding('local','existing.handler','historical'))
        remote=replace(tool('external','remote'),execution=ExecutionBinding('mcp','epri.read','historical'))
        r.register(ToolsetDefinition('local','现有工具',tools=(local,)))
        r.register(ToolsetDefinition('remote','电科院工具',tools=(remote,)))
        self.assertEqual(len(r.published()),2)

    def test_foreign_or_unspecified_environment_rejected_atomically(self):
        from dataclasses import replace
        r=ToolsetRegistry(environment_id='synthetic')
        for foreign in ('historical','east-production',None):
            binding=ExecutionBinding('service_bus','fixture.read',foreign)
            definition=replace(tool('read','foreign'),execution=binding)
            with self.assertRaises(ValueError):r.register(ToolsetDefinition('foreign','外部',tools=(definition,)))
            self.assertEqual(r.published(),[])
            self.assertEqual(r.toolsets,{})

    def test_same_tool_contract_can_be_installed_in_separate_environments(self):
        from dataclasses import replace
        original=tool('load','operation')
        for environment in ('historical','synthetic'):
            r=ToolsetRegistry(environment_id=environment)
            bound=replace(original,execution=ExecutionBinding('local','load.read',environment))
            r.register(ToolsetDefinition('operation','运行量测',tools=(bound,)))
            self.assertEqual(r.published()[0].input_schema,original.input_schema)
            self.assertEqual(r.published()[0].name,original.name)
