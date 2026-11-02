import json
from pathlib import Path
import tempfile
import unittest


class ElementMapTests(unittest.TestCase):
    def test_native_indices_are_not_names_and_missing_source_is_not_invented(self):
        import pandapower as pp
        from data_gateway.model_element_map import element_map
        net=pp.create_empty_network()
        a=pp.create_bus(net,500,index=7,name='n1')
        b=pp.create_bus(net,500,index=29,name='n2')
        pp.create_line_from_parameters(net,a,b,1,.01,.1,0,1,index=45,name='line-source')
        pp.create_load(net,a,p_mw=1,name='scenario-load',index=19)
        model={'buses':[{'id':'n1'},{'id':'n2'}], 'lines':[{'id':'line-source','from_node':'n1','to_node':'n2'}],
               'transformers':[], 'node_map':{'original-a':'n1','original-b':'n1','original-c':'n2'},
               'scenario':{'loads':[{'id':'scenario-load','bus':'n1'}], 'generators':[], 'slacks':[]},
               'source_model':{'source_records':{'equipment':{},'topology':[], 'terminals':[]}},
               'baseline':{'model_ref':'grid:north','model_revision':'revision','source_snapshot_ref':'snapshot','selection_ref':'selection'},
               'artifact_ref':'artifact', 'source_instance':'fixture'}
        result=element_map(model,net,'pandapower','3.4.0')
        buses=[r for r in result['elements'] if r['element_table']=='bus']
        self.assertEqual([r['element_key'] for r in buses],[7,29])
        line=next(r for r in result['elements'] if r['element_table']=='line')
        self.assertEqual(line['element_key'],45)
        self.assertEqual([x['element_key'] for x in line['endpoints']],[7,29])
        self.assertEqual(len(buses[0]['source_refs']),2)
        load=next(r for r in result['elements'] if r['element_table']=='load')
        self.assertEqual(load['origin'],'scenario_created')
        self.assertEqual(load['source_refs'],[])
        self.assertEqual(load['scenario_object_id'],'scenario-load')
        self.assertEqual(result['mapped_elements'],4)
        self.assertEqual(result['artifact_ref'],'artifact')
        json.dumps(result,allow_nan=False)

    def test_three_winding_native_keys_and_endpoints_are_preserved(self):
        import pandapower as pp
        from data_gateway.model_element_map import element_map
        net=pp.create_empty_network()
        ids=[pp.create_bus(net,v,name=n) for n,v in [('a',500),('b',220),('c',110)]]
        pp.create_transformer3w_from_parameters(net,*ids,500,220,110,100,60,40,10,10,10,.1,.1,.1,0,0,source_id='t')
        net.trafo3w.loc[0, 'source_id'] = 't'
        model={'buses':[{'id':n} for n in ['a','b','c']], 'lines':[],
               'source_records':{'equipment':{'transformers':[{'ID':'t'}]},'topology':[],'terminals':[]},
               'baseline':{'model_ref':'grid:north','model_revision':'r'}, 'artifact_ref':'a','source_instance':'fixture'}
        mapping=element_map(model,net,'pandapower','3.4.0')
        trafo=next(r for r in mapping['elements'] if r['element_table']=='trafo3w')
        self.assertEqual([e['role'] for e in trafo['endpoints']],['hv','mv','lv'])
        self.assertEqual(len(trafo['source_refs']),1)
        self.assertEqual(trafo['endpoint_role_basis'],'native_artifact_not_verified_source_terminal_role')

    def test_exported_three_winding_preserves_source_identity_after_roundtrip(self):
        import pandapower as pp
        from data_gateway.network_model_equipment import add_equipment
        net=pp.create_empty_network()
        indices={n:pp.create_bus(net,v,name=n) for n,v in [('a',500),('b',220),('c',110)]}
        model={'buses':[{'id':n,'vn_kv':v} for n,v in [('a',500),('b',220),('c',110)]],
            'source_records':{'equipment':{'transformers':[{'ID':'t'}],
                'windings':[{'ID':'w'+n,'TRANSFM_ID':'t'} for n in ['a','b','c']]},
                'topology':[{'ID':'w'+n,'FIRST_NODE_ID':n} for n in ['a','b','c']]}}
        add_equipment(net,model,'pandapower',indices)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'model.json';pp.to_json(net,path);loaded=pp.from_json(path)
            self.assertIn('source_id',loaded.trafo3w)
            self.assertEqual(loaded.trafo3w.loc[0,'source_id'],'t')
