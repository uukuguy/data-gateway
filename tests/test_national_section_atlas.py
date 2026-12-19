from epri_national_dispatch_bus import section_atlas as atlas, topology
from epri_national_dispatch_bus.directory_catalog import normalized


def term(kind, dev, end='', n=1):
    return dict(ID='s', OBJ_TYPE=kind, DEV_ID=dev, END_ID=end, SYMBOL='+', RATIO='1', N=n)


def test_section_members():
    rows = [dict(term('1210','12011','12101',2), AC_LINE_ID='12011'), term('1201','12011'),
            dict(term('1211','12061','12112'), DC_LINE_ID='12061'), term('1210','12011','1210x'),
            term('1206','12062'), term('unknown','12011'), term('1201','12012')]
    result = atlas.classify({'s':dict(NAME='test', MEMBER_COUNT='7')}, rows,
        {'12011':('ac','B','A'), '01501':('dc','C','A'), '12012':('ac','A','A')},
        {'12061':'01501'})
    row, = result['candidates']
    assert row['cross_grid_pairs'] == [('A','B'),('C','A')]
    assert row['member_rows'] == 8 and row['unclassified_rows'] == 3
    assert row['cross_device_count'] == 2 and not row['member_count_matches']
    def key(r):
        return normalized('objects', r, {}, atlas.TABLE)['object_id']
    assert key(rows[0]) != key(rows[1])
    assert key(dict(rows[0], N=9)) == key(rows[0])


def test_pagination(monkeypatch):
    assert atlas.discover(None,1,1)['gaps']
    monkeypatch.setattr(topology,'local_topology',lambda c,sections: dict(candidates=[1,2]))
    catalog = type('Catalog',(),dict(db=True))()
    first = atlas.discover(catalog,1,1)
    assert first['next_actions'][0]['arguments']['choice_page'] == 2
    last = atlas.discover(catalog,2,1)
    assert last['section_summary']['candidates'] == [2] and not last['next_actions']
    assert first['batch_summary']['total_pages'] == 2 and not first['batch_summary']['stop']
    assert last['batch_summary']['stop']
    beyond = atlas.discover(catalog,3,1)
    assert beyond['batch_summary']['stop'] and not beyond['next_actions']


def test_endpoints_require_line_agreement_even_if_codes_look_valid():
    rows = [dict(term('1210','12011','12101'), AC_LINE_ID='12012'),
            dict(term('1211','12061','12112'), DC_LINE_ID=''),
            term('1210','12011','12101')]
    def classify():
        return atlas.classify({'s':dict(NAME='test', GRID_ID='g')},rows,
            {'12011':('ac','A','B'), '01501':('dc','B','A')}, {'12061':'01501'}, {'g':'present'})
    assert classify()['total_candidates'] == 0
    rows.append(term('0150','01501'))
    summary = classify()
    row, = summary['candidates']
    assert row['modes'] == ['dc'] and row['unclassified_rows'] == 3
    assert row['endpoint_issues'] == dict(conflict=1, missing=1, not_checked=1)
    assert summary['member_quality']['missing'] == 1 and row['member_count_status'] == 'missing'
    assert row['manager_status'] == 'present' and not row['operating_area_verified']
    assert not summary['complete_inventory']


def test_top_grid_is_not_operating_area():
    grids = {'a':(1001,None,'A'), 'b':('1001',None,'B'), 'x':(1003,'a','X'),
             'y':(1003,'a','Y'), 'z':(1003,'b','Z'), 'loop':(1002,'loop','A')}
    for pair, expected in [(('x','y'),'same_root'), (('x','z'),'mixed_roots'),
                           (('z','b'),'outside_section_root'), (('x','loop'),'unknown'),
                           (('x','missing'),'unknown')]:
        assert atlas.grid_relation('a',[pair],grids)['grid_relation'] == expected
    assert atlas.grid_relation('loop',[('x','y')],grids)['grid_relation'] == 'unknown'


def test_root_groups_count_descendants_and_mixed_only_once():
    rows = [dict(grid_id=g, section_root=root, modes=modes, grid_relation=relation)
            for g, root, modes, relation in [
                ('A','A',['ac'],'same_root'), ('child','A',['ac','dc'],'mixed_roots'),
                ('child','A',['dc'],'same_root'), ('other','B',['dc'],'same_root'),
                ('broken',None,['ac'],'unknown')]]
    a, b, missing = atlas.root_groups(rows, {'A':'甲', 'B':'乙'})
    assert (a['total'], a['direct'], a['descendant']) == (3, 1, 2)
    assert a['ac_only'] == a['dc_only'] == a['mixed'] == 1
    assert a['grid_relations'] == {'same_root':2,'mixed_roots':1}
    assert b['total'] == 1 and missing['unresolved'] == 1
    assert not missing['operating_area_verified']
    assert atlas.candidate_digest(rows) != atlas.candidate_digest(rows[:-1])
