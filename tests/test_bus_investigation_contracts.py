import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from copy import deepcopy

from data_gateway.instance_context import InstanceContext
from data_gateway.registration_contract import validate_contract
from epri_service_bus import implementation

ROOT = Path(__file__).resolve().parents[1] / 'src/data_gateway/assets/toolsets/defaults'
SERVICE = 'dcloud.bigdata.measure.ConMeasureHis'
REQUEST = {'ids':[{'sgDevId':'grid'}], 'measType':'metric', 'startTime':'2021-07-15T00:00:00+08:00', 'endTime':'2021-07-15T00:15:00+08:00', 'interval':1, 'timeSpace':15, 'dataType':0}


class BusContractsTests(unittest.TestCase):
    def test_generated_contracts_match_signatures(self):
        documents = [validate_contract(json.loads(p.read_text())) for p in ROOT.glob('epri_*.json')]
        self.assertEqual(len(documents), 9)
        items = [item for document in documents for item in document['tools']]
        self.assertEqual({item['name'] for item in items}, set(implementation.INVESTIGATION_NAMES))
        self.assertEqual(len(items), 50)
        for item in items:
            tool = implementation.make_tool(getattr(implementation, item['name']), item['name'])
            self.assertEqual(item['input_schema'], tool.parameters)
            self.assertEqual(item['output_schema'], tool.fn_metadata.output_schema)
            self.assertFalse(item['input_schema']['additionalProperties'])

    def test_exploration_groups_and_parameters(self):
        groups = {p.stem: json.loads(p.read_text()) for p in ROOT.glob('epri_*.json')}
        expected = {
            'epri_test_measurements': {'plan_measurement_exploration', 'read_measurement_exploration_coverage'},
            'epri_measurement_statistics': {'overview_measurements'},
            'epri_measurement_similarity': {'profile_measurement_patterns'},
        }
        for group, names in expected.items():
            members = {item['name']: item for item in groups[group]['tools']}
            self.assertTrue(names <= members.keys())
            for name in names:
                self.assertFalse(members[name]['annotations']['idempotentHint'])
        params = {item['name']: item['input_schema'] for group in groups.values() for item in group['tools']}
        self.assertEqual(params['profile_measurement_patterns']['properties']['max_work']['default'], 2000000)
        self.assertEqual(params['plan_measurement_exploration']['required'], ['query_refs'])

    def test_new_computations_publish_structured_option_schemas(self):
        from jsonschema import Draft202012Validator, ValidationError
        cases=[('derive_measurements', {'dataset_refs':['a','b'],'options':{'operation':'arbitrary_code','object_map':[],'mapping_evidence':'x'}}),
               ('aggregate_measurements', {'dataset_refs':['a'],'options':{'group_map':{'a':'g'},'mapping_evidence':'x','bucket_seconds':0}}),
               ('compare_measurement_periods', {'dataset_ref':'a','baseline_ref':'b','options':{'baseline_offset_seconds':86400}})]
        for name,args in cases:
            schema=implementation.make_tool(getattr(implementation,name),name).parameters
            with self.subTest(name=name),self.assertRaises(ValidationError):
                Draft202012Validator(schema).validate(args)

    def test_real_bound_calls_and_provider_namespaces(self):
        async def run(host):
            doc = json.loads((ROOT/'epri_test_measurements.json').read_text())
            tools = implementation.load(host, doc)
            target = 'epri_service_bus.implementation:prepare_measurement_query'
            arguments = {'service': SERVICE, 'method':'PwrgridConMeasure', 'request':REQUEST}
            prepared = await tools[target].run(arguments)
            self.assertEqual(prepared['status'], 'ok', prepared)
            query_ref = prepared['data']['query_ref']
            with self.assertRaises(Exception):
                await tools[target].run({**arguments, 'unexpected': True})
            other = deepcopy(doc)
            other['metadata']['provider_id'] = 'other-provider'
            other_tools = implementation.load(host, other)
            fetch = other_tools['epri_service_bus.implementation:fetch_measurements']
            rejected = await fetch.run({'query_ref':query_ref})
            self.assertEqual(rejected['status'], 'error')
            self.assertEqual(rejected['gaps'][0]['reason'], 'invalid_arguments')
            self.assertIsNot(host.resource('epri-service-bus', lambda: None), host.resource('other-provider', lambda: None))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)/'gateway.json'
            path.write_text(json.dumps({'measurement':{'mode':'dubbo_diagnostic'},'limits':{'cache_path':None}}))
            asyncio.run(run(InstanceContext.from_file(path)))

    def test_production_only_source_enables_analysis_without_test_connection(self):
        example=json.loads((ROOT.parents[4]/'config/providers/epri-service-bus.production-measurements.example.json').read_text())
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'gateway.json'
            path.write_text(json.dumps({'measurement':{'mode':'disabled'},'service_bus_models':{'epri-production-models':{'host':'production.invalid','origin':'production','tables':{}}},**example,'limits':{'cache_path':None}}))
            host=InstanceContext.from_file(path)
            bindings={}
            for name in ['epri_measurement_data','epri_measurement_statistics','epri_measurement_quality','epri_test_measurements']:
                bindings.update(implementation.load(host,json.loads((ROOT/(name+'.json')).read_text())))
            for name in ['summarize_measurements','assess_measurement_quality','read_measurement_result','fetch_production_measurements']:
                self.assertEqual(bindings['epri_service_bus.implementation:'+name].meta['data-gateway/availability']['status'],'configured',name)
            self.assertEqual(bindings['epri_service_bus.implementation:fetch_measurements'].meta['data-gateway/availability']['status'],'not_configured')

    def test_default_bus_profile_is_production_only(self):
        config=json.loads((ROOT.parents[4]/'config/gateway.epri.json').read_text())
        self.assertEqual(config['measurement']['mode'],'disabled')
        self.assertTrue(config['service_bus_models'])
        self.assertTrue(config['service_bus_measurements'])
        self.assertFalse(config.get('datasets'))
        self.assertIsNone(config.get('source_metadata'))

if __name__ == '__main__':
    unittest.main()
