import copy
import unittest

from data_gateway import topology_views


def source_model():
    return {'scope': {'scope_id': 'north', 'name': '北'}, 'selection': {'profile': 'regional', 'min_ac_kv': 330},
            'adapter_version': 'fixture', 'source_snapshot': {'metadata_snapshot': 'test'},
            'quality': {'missing_tables': [], 'blocking_reasons': ['unknown_state']},
            'buses': [{'id': 'n1', 'vn_kv': 500}, {'id': 'n2', 'vn_kv': 220}], 'lines': [],
            'source_records': {
                'stations': [{'ID': 's1', 'NAME': '站1', 'source_table': 'SG_CON_SUBSTATION_B'},
                             {'ID': 's2', 'NAME': '站2', 'source_table': 'SG_CON_SUBSTATION_B'}],
                'lines': [{'ID': 'l', 'NAME': '线', 'START_ST_ID': 's1', 'END_ST_ID': 's2'}],
                'terminals': [{'ID': 'e1', 'LINE_ID': 'l', 'ST_ID': 's1'}, {'ID': 'e2', 'LINE_ID': 'l', 'ST_ID': 's2'}],
                'equipment': {'busbars': [{'ID': 'b', 'ST_ID': 's1'}],
                              'breakers': [{'ID': 'sw', 'ST_ID': 's1'}],
                              'transformers': [{'ID': 't', 'ST_ID': 's1'}],
                              'windings': [{'ID': 'w1', 'TRANSFM_ID': 't', 'ST_ID': 's1'},
                                           {'ID': 'w2', 'TRANSFM_ID': 't', 'ST_ID': 's1'}],
                              'loads': [{'ID': 'load', 'ST_ID': 's2'}]},
                'topology': [{'ID': 'e1', 'FIRST_NODE_ID': 'n1'}, {'ID': 'e2', 'FIRST_NODE_ID': 'n2'},
                             {'ID': 'b', 'FIRST_NODE_ID': 'n1'},
                             {'ID': 'sw', 'FIRST_NODE_ID': 'n2', 'SECOND_NODE_ID': 'n1'},
                             {'ID': 'w1', 'FIRST_NODE_ID': 'n1', 'SECOND_NODE_ID': 'n1'},
                             {'ID': 'w2', 'FIRST_NODE_ID': 'n2'}],
                'nodes': [{'ID': 'n1'}, {'ID': 'n2'}], 'parameters': {}}}


class ElectricalStructureTests(unittest.TestCase):
    def project(self, model=None):
        from data_gateway.electrical_structure import source_structure
        return source_structure(model or source_model(), 'fixture')

    def test_ports_preserve_slots_and_do_not_guess_roles_or_switch_positions(self):
        data = self.project()
        sw = next(x for x in data['devices'] if x['legacy_object_ref'] == 'breakers:sw')
        ports = [p for p in data['ports'] if p['device_id'] == sw['id']]
        self.assertEqual({p['source_slot'] for p in ports}, {'FIRST_NODE_ID', 'SECOND_NODE_ID'})
        self.assertTrue(all(p['role'] is None and p['sequence'] is None for p in ports))
        self.assertTrue(all(p['identity_origin'] == 'derived_incidence' for p in ports))
        self.assertEqual(sw['switch_position']['value'], 'unknown')
        self.assertFalse(sw['switch_position']['verified'])
        first = next(p for p in ports if p['source_slot'] == 'FIRST_NODE_ID')
        connection = next(c for c in data['connections'] if c['port_id'] == first['id'])
        node = next(n for n in data['connectivity_nodes'] if n['id'] == connection['connectivity_node_id'])
        self.assertEqual(node['source_ref']['object_id'], 'n2')

    def test_duplicate_slots_missing_connections_and_winding_membership_are_explicit(self):
        data = self.project()
        winding = next(x for x in data['devices'] if x['legacy_object_ref'] == 'windings:w1')
        self.assertEqual(len([p for p in data['ports'] if p['device_id'] == winding['id']]), 2)
        self.assertIn('duplicate_node_slots', {i['code'] for i in data['issues']})
        self.assertIn('device_topology_missing', {i['code'] for i in data['issues']})
        relations = [r for r in data['device_relations'] if r['kind'] == 'winding_membership']
        self.assertEqual(len(relations), 2)
        self.assertTrue(all(r['electrical_connection'] is False for r in relations))

    def test_source_terminal_and_cross_station_node_keep_evidence(self):
        data = self.project()
        terminals = [p for p in data['ports'] if p['identity_origin'] == 'source_terminal']
        self.assertEqual({p['source_ref']['object_id'] for p in terminals}, {'e1', 'e2'})
        node = next(n for n in data['connectivity_nodes'] if n['source_ref']['object_id'] == 'n2')
        self.assertEqual(node['ownership']['status'], 'conflict')
        self.assertEqual(len(node['ownership']['station_refs']), 2)

    def test_content_revision_is_path_independent_and_changes_with_raw_connection(self):
        from data_gateway.electrical_structure import model_baseline
        m = source_model()
        a = model_baseline(m, 'fixture')
        m['source_identity'] = {'/different/local/path': [1, 2, 3]}
        self.assertEqual(a, model_baseline(m, 'fixture'))
        m['source_records']['topology'][0]['FIRST_NODE_ID'] = 'n2'
        self.assertNotEqual(a['model_revision'], model_baseline(m, 'fixture')['model_revision'])

    def test_duplicate_topology_rows_are_not_overwritten(self):
        m = source_model()
        m['source_records']['topology'].append({'ID': 'sw', 'FIRST_NODE_ID': 'n1'})
        data = self.project(m)
        self.assertIn('ambiguous_topology_rows', {x['code'] for x in data['issues']})
        sw = next(x for x in data['devices'] if x['legacy_object_ref'] == 'breakers:sw')
        self.assertEqual(len([p for p in data['ports'] if p['device_id'] == sw['id']]), 3)

    def test_external_station_identity_and_missing_line_terminals_are_preserved(self):
        m = source_model()
        m['source_records']['stations'] = m['source_records']['stations'][:1]
        m['source_records']['lines'].append({'ID':'unwired','START_ST_ID':'s1','END_ST_ID':'outside'})
        data = self.project(m)
        external = next(p for p in data['ports'] if p['source_ref']['object_id']=='e2')
        self.assertEqual(external['source_station_ids'], ['s2'])
        self.assertEqual(external['station_refs'], [])
        self.assertIn('line_terminals_incomplete', {i['code'] for i in data['issues']})
