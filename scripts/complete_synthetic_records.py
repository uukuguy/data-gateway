"""Fill the fictional synthetic library so native identity and minute-series tables have rows.

The grids stay the authored synthetic networks. This does not import a real grid.
History uses the same Jun–Aug 2026 hours and minute-bucket layout as the grid series.
Line-end and winding series cover equipment at generation stations, where the plants are.
"""
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'runtime/synthetic-grid-library/service-v7/fixture'
SOURCE = 'synthetic:baseline'
TYPES = [
    ('HEAT', '火电厂', 'SG_CON_PLANT_B_HEAT', [('CHECKED_P_MAX', '600')]),
    ('HYDRO', '水电厂', 'SG_CON_PLANT_B_HYDRO', [('BASE_P', '180'), ('MWH_PER_YEAR', '700000')]),
    ('WIND', '风电场', 'SG_CON_PLANT_B_WIND', [('WINDTURBINE_NUM', '24')]),
    ('PV', '光伏电站', 'SG_CON_PLANT_B_PV', [('CAPACITY', '80'), ('ENERGY_STORAGE_CAPACITY', '0')]),
    ('NUCLEAR', '核电站', 'SG_CON_PLANT_B_NUCLEAR', [('CHECKED_P_MAX', '1000')]),
    ('GAS', '燃气电厂', 'SG_CON_PLANT_B_GAS', [('CHECKED_P_MAX', '400')]),
    ('COAL', '燃煤电厂', 'SG_CON_PLANT_B_COAL', [('CHECKED_P_MAX', '600')]),
    ('EESS', '电化学储能电站', 'SG_CON_PLANT_B_EESS', [('RATED_POWER', '50'), ('RATED_ENERGY', '100')]),
]
MEA = '''ID TEXT, MEAS_TYPE TEXT, DATASOURCE_ID TEXT, CREATE_TIME TIMESTAMP,
V00 REAL,V01 REAL,V02 REAL,V03 REAL,V04 REAL,V05 REAL,V06 REAL,V07 REAL,V08 REAL,V09 REAL,
V10 REAL,V11 REAL,V12 REAL,V13 REAL,V14 REAL,V15 REAL,V16 REAL,V17 REAL,V18 REAL,V19 REAL,
V20 REAL,V21 REAL,V22 REAL,V23 REAL,V24 REAL,V25 REAL,V26 REAL,V27 REAL,V28 REAL,V29 REAL,
V30 REAL,V31 REAL,V32 REAL,V33 REAL,V34 REAL,V35 REAL,V36 REAL,V37 REAL,V38 REAL,V39 REAL,
V40 REAL,V41 REAL,V42 REAL,V43 REAL,V44 REAL,V45 REAL,V46 REAL,V47 REAL,V48 REAL,V49 REAL,
V50 REAL,V51 REAL,V52 REAL,V53 REAL,V54 REAL,V55 REAL,V56 REAL,V57 REAL,V58 REAL,V59 REAL,
PRIMARY KEY(ID,MEAS_TYPE,DATASOURCE_ID,CREATE_TIME)'''
LINE_MEA = MEA.replace('ID TEXT', 'ACLINEEND_ID TEXT', 1).replace('PRIMARY KEY(ID,', 'PRIMARY KEY(ACLINEEND_ID,', 1)
MAPPINGS = [
    {'id': 'plant.minute', 'object_table': 'SG_DATACENTER.SG_CON_PLANT_B', 'object_type': '0111', 'table_pattern': 'SG_DATACENTER.SG_CON_PLANT_H1_MEA_{year}'},
    {'id': 'storage_unit.minute', 'object_table': 'SG_DATACENTER.SG_CON_ESUNIT_B', 'object_type': '0160', 'table_pattern': 'SG_DATACENTER.SG_CON_ESUNIT_H1_MEA_{year}'},
    {'id': 'winding.minute', 'object_table': 'SG_DATACENTER.SG_DEV_TRANSFMWD_B', 'object_type': '1312', 'table_pattern': 'SG_DATACENTER.SG_DEV_TRANSFMWD_H1_MEA_{year}'},
    {'id': 'line_end.minute', 'object_table': 'SG_DATACENTER.SG_DEV_ACLINEEND_B', 'object_type': '1210', 'object_column': 'ACLINEEND_ID', 'table_pattern': 'SG_DATACENTER.SG_DEV_ACLINE_H1_MEA_{year}'},
]


def columns():
    return ','.join(f'V{i:02d}' for i in range(60))


def ensure(db, sql):
    db.execute(sql)


