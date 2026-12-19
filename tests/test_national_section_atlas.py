from epri_national_dispatch_bus import section_atlas as atlas, topology
from epri_national_dispatch_bus.directory_catalog import normalized


def term(kind, dev, end='', n=1):
    return dict(ID='s', OBJ_TYPE=kind, DEV_ID=dev, END_ID=end, SYMBOL='+', RATIO='1', N=n)


def test_section_members():
    rows = [term('1210','12011','12101',2), term('1201','12011'),
            term('1211','12061','12112'), term('1210','12011','1210x'),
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
