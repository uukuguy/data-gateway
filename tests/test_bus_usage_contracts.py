"""Agent-facing instructions remain aligned with actual registrations."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from data_gateway.registered_contracts import RegisteredContracts
from epri_service_bus.tool_guidance import usage_for

ROOT=Path(__file__).resolve().parents[1]
DEFAULTS=ROOT/'src/data_gateway/assets/toolsets/defaults'

class BusUsageTests(unittest.TestCase):
    def test_all_bus_tools_have_specific_usage_and_separate_test_source(self):
        names=[]
        for path in DEFAULTS.glob('epri_*.json'):
            doc=json.loads(path.read_text())
            if doc['id']=='epri_test_measurements':self.assertFalse(doc['enabled'])
            for tool in doc['tools']:
                names.append(tool['name'])
                self.assertEqual(tool['contract']['usage'],usage_for(doc['id'],tool['name']))
                for key in ['purpose','selection','tool_semantics','reference_rules','performance_rules','failure_rules']:
                    self.assertTrue(tool['contract']['usage'][key],tool['name'])
        self.assertEqual(len(names),50);self.assertEqual(len(set(names)),50)

    def test_generation_preserves_grouping_publication_and_execution(self):
        spec=importlib.util.spec_from_file_location('bus_registration_builder',ROOT/'scripts/build_bus_investigation_contracts.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        for path in DEFAULTS.glob('epri_*.json'):
            before=json.loads(path.read_text());after=module.refresh(deepcopy(before))
            for key in ['id','registration_id','enabled','metadata','title','implementation']:
                self.assertEqual(after[key],before[key])
            for a,b in zip(after['tools'],before['tools']):
                self.assertEqual(a['execution'],b['execution']);self.assertEqual(a['selection'],b['selection'])
                self.assertEqual(a['contract']['capability_summary'], b['contract']['capability_summary'])

    def test_actual_describe_contract_exposes_usage_without_mutation(self):
        doc=json.loads((DEFAULTS/'epri_measurement_events.json').read_text());item=doc['tools'][0]
        definition=SimpleNamespace(name=item['name'],tool_id=item['id'],toolset_id=doc['id'],description=item['description'],
            input_schema=item['input_schema'],output_schema=item['output_schema'],
            execution=SimpleNamespace(kind='local',target=item['execution']['target'],environment_id='production'))
        tool=SimpleNamespace(definition=definition,contract=item['contract'],metadata={},operation={},provider_metadata={'provider_id':'epri-service-bus'},
            selection=item['selection'],provider=doc['provider'],registration_id=doc['registration_id'])
        runtime=SimpleNamespace(catalog=lambda:[],tools={item['name']:tool},schemas={},concepts={},published={item['name']},
            groups={doc['id']:SimpleNamespace(metadata={})})
        response=RegisteredContracts(runtime,[]).describe(tool_name=item['name'])
        self.assertEqual(response['usage'],item['contract']['usage'])
        response['usage']['purpose']='changed'
        self.assertNotEqual(response['usage'],tool.contract['usage'])