def series(db, table, key_name, pairs, times):
    ensure(db, f'CREATE TABLE IF NOT EXISTS {table}({MEA if key_name=="ID" else LINE_MEA})')
    existing = db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
    if existing:
        print(table, 'already', existing, file=sys.stderr)
        return
    vals = columns()
    sql = f'INSERT INTO {table}({key_name},MEAS_TYPE,DATASOURCE_ID,CREATE_TIME,{vals}) VALUES (?,?,?,?,' + ','.join('?'*60) + ')'
    batch = []
    for index, (object_id, base) in enumerate(pairs):
        for stamp in times:
            hour = int(stamp[11:13])
            value = round(base * (0.55 + 0.45 * (1 - abs(hour - 14) / 14)), 3)
            batch.append((object_id, 'P_MW', SOURCE, stamp, *([value] * 60)))
            if len(batch) >= 4000:
                db.executemany(sql, batch)
                batch.clear()
        if index and index % 200 == 0:
            db.commit()
            print(table, index, file=sys.stderr)
    if batch:
        db.executemany(sql, batch)
    db.commit()
    print(table, 'rows', db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0], file=sys.stderr)


def register_metadata(data, meta, names):
    for name in names:
        cols = data.execute(f'PRAGMA table_info("{name}")').fetchall()
        types = {row[1]: ('TIMESTAMP' if row[1] in {'CREATE_TIME', 'DATE_TIME', 'TIME'} else row[2]) for row in cols}
        schema = {'columns': [dict(name=row[1], type_name=types[row[1]]) for row in cols],
                  'primary_and_unique_keys': [dict(CONSTRAINT_TYPE='P', POSITION=row[5], COLUMN_NAME=row[1]) for row in cols if row[5]]}
        count = data.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
        meta.execute('INSERT OR REPLACE INTO _dg_tables VALUES(?,?,?,?,?,?,?,?)',
                     ('SG_DATACENTER', name, name, 'data', 'source_records', count, json.dumps(schema), 1))
        data.execute('INSERT OR IGNORE INTO SG_META_TABLE VALUES(?,?,?,?,?)', (name, name, None, 'Y', '完全合成'))
        for row in cols:
            data.execute('INSERT OR IGNORE INTO SG_META_PROPERTY VALUES(?,?,?,?,?)', (name, row[1], row[1], 'Y', ''))


def fill_history(root):
    """Add native minute history for plants, storage, and plant-station equipment."""
    global ROOT
    ROOT = Path(root)
    _fill_history()


