import math
import unittest
from pathlib import Path
import test_model_demo


class ModelInputTests(unittest.TestCase):
    def source(self):
        return test_model_demo.DemoModelTests().model()

    def scenario(self):
        return {'name':'capstone-case','loads':[{'id':'d','node_id':'n2','p_mw':2.,'q_mvar':.3}],
                'generators':[{'id':'g','node_id':'n1','control':'Slack','p_mw':0.,'q_mvar':0.,
                    'vm_pu':1.01,'p_min_mw':0.,'p_max_mw':20.,'q_min_mvar':-10.,'q_max_mvar':10.,'cost':1.}]}

    def test_scenario_replaces_demo_load_and_keeps_identity(self):
        from data_gateway.network_model_demo import prepare_demo,load_profile
        model=prepare_demo(self.source(),load_profile('config/business/model-demo.json'),scenario=self.scenario())
        self.assertEqual([r['id'] for r in model['scenario']['loads']],['d'])
        self.assertEqual(model['scenario']['loads'][0]['p_mw'],2.)
        self.assertEqual(model['scenario']['slacks'][0]['vm_pu'],1.01)
        self.assertEqual(model['scenario_input']['name'],'capstone-case')
        self.assertFalse(model['quality']['operating_scenario_verified'])

    def test_unknown_node_and_unbalanced_island_rejected(self):
        from data_gateway.network_model_demo import prepare_demo,load_profile
        for node in ['not-a-node','n3']:
            s=self.scenario();s['loads'][0]['node_id']=node
            with self.assertRaisesRegex(ValueError,'node|island'):
                prepare_demo(self.source(),load_profile('config/business/model-demo.json'),scenario=s)
        s=self.scenario();s['generators']=[]
        with self.assertRaisesRegex(ValueError,'Slack'):
            prepare_demo(self.source(),load_profile('config/business/model-demo.json'),scenario=s)

    def test_line_units_and_ambiguous_b(self):
        from data_gateway.network_model_parameters import convert_line
        row=self.source()['lines'][0]
        row['electrical_parameters']={'R':'2','X':'20','C_UF':'0.2','IMAXLONG':'1000'}
        converted,issues=convert_line(row,500,50)
        self.assertFalse(issues)
        self.assertAlmostEqual(converted['c_nf_per_km'],200/12)
        self.assertAlmostEqual(converted['s_nom_mva'],math.sqrt(3)*500)
        row['electrical_parameters'].pop('C_UF');row['electrical_parameters']['B']='0.2'
        _,issues=convert_line(row,500,50)
        self.assertIn('capacitance_semantics_unverified',[x['code'] for x in issues])

    def test_transformer_losses_and_base(self):
        from data_gateway.network_model_parameters import convert_transformer
        raw={'ID':'t','SHORT_CIR_IMPED_A':10,'SHORT_CIR_LOSS_A_KW':50,
             'NOLOAD_LOSS_KW':10,'NOLOAD_CURRENT':.1,'CONNECTION_GROUP':'YNd11'}
        w=[{'MVA_RATE':100,'V_RATE':500},{'MVA_RATE':100,'V_RATE':220}]
        rows,issues=convert_transformer('t',['n1','n3'],w,raw,{'tap_ratio':1.02})
        self.assertFalse(issues)
        self.assertAlmostEqual(rows[0]['r_pu'],.0005)
        self.assertAlmostEqual(math.hypot(rows[0]['r_pu'],rows[0]['x_pu']),.1)
        self.assertEqual(rows[0]['shift_degree'],330)
        raw['SHORT_CIR_LOSS_A']=1
        _,issues=convert_transformer('t',['n1','n3'],w,raw,{'tap_ratio':1.02})
        self.assertIn('conflicting_loss_units',[x['code'] for x in issues])

    def test_scenario_contract_rejects_nonfinite_unknown_and_limits(self):
        from data_gateway.model_scenario import normalize_scenario
        for change in [{'p_mw':float('nan')},{'p_mw':True},{'unexpected':1}]:
            s=self.scenario();s['loads'][0].update(change)
            with self.assertRaises(ValueError):normalize_scenario(s)
        s=self.scenario();s['generators'][0]['p_max_mw']=-1
        with self.assertRaises(ValueError):normalize_scenario(s)

    def test_readiness_is_purpose_specific_and_data_driven(self):
        from data_gateway.network_model_readiness import evaluate_readiness
        q=evaluate_readiness(self.source(),None,{'lines':{},'transformers':{},'issues':[]})
        self.assertTrue(q['readiness']['topology']['ready'])
        self.assertFalse(q['readiness']['ac_power_flow']['ready'])
        self.assertTrue(q['checks'])

    def ready_source(self):
        m=self.source()
        m['lines'][0]['electrical_parameters']={'R':2.,'X':20.,'C_UF':.2,'IMAXLONG':1000.}
        return m

    def test_strict_complete_inputs_export_and_calculate_both_formats(self):
        from data_gateway.network_model_demo import prepare_demo,load_profile,export_demo
        from data_gateway.model_engines import validate_native
        import tempfile
        s=self.scenario();s['equipment']=[{'id':'l','in_service':True}]
        m=prepare_demo(self.ready_source(),load_profile('config/business/model-demo.json'),s,strict=True)
        self.assertTrue(m['quality']['power_flow_ready'],m['quality'])
        self.assertFalse(m['quality']['demo_only'])
        self.assertEqual(m['assumptions'],[])
        for fmt in ['pandapower','pypsa']:
            with tempfile.TemporaryDirectory() as d:
                summary,path=export_demo(m,fmt,Path(d))
                result=validate_native(path,fmt,True)
                self.assertTrue(result['power_flow_converged'])
                self.assertTrue(result['optimization_converged'])
                self.assertAlmostEqual(result['load_mw'],2.)

    def test_three_winding_pair_to_star_requires_known_capacity_base(self):
        from data_gateway.network_model_parameters import convert_transformer
        raw={'NOLOAD_LOSS_KW':10,'NOLOAD_CURRENT':.1,'CONNECTION_GROUP':'YNyn0d11'}
        for key in ['B','C','D']:
            raw['SHORT_CIR_IMPED_'+key]=10
            raw['SHORT_CIR_LOSS_'+key+'_KW']=50
        windings=[{'MVA_RATE':100,'V_RATE':v} for v in [500,220,110]]
        rows,gaps=convert_transformer('t',['h','m','l'],windings,raw,{'tap_ratio':1})
        self.assertFalse(gaps)
        self.assertEqual(len(rows),3)
        self.assertAlmostEqual(rows[0]['r_pu']+rows[1]['r_pu'],.0005)
        windings[1]['MVA_RATE']=50
        _,gaps=convert_transformer('t',['h','m','l'],windings,raw,{'tap_ratio':1})
        self.assertIn('short_circuit_test_base_unverified',[x['code'] for x in gaps])

    def test_scenario_states_change_connectivity_and_cache_arguments(self):
        from data_gateway.network_model_demo import prepare_demo,load_profile
        m=self.source();m['source_records']['equipment']={'breakers':[{'ID':'sw'}]}
        m['source_records']['topology']=[{'ID':'sw','FIRST_NODE_ID':'n1','SECOND_NODE_ID':'n2'}]
        s=self.scenario();s['switches']=[{'id':'sw','closed':False}]
        d=prepare_demo(m,load_profile('config/business/model-demo.json'),s)
        self.assertNotEqual(d['node_map']['n1'],d['node_map']['n2'])
        s['equipment']=[{'id':'typo','in_service':False}]
        with self.assertRaisesRegex(ValueError,'Unknown equipment'):
            prepare_demo(m,load_profile('config/business/model-demo.json'),s)

    def test_pq_and_pv_setpoints_survive_both_native_formats(self):
        from data_gateway.network_model_demo import prepare_demo,load_profile,export_demo
        from data_gateway.model_engines import validate_native
        import tempfile
        s=self.scenario()
        s['generators'].append({**s['generators'][0],'id':'pv','node_id':'n2','control':'PV','p_mw':.2,'vm_pu':1.})
        m=prepare_demo(self.ready_source(),load_profile('config/business/model-demo.json'),s)
        for fmt in ['pandapower','pypsa']:
            with tempfile.TemporaryDirectory() as d:
                _,path=export_demo(m,fmt,Path(d))
                result=validate_native(path,fmt,True)
                self.assertTrue(result['power_flow_converged'])
                self.assertTrue(result['optimization_converged'])

    def transformer_source(self,three=False):
        m=self.ready_source();m['buses']=m['buses'][:2]+[{'id':'n3','vn_kv':220}]
        if three:m['buses'].append({'id':'n4','vn_kv':110})
        nodes=['n2','n3','n4'] if three else ['n2','n3']
        volts=[500,220,110] if three else [500,220]
        equipment={'transformers':[{'ID':'t'}],'windings':[{'ID':'w'+str(i),'TRANSFM_ID':'t',
            'MVA_RATE':100,'V_RATE':v} for i,v in enumerate(volts)]}
        m['source_records']['equipment']=equipment
        m['source_records']['topology']=[{'ID':'w'+str(i),'FIRST_NODE_ID':n} for i,n in enumerate(nodes)]
        raw={'ID':'t','NOLOAD_LOSS_KW':10,'NOLOAD_CURRENT':.1,'CONNECTION_GROUP':'YNyn0d0' if three else 'YNyn0'}
        for suffix in ['B','C','D'] if three else ['A']:
            raw['SHORT_CIR_IMPED_'+suffix]=10
            raw['SHORT_CIR_LOSS_'+suffix+'_KW']=50
        m['source_records']['parameters']={'SG_DEV_PWRTRANSFM_P_THRWINDING' if three else 'SG_DEV_PWRTRANSFM_P_EXTEND':[raw]}
        return m

    def test_converted_transformer_native_models_calculate(self):
        from data_gateway.network_model_demo import prepare_demo,load_profile,export_demo
        from data_gateway.model_engines import validate_native
        import tempfile
        for three in [False,True]:
            s=self.scenario();s['loads'][0]['node_id']='n4' if three else 'n3'
            s['equipment']=[{'id':i,'in_service':True} for i in ['l','t']]
            s['transformers']=[{'id':'t','tap_ratio':1.01}]
            model=prepare_demo(self.transformer_source(three),load_profile('config/business/model-demo.json'),s,strict=True)
            self.assertTrue(model['quality']['power_flow_ready'],model['quality'])
            for fmt in ['pandapower','pypsa']:
                with tempfile.TemporaryDirectory() as directory:
                    _,path=export_demo(model,fmt,Path(directory))
                    result=validate_native(path,fmt,True)
                    self.assertTrue(result['power_flow_converged'],result)
                    self.assertTrue(result['optimization_converged'],result)

    def test_missing_thermal_limit_blocks_optimization_not_ac_inputs(self):
        from data_gateway.network_model_demo import prepare_demo,load_profile
        m=self.ready_source();del m['lines'][0]['electrical_parameters']['IMAXLONG']
        s=self.scenario();s['equipment']=[{'id':'l','in_service':True}]
        result=prepare_demo(m,load_profile('config/business/model-demo.json'),s,strict=True)
        self.assertTrue(result['quality']['readiness']['ac_power_flow']['ready'],result['quality'])
        self.assertFalse(result['quality']['readiness']['linear_opf']['ready'])
        self.assertEqual(result['assumptions'],[])

    def test_source_disabled_branch_cannot_be_enabled_by_scenario(self):
        from data_gateway.network_model_demo import prepare_demo,load_profile
        m=self.ready_source();m['lines'][0]['source']['SYS_FLAG']='1'
        s=self.scenario();s['equipment']=[{'id':'l','in_service':True}]
        with self.assertRaisesRegex(ValueError,'disabled'):
            prepare_demo(m,load_profile('config/business/model-demo.json'),s)

    def test_invalid_parameter_is_distinct_from_absent_parameter(self):
        from data_gateway.network_model_parameters import convert_line
        row=self.ready_source()['lines'][0];row['electrical_parameters']['R']=-1
        _,issues=convert_line(row,500,50)
        self.assertEqual(next(r for r in issues if r['field']=='r_ohm')['status'],'invalid')
