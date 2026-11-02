"""Demo capability must be explicit, traceable and actually executable in both SDKs."""
import json
from pathlib import Path
import tempfile
import unittest

from data_gateway.network_model_demo import prepare_demo, export_demo, load_profile


class DemoModelTests(unittest.TestCase):
    def model(self):
        return {'scope':{'scope_id':'north','name':'华北'},'source_snapshot':{'metadata_snapshot':'fixture'},
            'selection':{},'adapter_version':'test','counts':{},
            'quality':{'power_flow_ready':False,'blocking_reasons':['missing_parameters']},
            'buses':[{'id':'n1','vn_kv':500},{'id':'n2','vn_kv':500},{'id':'n3','vn_kv':220}],
            'lines':[{'id':'l','name':'source line','from_node':'n1','to_node':'n2','source':{'LENGTH':'12'},'parameters_verified':False}],
            'source_records':{'equipment':{},'topology':[],'nodes':[],'stations':[]},'excluded':[]}

    def test_demo_is_not_promoted_to_real_readiness(self):
        original=self.model();demo=prepare_demo(original,load_profile(Path('config/business/model-demo.json')))
        self.assertFalse(original['quality']['power_flow_ready'])
        self.assertTrue(demo['quality']['power_flow_ready'])
        self.assertTrue(demo['quality']['demo_only'])
        self.assertFalse(demo['quality']['real_power_flow_ready'])
        self.assertGreater(len(demo['assumptions']),0)
        self.assertEqual(len(demo['islands']),1)
        self.assertTrue(any(x.get('id')=='n3' and x['reason']=='isolated_source_node' for x in demo['omitted']))
        self.assertEqual(len(demo['scenario']['slacks']),1)
        self.assertEqual(demo['source_gaps'],original['quality']['blocking_reasons'])

    def test_both_sdk_exports_run_nontrivial_power_flow_and_optimization(self):
        from data_gateway.model_engines import validate_native
        profile=load_profile(Path('config/business/model-demo.json'))
        for fmt in ['pandapower','pypsa']:
            with tempfile.TemporaryDirectory() as directory:
                demo=prepare_demo(self.model(),profile)
                summary,path=export_demo(demo,fmt,Path(directory))
                result=validate_native(path,fmt,calculate=True)
                self.assertTrue(summary['quality']['demo_only'])
                self.assertTrue(result['power_flow_converged'],result)
                self.assertGreater(result['load_mw'],0)
                self.assertTrue(result['optimization_converged'],result)

    def test_assumed_switches_union_only_equal_voltage_nodes(self):
        m=self.model();m['source_records']['equipment']={'breakers':[{'ID':'sw'}],
            'disconnectors':[{'ID':'dis'}],'ground_disconnectors':[{'ID':'ground'}]}
        m['source_records']['topology']=[{'ID':'sw','FIRST_NODE_ID':'n1','SECOND_NODE_ID':'n2'},
            {'ID':'dis','FIRST_NODE_ID':'n2','SECOND_NODE_ID':'n3'},
            {'ID':'ground','FIRST_NODE_ID':'n1','SECOND_NODE_ID':'n3'}]
        profile=load_profile(Path('config/business/model-demo.json'));profile['isolated_node_policy']='retain'
        demo=prepare_demo(m,profile)
        self.assertEqual(demo['node_map']['n1'],demo['node_map']['n2'])
        self.assertNotEqual(demo['node_map']['n2'],demo['node_map']['n3'])
        self.assertTrue(any(x['reason']=='switch_voltage_mismatch' for x in demo['omitted']))
        self.assertTrue(any(x['field']=='ground_switch_state' for x in demo['assumptions']))