def _table_exists(data, name):
    return data.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _fill_history():
    data = sqlite3.connect(ROOT / 'data.sqlite')
    data.execute('PRAGMA journal_mode=WAL')
    data.execute('PRAGMA synchronous=OFF')
    # A business-only fixture has grids and generators, not the plant equipment library.
    required = ('SG_DEV_GENERATOR_B', 'SG_CON_SUBSTATION_B', 'SG_DEV_BREAKER_B', 'SG_DEV_DIS_B',
                'SG_DEV_GROUNDDIS_B', 'SG_CON_ESUNIT_B', 'SG_DEV_TRANSFMWD_B', 'SG_DEV_ACLINEEND_B',
                'SG_CON_PWRGRID_H1_MEA_2026')
    if not all(_table_exists(data, name) for name in required):
        data.close()
        return
    if not _table_exists(data, 'SG_CON_PLANT_B'):
        data.execute('CREATE TABLE SG_CON_PLANT_B(ID TEXT PRIMARY KEY, NAME TEXT, CONNECTIVE_PG_ID TEXT, PLANT_TYPE INTEGER)')
    cols = [row[1] for row in data.execute('PRAGMA table_info(SG_CON_PLANT_B)')]
    if 'PLANT_TYPE' not in cols:
        data.execute('ALTER TABLE SG_CON_PLANT_B ADD COLUMN PLANT_TYPE INTEGER')
    plants = data.execute('''SELECT g.ST_ID, s.PG_ID FROM SG_DEV_GENERATOR_B g
        JOIN SG_CON_SUBSTATION_B s ON s.ID=g.ST_ID GROUP BY g.ST_ID''').fetchall()
    for index, (station, grid) in enumerate(plants):
        kind = TYPES[index % len(TYPES)]
        data.execute('INSERT OR IGNORE INTO SG_CON_PLANT_B VALUES(?,?,?,?)',
                     (station + ':plant', '合成电厂 ' + station, grid, 1000 + index % len(TYPES)))
    for offset, (code, _title, table, fields) in enumerate(TYPES):
        field_sql = ','.join(name + ' TEXT' for name, _ in fields)
        data.execute(f'CREATE TABLE IF NOT EXISTS {table}(ID TEXT PRIMARY KEY, {field_sql})')
        names = ','.join(name for name, _ in fields)
        marks = ','.join('?' for _ in fields)
        values = [value for _name, value in fields]
        chosen = [station + ':plant' for index, (station, _grid) in enumerate(plants) if index % len(TYPES) == offset]
        data.executemany(f'INSERT OR IGNORE INTO {table}(ID,{names}) VALUES (?,{marks})', [(plant, *values) for plant in chosen])
    data.execute('''INSERT OR IGNORE INTO SG_DEV_DIS_B(ID,NAME,ST_ID,VOLTAGE_TYPE)
        SELECT ID||':ds', '合成刀闸 '||ID, ST_ID, VOLTAGE_TYPE FROM SG_DEV_BREAKER_B''')
    data.execute('''INSERT OR IGNORE INTO SG_DEV_GROUNDDIS_B(ID,NAME,ST_ID,VOLTAGE_TYPE)
        SELECT ID||':gd', '合成接地刀 '||ID, ID, 1008 FROM SG_CON_SUBSTATION_B''')
    data.commit()
    times = [row[0] for row in data.execute('SELECT DISTINCT CREATE_TIME FROM SG_CON_PWRGRID_H1_MEA_2026 ORDER BY CREATE_TIME')]
    plant_ids = [(station + ':plant', 40 + (index % 17) * 8) for index, (station, _grid) in enumerate(plants)]
    series(data, 'SG_CON_PLANT_H1_MEA_2026', 'ID', plant_ids, times)
    storage = [(row[0], 20) for row in data.execute('SELECT ID FROM SG_CON_ESUNIT_B ORDER BY ID')]
    series(data, 'SG_CON_ESUNIT_H1_MEA_2026', 'ID', storage, times)
    stations = [station for station, _grid in plants]
    data.execute('CREATE TEMP TABLE plant_station(ID TEXT PRIMARY KEY)')
    data.executemany('INSERT INTO plant_station VALUES(?)', [(station,) for station in stations])
    windings = data.execute('''SELECT w.ID FROM SG_DEV_TRANSFMWD_B w JOIN plant_station p ON p.ID=w.ST_ID
        WHERE w.ID LIKE '%:th:h' OR w.ID LIKE '%:t%:h' ORDER BY w.ID''').fetchall()
    # Keep one high-side winding per plant station.
    chosen_windings = []
    seen = set()
    for (wid,) in windings:
        station = wid.split(':t')[0]
        if station in seen:
            continue
        seen.add(station)
        chosen_windings.append((wid, 30))
    series(data, 'SG_DEV_TRANSFMWD_H1_MEA_2026', 'ID', chosen_windings, times)
    ends = data.execute('''SELECT MIN(e.ID) FROM SG_DEV_ACLINEEND_B e JOIN plant_station p ON p.ID=e.ST_ID GROUP BY e.ST_ID''').fetchall()
    series(data, 'SG_DEV_ACLINE_H1_MEA_2026', 'ACLINEEND_ID', [(row[0], 25) for row in ends], times)
    if (ROOT / 'metadata.sqlite').exists() and data.execute("SELECT name FROM sqlite_master WHERE name='SG_META_OBJECT'").fetchone():
        data.executemany('INSERT OR IGNORE INTO SG_META_OBJECT VALUES(?,?,?,?)', [
            ('0111', 'PLANT', '合成电厂', 'Y'), ('0160', 'ESUNIT', '合成储能单元', 'Y'),
            ('1312', 'TRANSFMWD', '合成变压器绕组', 'Y'), ('1210', 'ACLINEEND', '合成线路端', 'Y')])
        data.executemany('INSERT OR IGNORE INTO SG_SYS_MEAS_B VALUES(?,?,?,?,?,?)', [
            ('0111', 'P_MW', 'SG_CON_PLANT_B', '电厂有功', '完全合成分钟曲线', 'SYN_MW'),
            ('0160', 'P_MW', 'SG_CON_ESUNIT_B', '储能有功', '完全合成分钟曲线', 'SYN_MW'),
            ('1312', 'P_MW', 'SG_DEV_TRANSFMWD_B', '绕组有功', '完全合成分钟曲线', 'SYN_MW'),
            ('1210', 'P_MW', 'SG_DEV_ACLINEEND_B', '线路端有功', '完全合成分钟曲线', 'SYN_MW')])
        names = ['SG_CON_PLANT_B', 'SG_DEV_DIS_B', 'SG_DEV_GROUNDDIS_B', 'SG_CON_PLANT_H1_MEA_2026', 'SG_CON_ESUNIT_H1_MEA_2026',
                 'SG_DEV_TRANSFMWD_H1_MEA_2026', 'SG_DEV_ACLINE_H1_MEA_2026', *[item[2] for item in TYPES]]
        meta = sqlite3.connect(ROOT / 'metadata.sqlite')
        register_metadata(data, meta, names)
        meta.commit()
    print('plants', data.execute('SELECT COUNT(*) FROM SG_CON_PLANT_B').fetchone()[0], file=sys.stderr)
    print('disconnectors', data.execute('SELECT COUNT(*) FROM SG_DEV_DIS_B').fetchone()[0], file=sys.stderr)
    data.close()


def main():
    _fill_history()
    config_path = ROOT / 'gateway.json'
    config = json.loads(config_path.read_text())
    present = {item['id'] for item in config.get('database_series', [])}
    if not config.get('database_series'):
        return
    base = {key: config['database_series'][0][key] for key in ('sample_seconds', 'bucket_seconds', 'value_columns')}
    for mapping in MAPPINGS:
        if mapping['id'] not in present:
            config['database_series'].append({**base, 'object_column': 'ID', **mapping})
    config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + '\n')
    print('mappings', [item['id'] for item in config['database_series']])


if __name__ == '__main__':
    main()
