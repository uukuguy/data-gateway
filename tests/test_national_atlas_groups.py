import json

import pytest

from epri_national_dispatch_bus.operations import NationalBus
from epri_national_dispatch_bus.data_atlas import extract_metric_facets
from epri_national_dispatch_bus.directory_catalog import DirectoryCatalog, normalized

WINDOW = dict(start_time='2026-12-01T00:00:00+08:00', end_time='2026-12-08T00:00:00+08:00')


def page(rows):
    return dict(rows=rows, codes=[{} for _ in rows], reported_count=len(rows), next_page=None)


@pytest.fixture
def bus(tmp_path, monkeypatch):
    bus = NationalBus(dict(url='http://fixture', source_fingerprint='test', state_path=str(tmp_path)),
                      call=lambda *_: pytest.fail('unexpected source access'))
    monkeypatch.setattr(bus, 'search_directory', lambda *a, **kw: page([
        dict(OBJ_ID='1101', NAME_CHN='有功功率', MEAS_ID='00002001', TABLE_NAME_ENG='SG_DEV_GENERATOR_B')]))
    return bus


def plant(bus, size, corrupt=False):
    def model(domain, table, columns, **kwargs):
        assert kwargs['access_mode'] == 'source'
        if table == 'SG_CON_PLANT_B':
            return page([dict(ID='0111000001', NAME='甲电厂')])
        assert kwargs['filters'] == {'ST_ID': '0111000001'}
        return page([dict(ID=f'1101{i:06}', NAME=f'{i}号机', ST_ID='0111000002' if corrupt and not i else '0111000001')
                     for i in range(size)])
    bus.query_model_records = model
    return bus.discover('有功功率', '发电机', plant_name='甲电厂', **WINDOW)


def test_plant_batches(bus):
    result = plant(bus, 11)
    assert [len(a['arguments']['object_ids']) for a in result['next_actions']] == [10, 1]
    assert all(a['arguments']['end_time'] == WINDOW['end_time'] for a in result['next_actions'])
    assert not result['object_group']['requested_window_verified']
    assert not plant(bus, 8, True)['next_actions']


def test_names(bus):
    bus.query_model_records = lambda *a, **kw: page([dict(ID='1101000001', NAME='同机')])
    assert bus.discover('有功功率', '发电机', object_names=['甲','乙'], **WINDOW)['object_group']['state']=='group_identity_conflict'
    with pytest.raises(ValueError):
        bus.discover('有功功率', '发电机', object_names=['甲','甲'], **WINDOW)


def test_migrate_both_generations(bus):
    catalog = bus.directory_catalog()
    item = normalized('metrics', dict(OBJ_ID='0401', MEAS_ID='12345678', NAME_CHN='正向限额（日前）'), {})
    with catalog.db() as db:
        db.execute("DELETE FROM settings WHERE key='facet_version'")
        db.execute("INSERT INTO targets(key,active,staging) VALUES('dictionary:metrics','a','b')")
        for gen in ['a','b']:
            db.execute("INSERT INTO records VALUES('dictionary:metrics',?,'one',?)",(gen,json.dumps(item)))
    with DirectoryCatalog(bus).db() as db:
        assert [tuple(r) for r in db.execute("SELECT generation,json_extract(payload,'$.facets.temporal_tag') FROM atlas_metrics ORDER BY generation")] == [('a','limit'),('b','limit')]


def test_scope_and_trade():
    def facets(name):
        return extract_metric_facets(dict(NAME_CHN=name), {})
    assert facets('全社会用电量')['scope_tag'] != facets('全口径发受电力')['scope_tag']
    assert facets('现货限额买入电量')['temporal_tag']=='constrained_trade'
    assert facets('直调口径风电')['scope_tag'] != facets('并网口径风电')['scope_tag']


def test_missing_topology_field(bus):
    bus.search_directory = lambda *a, **kw: page([])
    result = bus.discover('省间通道')
    assert len(result['gaps']) == 3
    assert [a['tool'] for a in result['next_actions']] == ['search_national_directory']


def test_source_groups_do_not_mix_history_and_lookup(bus, monkeypatch):
    atlas = bus.measurements().binding_atlas

    def choice(fingerprint, method, oid, metric, preferred):
        if oid.endswith('02'):
            return dict(candidates=[])
        return dict(user_confirmation_recommended=False, candidates=[dict(
            data_source_id='a' if oid.endswith('00') else 'b',
            status='verified_non_empty', verification_fresh=True, catalog_changed=False)])

    monkeypatch.setattr(atlas, 'build_data_source_choice_point', choice)
    result = plant(bus, 4)
    batches = {a['arguments'].get('data_source_id'): a['arguments']['object_ids']
               for a in result['next_actions']}
    assert batches == {'a': ['1101000000'], 'b': ['1101000001', '1101000003'], None: ['1101000002']}
    assert not result['object_group']['requested_window_verified']


def test_partial_members_block_whole_group(bus):
    def model(*args, **kwargs):
        if kwargs['filters']['NAME'] == '乙':
            return page([])
        return page([dict(ID='1101000001', NAME='甲')])
    bus.query_model_records = model
    result = bus.discover('有功功率', '发电机', object_names=['甲', '乙'], **WINDOW)
    assert result['next_actions'] == []
    assert result['object_group']['members'][1]['missing_inputs'] == ['unique_object_identity']


