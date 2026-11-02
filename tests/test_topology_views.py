import unittest
from data_gateway.topology_views import topology_view


class TopologyViewTests(unittest.TestCase):
    def model(self):
        return {'scope':{'scope_id':'north'},'source_snapshot':{'metadata_snapshot':'one'},'source_identity':{'revision':1},
            'selection':{'min_ac_kv':330},'quality':{'blocking_reasons':['unknown_state']},
            'buses':[{'id':'n1','vn_kv':500},{'id':'n2','vn_kv':500}],
            'source_records':{'stations':[{'ID':'s1','NAME':'站1'},{'ID':'s2','NAME':'站2'}],
                'lines':[{'ID':'l','NAME':'线','START_ST_ID':'s1','END_ST_ID':'s2','VOLTAGE_TYPE':1003}],
                'terminals':[{'ID':'e1','LINE_ID':'l','ST_ID':'s1'},{'ID':'e2','LINE_ID':'l','ST_ID':'s2'}],
                'equipment':{'breakers':[{'ID':'sw','NAME':'开关','ST_ID':'s1','VOLTAGE_TYPE':1003}]},
                'nodes':[{'ID':'n1'},{'ID':'n2'}],
                'topology':[{'ID':'e1','FIRST_NODE_ID':'n1'},{'ID':'e2','FIRST_NODE_ID':'n2'},
                            {'ID':'sw','FIRST_NODE_ID':'n1','SECOND_NODE_ID':'n2'}]},'excluded':[]}

    def test_region_groups_by_station_without_electrical_equivalence(self):
        data=topology_view(self.model(),'fixture',level='region')
        self.assertEqual({n['id'] for n in data['nodes']},{'station:s1','station:s2'})
        self.assertEqual(data['edges'][0]['id'],'line:l')
        self.assertFalse(data['electrical_equivalence_performed'])
        self.assertEqual(data['nodes'][0]['expand']['level'],'station')

    def test_omitted_level_returns_unaggregated_equipment_and_stable_ids(self):
        raw=topology_view(self.model(),'fixture')
        detail=topology_view(self.model(),'fixture',level='equipment',selected_object_id='station:s1')
        self.assertIn('breakers:sw',{n['id'] for n in raw['nodes']})
        self.assertIn('breakers:sw',{n['id'] for n in detail['nodes']})
        self.assertIn('node:n1',{n['id'] for n in detail['nodes']})
        self.assertTrue(detail['boundary_object_ids'])

    def test_pages_do_not_silently_drop_nodes_or_edges(self):
        whole=topology_view(self.model(),'fixture',level='region')
        page=topology_view(self.model(),'fixture',level='region',limit=1)
        self.assertEqual(page['total_nodes'],2)
        self.assertEqual(page['next_node_offset'],1)
        other=topology_view(self.model(),'fixture',level='region',limit=1,node_offset=1,
                            expected_view_ref=page['view_ref'])
        self.assertEqual(page['nodes']+other['nodes'],whole['nodes'])
        changed=self.model();changed['source_identity']={'revision':2}
        with self.assertRaises(ValueError):topology_view(changed,'fixture',level='region',expected_view_ref=page['view_ref'])

    def test_station_requires_exact_selection(self):
        with self.assertRaises(ValueError):topology_view(self.model(),'fixture',level='station')
        with self.assertRaises(ValueError):topology_view(self.model(),'fixture',level='station',selected_object_id='station:missing')
        data=topology_view(self.model(),'fixture',level='station',selected_object_id='station:s1')
        self.assertTrue(any(n['kind']=='voltage_level' for n in data['nodes']))
        self.assertIn('line:l',data['boundary_object_ids'])
