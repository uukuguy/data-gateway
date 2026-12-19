"""Derived relationships over complete, fresh directory generations only."""
from collections import Counter
import json


def active_models(catalog, db, tables):
    versions = {}
    now = catalog.clock()
    for table in tables:
        key = 'model:' + table
        row = db.execute("SELECT active,updated FROM targets WHERE key=?", (key,)).fetchone()
        if not row or not row[0] or row[1] is None or not 0 <= now - row[1] < catalog.interval(key):
            return {}
        versions[table] = row[0]
    return versions


def records(db, versions, table):
    for payload, in db.execute("SELECT payload FROM records WHERE target=? AND generation=?",
                               ('model:' + table, versions[table])):
        item = json.loads(payload)
        raw = item.get('source_codes', {})
        yield {k: raw[k] if raw.get(k) not in (None, '') else v for k, v in item['attributes'].items()}


def converter_stations(catalog, page):
    """Supplement a missing selected ST_ID without changing the source record."""
    from .history_records import original_rows
    poles, stations = 'SG_CON_DCPOLE_B', 'SG_CON_CONVERSUBSTATION_B'
    missing = [(i, r['DCPOLE_ID']) for i, r in enumerate(original_rows(page))
               if 'ST_ID' in r and not r['ST_ID'] and r.get('DCPOLE_ID')]
    if not missing or not hasattr(catalog, 'db'):
        return page
    with catalog.db() as db:
        db.execute('BEGIN')
        versions = active_models(catalog, db, [poles, stations])
        if not versions:
            return page
        targets = {r['ID'] for r in records(db, versions, stations)}
        via = {r['ID']: r['ST_ID'] for r in records(db, versions, poles) if r.get('ST_ID') in targets}
    for i, pole in missing:
        if pole in via:
            page.setdefault('indirect_relations', []).append(dict(
                row_index=i, relation='station_via_dc_pole', via_id=pole,
                target_table=stations, target_id=via[pole], evidence='local_model_chain',
                direct_station_verified=False))
    return page


def province(grid, grids):
    seen = set()
    while grid in grids and grid not in seen:
        seen.add(grid)
        level, parent, _ = grids[grid]
        if str(level) in ('1003', '省级'):
            return grid
        if str(level) not in ('1004', '1005', '地市级', '区县级'):
            break
        grid = parent
    return None


def summarize(grids, stations, lines, dc, crossings=None):
    groups, reasons = Counter(), Counter()
    for kind, rows in [('ac', lines), ('dc', dc)]:
        for row in rows:
            if kind == 'ac':
                ends = [stations.get(row.get(k)) for k in ('START_ST_ID','END_ST_ID')]
                state = row.get('RUNNING_STATE')
            else:
                ends = [row.get(k) for k in ('SEND_PG','RECEIVE_PG')]
                state = row.get('OPERATE_STATE')
            a, b = (province(g, grids) for g in ends)
            if crossings is not None:
                crossings[row['ID']] = (kind, a, b)
            if not a or not b:
                reasons[kind + '_unresolved'] += 1
            elif a == b:
                reasons[kind + '_same_province'] += 1
            else:
                if kind == 'ac':
                    a, b = sorted((a, b))
                groups[kind, a, b, row.get('VOLTAGE_TYPE'), state] += 1
                reasons[kind + '_cross_province'] += 1
    return dict(counts=dict(reasons), groups=[
        dict(kind=k, grid_ids=[a,b], names=[grids[a][2], grids[b][2]],
             voltage_code=v, state_code=s, model_count=n)
        for (k,a,b,v,s),n in sorted(groups.items(), key=lambda item: str(item[0]))],
        basis='省级电网原码。交流按起止厂站接入网无向分组，直流保留送受方向。按电压和状态原码分列。',
        constraint='含各运行状态，未限定经营区。模型数不能替代在运回路数、断面限额或容量。')


def local_topology(catalog, sections=False):
    from . import section_atlas
    if not hasattr(catalog, 'db'):
        return None
    grid, plant, sub, line, dc = ('SG_CON_PWRGRID_B', 'SG_CON_PLANT_B', 'SG_CON_SUBSTATION_B',
                                  'SG_DEV_ACLINE_B', 'SG_CON_HVDCSYS_B')
    converter_station = 'SG_CON_CONVERSUBSTATION_B'
    with catalog.db() as db:
        db.execute('BEGIN')
        versions = active_models(catalog, db, [grid, plant, sub, converter_station, 'SG_CON_ES_B', line, dc])
        if not versions:
            return None
        if sections:
            more = active_models(catalog, db, [section_atlas.SECTION, section_atlas.TABLE, section_atlas.DCLINE])
            if not more:
                return None
            versions.update(more)
        key = '_section_summary' if sections else '_province_summary'
        cached = getattr(catalog, key, None)
        if cached and cached[0] == versions:
            return dict(cached[1])
        def read(t):
            return records(db, versions, t)
        grids = {r['ID']: (r.get('LEVEL'), r.get('PARENT_ID'), r['NAME']) for r in read(grid)}
        if not any(str(g[0]) in ('1003', '省级') for g in grids.values()):
            return None
        stations = {r['ID']: r.get(field) for t,field in [(plant,'CONNECTIVE_PG_ID'),(sub,'PG_ID'),(converter_station,'PG_ID'),('SG_CON_ES_B','CONNECTIVE_PG_ID')]
                    for r in read(t)}
        crossings = {} if sections else None
        summary = summarize(grids, stations, read(line), read(dc), crossings)
        if sections:
            managers = {r['ID']: ('not_checked' if 'MANAGER' not in r else
                                  'present' if str(r.get('MANAGER') or '').strip() else 'missing')
                        for r in read(grid)}
            summary = section_atlas.classify(
                {r['ID']:r for r in read(section_atlas.SECTION)}, read(section_atlas.TABLE), crossings,
                {r['ID']:r.get('DCSYSTEM_ID') for r in read(section_atlas.DCLINE)}, managers, grids)
        summary['model_generations'] = versions
        setattr(catalog, key, (versions, summary))
        return dict(summary)
