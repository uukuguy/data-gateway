import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from test_electrical_structure import source_model
from data_gateway.electrical_structure import object_ref
from data_gateway.electrical_views import FrozenViews


def model():
    m=source_model()
    m['scope']={'scope_id':'three_hua','members':[{'source_grid_id':'a'},{'source_grid_id':'b'}]}
    m['source_records']['grids']=[{'ID':'a','NAME':'A','PARENT_ID':'root'}, {'ID':'b','NAME':'B','PARENT_ID':'root'},
                                 {'ID':'p','NAME':'P','PARENT_ID':'a'}]
    m['source_records']['stations'][0]['PG_ID']='p'
    m['source_records']['stations'][1]['PG_ID']='b'
    return m


class OverviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=FrozenViews(Path(self.tmp.name),30_000_000,60)

    def test_v2_root_grid_station_and_edge_same_baseline(self):
        root=self.store.publish(model(),'fixture',view_schema='gateway-electrical-view/2')
        self.assertEqual(root['default_stream'],'summary_nodes')
        nodes=self.store.read(root['view_ref'],'summary_nodes')['records']
        self.assertEqual({n['name'] for n in nodes},{'A','B'})
        edges=self.store.read(root['view_ref'],'summary_edges')['records']
        self.assertEqual(len(edges),1)
        self.assertEqual(edges[0]['member_count'],1)
        with patch('data_gateway.network_model_source.ModelSource.extract',side_effect=AssertionError('reread')):
            edge=self.store.child(root['view_ref'],edges[0]['expand_target'],root['model_revision'])
            ds=self.store.read(edge['view_ref'],'devices')['records']
            self.assertEqual([d['kind'] for d in ds],['line'])
            grid=self.store.child(root['view_ref'],next(n['expand_target'] for n in nodes if n['name']=='A'),root['model_revision'])
            self.assertEqual(grid['model_revision'],root['model_revision'])
            self.assertEqual(grid['selection_ref'],root['selection_ref'])
            p=next(n for n in self.store.read(grid['view_ref'],'summary_nodes')['records'] if n['name']=='P')
            province=self.store.child(grid['view_ref'],p['expand_target'],root['model_revision'])
            station=next(n for n in self.store.read(province['view_ref'],'summary_nodes')['records'] if n['group_kind']=='station')
            local=self.store.child(province['view_ref'],station['expand_target'],root['model_revision'])
            self.assertGreater(local['streams']['devices']['total_count'],0)
            self.assertGreater(grid['streams']['boundaries']['total_count'],0)
        self.assertFalse(root['electrical_equivalence_performed'])

    def test_v1_remains_eight_streams_and_summary_cursor_is_bound(self):
        old=self.store.publish(model(),'fixture')
        self.assertEqual(len(old['streams']),8)
        new=self.store.publish(model(),'fixture',view_schema='gateway-electrical-view/2')
        self.assertEqual(old['model_revision'],new['model_revision'])
        page=self.store.read(new['view_ref'],'summary_nodes',limit=1)
        self.assertIsNotNone(page['next_cursor'])
        from data_gateway.measurement import SourceError
        with self.assertRaises(SourceError):self.store.read(old['view_ref'],'summary_nodes')
        with self.assertRaises(SourceError):self.store.read(new['view_ref'],'summary_edges',page['next_cursor'])

    def test_missing_endpoint_is_explicit_and_rename_changes_baseline(self):
        m=model();m['source_records']['lines'][0]['END_ST_ID']='outside'
        root=self.store.publish(m,'fixture',view_schema='gateway-electrical-view/2')
        nodes=self.store.read(root['view_ref'],'summary_nodes')['records']
        self.assertTrue(any(n['group_kind']=='external_or_unresolved' for n in nodes))
        edge=self.store.read(root['view_ref'],'summary_edges')['records'][0]
        self.assertFalse(edge['electrical_connectivity_verified'])
        m['source_records']['grids'][0]['NAME']='new'
        updated=self.store.publish(m,'fixture',view_schema='gateway-electrical-view/2')
        self.assertNotEqual(root['model_revision'],updated['model_revision'])

    def test_warm_view_read_is_not_blocked_by_building_another_model(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        root = self.store.publish(model(), 'fixture', view_schema='gateway-electrical-view/2')
        changed = model(); changed['source_records']['lines'][0]['NAME'] = 'different'
        entered, release = threading.Event(), threading.Event()
        original = self.store._memberships
        def slow(*args):
            entered.set(); release.wait(5); return original(*args)
        with patch.object(self.store, '_memberships', side_effect=slow), ThreadPoolExecutor(2) as pool:
            building = pool.submit(self.store.publish, changed, 'fixture', 'gateway-electrical-view/2')
            try:
                self.assertTrue(entered.wait(1))
                reading = pool.submit(self.store.read, root['view_ref'], 'summary_nodes')
                self.assertTrue(reading.result(timeout=.5)['records'])
            finally:
                release.set()
            building.result()


    def test_parallel_members_and_restart_and_expansion_budget(self):
        m=model();m['source_records']['lines'].append({**m['source_records']['lines'][0],'ID':'parallel'})
        root=self.store.publish(m,'fixture',view_schema='gateway-electrical-view/2')
        edge=self.store.read(root['view_ref'],'summary_edges')['records'][0]
        self.assertEqual(edge['member_count'],2)
        restarted=FrozenViews(self.store.root,30_000_000,60)
        node=next(n for n in restarted.read(root['view_ref'],'summary_nodes')['records'] if n['name']=='A')
        from data_gateway.measurement import SourceError
        restarted.max_bytes=1
        with self.assertRaises(SourceError) as caught:
            restarted.child(root['view_ref'],node['expand_target'],root['model_revision'])
        self.assertEqual(caught.exception.reason,'view_budget_exceeded')
        restarted.max_bytes=30_000_000
        child=restarted.child(root['view_ref'],edge['expand_target'],root['model_revision'])
        lines=restarted.read(child['view_ref'],'devices')['records']
        self.assertEqual({d['source_ref']['object_id'] for d in lines},{'l','parallel'})
        self.assertEqual(len(restarted.read(root['view_ref'],'summary_edges')['records']),1)
        absent=restarted.root / 'evicted.sqlite'
        with self.assertRaises(SourceError) as caught:
            restarted._materialize(absent,'missing')
        self.assertEqual(caught.exception.reason,'view_expired')
        self.assertFalse(absent.exists())


class CompositeSourceTests(unittest.TestCase):
    def test_composite_capture_deduplicates_cross_region_line_and_uses_national_profile(self):
        import sqlite3
        import test_network_models as fixtures
        from data_gateway.network_model_source import ModelSource
        fixture=fixtures.NetworkModelsTest('runTest');fixture.setUp();self.addCleanup(fixture.doCleanups)
        with sqlite3.connect(fixture.db) as c:
            c.executescript("""
            INSERT INTO SG_CON_PWRGRID_B VALUES('0101990102','华东电网','0101990100'),('0101990103','华中电网','0101990100');
            UPDATE SG_CON_SUBSTATION_B SET PG_ID='0101990102' WHERE ID='s2';
            INSERT INTO SG_DEV_ACLINE_B VALUES('low','低压候选','s1','s2',1004,'10');
            """)
        source=ModelSource(fixture.backend,fixture.rules,schema='main')
        north=source.extract('north');east=source.extract('east');combined=source.extract('three_hua')
        self.assertEqual(combined['selection']['profile'],'national')
        self.assertEqual(combined['selection']['min_ac_kv'],500)
        self.assertEqual([l['ID'] for l in combined['source_records']['lines']],['l'])
        self.assertEqual(combined['counts']['boundary_lines'],0)
        self.assertGreater(north['counts']['boundary_lines'],0)
        self.assertGreater(east['counts']['boundary_lines'],0)
        self.assertEqual(len(combined['source_records']['grids']),3)
        self.assertEqual(fixture.service.discover()['count'],10)

    def test_v2_schema_inheritance_and_unsupported_calculation_are_explicit(self):
        import test_network_models as fixtures
        from data_gateway.measurement import SourceError
        fixture=fixtures.NetworkModelsTest('runTest');fixture.setUp();self.addCleanup(fixture.doCleanups)
        service=fixture.service
        opened=service.open_view('grid:north',view_schema='gateway-electrical-view/2')
        job=fixture.wait(opened['preparation_ref']);self.assertEqual(job['state'],'succeeded',job)
        root=service.open_view('grid:north',view_schema='gateway-electrical-view/2')
        node=service.read_view(root['view_ref'],'summary_nodes')['records'][0]
        with self.assertRaises(SourceError) as caught:
            service.open_view('grid:north',parent_view_ref=root['view_ref'],target=node['expand_target'],
                              expected_model_revision=root['model_revision'],view_schema='gateway-electrical-view/1')
        self.assertEqual(caught.exception.reason,'revision_mismatch')
        with self.assertRaises(SourceError) as caught:
            service.open_view('grid:north',representation='calculation_bus_branch',view_schema='gateway-electrical-view/2')
        self.assertEqual(caught.exception.reason,'unsupported_schema')

    def test_sparse_voltage_window_advances_across_empty_matches(self):
        import sqlite3,time
        import test_network_models as fixtures
        from data_gateway.network_model_source import ModelSource
        fixture=fixtures.NetworkModelsTest('runTest');fixture.setUp();self.addCleanup(fixture.doCleanups)
        with sqlite3.connect(fixture.db) as c:
            c.executemany('INSERT INTO SG_DEV_ACLINE_B(ID,VOLTAGE_TYPE) VALUES(?,?)',
                          [('a%06d'%i,1008) for i in range(100010)]+[('b%06d'%i,1003) for i in range(11000)]+[('z-last',1003)])
        source=ModelSource(fixture.backend,fixture.rules,schema='main');source.deadline=time.monotonic()+60
        rows=source.rows('SG_DEV_ACLINE_B','VOLTAGE_TYPE',['1003'])
        self.assertEqual({r['ID'] for r in rows},{'l','z-last'}|{'b%06d'%i for i in range(11000)})
        self.assertEqual(len(rows),11002)