def test_extra_facets_and_structural_markers():
    from epri_national_dispatch_bus.data_atlas import table_family
    row = extract_metric_facets(dict(NAME_CHN='反向限额（中长期）'), {})
    assert row['direction_tag'] == 'reverse' and row['horizon_tags'] == ['中长期']
    assert row['quantity_tag'] == '限额' and row['temporal_tag'] == 'limit'
    assert 'hydrology' in extract_metric_facets(dict(NAME_CHN='出库流量'), {})['domain_tags']
    assert extract_metric_facets(dict(NAME_CHN='荷电状态', DESCR='有功功率'), {})['quantity_tag'] == '荷电状态'
    assert extract_metric_facets(dict(NAME_CHN='正向反向限额'), {})['direction_tag'] is None
    assert table_family('SG_CON_GRID_H15_RUN_2026') == '_H15_'
    assert table_family('SG_CON_GRID_H1_MEA_2026') == '_H1_MEA_'
    assert table_family('SG_CON_GRID_B_INFO') == '_B_'


def test_province_ancestry_and_direction():
    from epri_national_dispatch_bus.topology import summarize, province
    grids = {'a': (1003,None,'甲'), 'b': ('省级',None,'乙'), 'x': (1004,'a','市'),
             'cycle': (1005,'cycle','环'), 'r': (1002,'a','区')}
    assert province('cycle', grids) is None and province('r', grids) is None
    stations = {'1':'x','2':'b'}
    ac = [dict(START_ST_ID='1', END_ST_ID='2'), dict(START_ST_ID='2', END_ST_ID='1'),
          dict(START_ST_ID='2', END_ST_ID='3')]
    summary = summarize(grids, stations, ac, [dict(SEND_PG='b', RECEIVE_PG='a')])
    assert summary['counts'] == dict(ac_cross_province=2, ac_unresolved=1, dc_cross_province=1)
    assert [(x['names'],x['model_count']) for x in summary['groups']] == [(['甲','乙'],2),(['乙','甲'],1)]


def test_plant_argument_keeps_bank(bus):
    names = []
    def model(*a, **kw):
        names.append(kw['filters']['NAME'])
        return page([])
    bus.query_model_records = model
    r = bus.discover('有功功率', '发电机', object_name='甲电厂左岸', **WINDOW)
    assert names == ['甲左岸电厂']
    assert not r['next_actions']


def test_converter_station_grid_used_for_ac(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from epri_national_dispatch_bus import topology
    models = {
        'SG_CON_PWRGRID_B': [dict(ID=x, NAME=x, LEVEL=1003) for x in ['a','b']],
        'SG_CON_PLANT_B': [], 'SG_CON_HVDCSYS_B': [], 'SG_CON_ES_B': [],
        'SG_CON_CONVERSUBSTATION_B': [dict(ID='converter_station',PG_ID='a')],
        'SG_CON_SUBSTATION_B': [dict(ID='sub',PG_ID='b')],
        'SG_DEV_ACLINE_B': [dict(START_ST_ID='converter_station', END_ST_ID='sub')],
    }
    catalog = SimpleNamespace(db=lambda: nullcontext(SimpleNamespace(execute=lambda *_: None)))
    monkeypatch.setattr(topology, 'active_models', lambda c, db, tabs: dict.fromkeys(tabs,'one'))
    monkeypatch.setattr(topology, 'records', lambda db, versions, t: models[t] if t in versions else [])
    first = topology.local_topology(catalog)
    assert first.pop('groups')[0]['grid_ids'] == ['a','b']
    assert topology.local_topology(catalog)['counts'] == {'ac_cross_province':1}


def test_group_projects_all_members_even_without_source_choices(bus):
    from epri_national_dispatch_bus.directory_projection import project_directory_facts
    data = plant(bus, 8)
    summary = data['group_summary']
    assert summary['total_members'] == summary['resolved_members'] == 8
    facts = project_directory_facts('discover_national_bus', {}, data, bus=bus)
    assert [x['object_ref']['object_id'] for x in facts['objects']] == [x['id'] for x in summary['members']]
    assert not summary['requested_window_verified']


def test_explicit_section_type_and_partial_window(bus):
    assert bus.discover('省间断面','断面')['gaps'][0]['reason'] == 'section_index_unavailable'
    with pytest.raises(ValueError):
        bus.discover('省间断面','断面',object_name='甲')
    for key, missing in [('start_time','end_time'), ('end_time','start_time')]:
        result = bus.discover('有功功率','发电机',plant_name='甲电厂', **{key:WINDOW[key]})
        assert result['object_group']['missing_inputs'] == [missing]
        assert result['object_group']['requested_window'][key] == WINDOW[key]
        assert not result['next_actions']


def test_relative_group_window(bus, monkeypatch):
    from datetime import datetime
    from epri_national_dispatch_bus import operations
    from types import SimpleNamespace
    import epri_national_dispatch_bus.business_navigation as navigation
    seen = {}
    def capture(*args, **options):
        seen.update(options)
        return {}
    monkeypatch.setattr(navigation, 'resolve_object_group', capture)
    def discover(**kwargs):
        return bus.discover('有功功率', '发电机', plant_name='甲电厂', relative_window='近一周', **kwargs)
    for instant, start, end in [('2026-12-31T15:59:59+00:00','2026-12-24','2026-12-31'),
                                ('2026-12-31T16:00:00+00:00','2026-12-25','2027-01-01')]:
        monkeypatch.setattr(operations, 'time', SimpleNamespace(time=lambda: datetime.fromisoformat(instant).timestamp()))
        window = discover()['resolved_window']
        assert window['start_time'] == seen['start_time'] == start+'T00:00:00+08:00'
        assert window['end_time'] == seen['end_time'] == end+'T00:00:00+08:00'
    with pytest.raises(ValueError):
        discover(**WINDOW)
