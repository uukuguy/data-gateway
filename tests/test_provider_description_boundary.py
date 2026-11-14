import json
import unittest
from test_capability_discovery_sections import fixture
from data_gateway.registered_contracts import published_runtime_rules, full_contract_rules, _provider_relation
from data_gateway.gateway_contracts import selection_for

class ProviderBoundaryTests(unittest.TestCase):
    def test_platform_rules_have_no_business_workflow(self):
        text=json.dumps([published_runtime_rules(),full_contract_rules()],ensure_ascii=False)
        for term in ['总线后端','list_object_metrics','分钟分辨率','preparing','dataset_ref']:
            self.assertNotIn(term,text)

    def test_no_implicit_provider_or_tool_semantics(self):
        self.assertEqual(_provider_relation('grid-default',{}),{})
        self.assertEqual(selection_for('prepare_bus_query',provider_id='future')['level'],'unspecified')

    def test_visible_provider_description_is_declared_and_removed_when_unpublished(self):
        service,tool=fixture()
        tool.provider_metadata['self_description']={'purpose':'provider-owned purpose','runtime_rules':{'query':'prepare first'}}
        result=service.discover()
        self.assertEqual(result['providers'][0]['self_description']['purpose'],'provider-owned purpose')
        service.runtime.published=set()
        self.assertEqual(service.discover()['providers'],[])

    def test_unknown_provider_does_not_inherit_description(self):
        service,tool=fixture()
        self.assertNotIn('self_description',service.discover()['providers'][0])

    def test_builtin_registrations_match_provider_owned_descriptions(self):
        from pathlib import Path
        from data_gateway.registration_contract import validate_contract
        root=Path(__file__).resolve().parents[1]
        sources={pid:json.loads((root/path).read_text()) for pid,path in {
            'grid-default':'providers/grid-database/src/grid_database/self_description.json',
            'epri-service-bus':'providers/epri-service-bus/src/epri_service_bus/self_description.json'}.items()}
        for path in (root/'src/data_gateway/assets/toolsets/defaults').glob('*.json'):
            doc=json.loads(path.read_text());pid=doc.get('metadata',{}).get('provider_id')
            if pid in sources:
                validate_contract(doc)
                self.assertEqual(doc['metadata']['self_description'],sources[pid],path.name)

    def test_multiple_provider_descriptions_remain_separate_and_change_revision(self):
        from copy import deepcopy
        from data_gateway.registered_contracts import RegisteredContracts
        service,tool=fixture()
        second=deepcopy(tool);second.provider_metadata={'provider_id':'database','self_description':{'purpose':'database'}}
        second.definition.name='database__fetch'
        tool.provider_metadata['self_description']={'purpose':'bus'}
        service.runtime.tools['database__fetch']=second
        service.runtime.published.add('database__fetch')
        providers={p['id']:p for p in service.discover()['providers']}
        self.assertEqual(providers['bus']['self_description']['purpose'],'bus')
        self.assertEqual(providers['database']['self_description']['purpose'],'database')
        from data_gateway.registered_contracts import provider_selection_snapshot
        publication_before=provider_selection_snapshot(service.runtime)
        before=RegisteredContracts(service.runtime,[]).revision
        second.provider_metadata['self_description']['purpose']='changed'
        self.assertNotEqual(before,RegisteredContracts(service.runtime,[]).revision)
        self.assertNotEqual(publication_before,provider_selection_snapshot(service.runtime))
