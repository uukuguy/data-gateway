#!/usr/bin/env python3
"""Generate a fresh, deterministic fictional SQLite source without reading source data."""
import argparse
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import sqlite3


PROFILES = {"small": (3, 2), "medium": (100, 31), "large": (100, 90)}

def build(root, *, objects=None, days=None, seed=0, profile="small"):
    if profile not in PROFILES:
        raise ValueError("unknown size profile")
    objects = PROFILES[profile][0] if objects is None else objects
    days = PROFILES[profile][1] if days is None else days
    if any(type(v) is not int for v in (objects, days, seed)) or not (1 <= objects <= 100 and 1 <= days <= 90 and 0 <= seed <= 1000000):
        raise ValueError('objects=1..100, days=1..90, seed=0..1000000 required')
    root = Path(root)
    if root.is_symlink() or (root.exists() and any(root.iterdir())):
        raise ValueError('output must be a fresh empty directory')
    root.mkdir(parents=True, exist_ok=True)
    datasets = []
    oracle = {}
    schema = {'OBJECTS': ['ID', 'NAME'], 'H_2026': ['ID', 'MEAS_TYPE', 'DATASOURCE_ID', 'CREATE_TIME', 'V00', 'V01', 'V02', 'V03']}
    start = datetime(2026, 1, 1)
    with sqlite3.connect(root / 'data.sqlite') as db:
        db.execute('CREATE TABLE OBJECTS (ID TEXT PRIMARY KEY, NAME TEXT NOT NULL)')
        db.execute('CREATE TABLE H_2026 (ID TEXT, MEAS_TYPE TEXT, DATASOURCE_ID TEXT, CREATE_TIME TIMESTAMP, V00 TEXT, V01 TEXT, V02 TEXT, V03 TEXT, PRIMARY KEY(ID, MEAS_TYPE, DATASOURCE_ID, CREATE_TIME))')
        for n in range(objects):
            oid = f'SYN{n:03}'
            db.execute('INSERT INTO OBJECTS VALUES (?, ?)', (oid, f'Fictional grid {n}'))
            for case in ['complete', 'missing', 'conflict']:
                source = 'synthetic.' + case
                vals = []
                for hour in range(days * 24):
                    values = [100 + n * 10 + (seed + hour * 4 + k) % 96 for k in range(4)]
                    if case == 'missing' and hour == 1:
                        continue
                    if case == 'missing' and hour == 0:
                        values[1] = None
                    stamp = (start + timedelta(hours=hour)).isoformat(sep=' ')
                    db.execute('INSERT INTO H_2026 VALUES (?,?,?,?,?,?,?,?)', (oid, 'P', source, stamp, *[None if v is None else str(v) for v in values]))
                    vals.extend(v for v in values if v is not None)
                    if case == 'conflict':
                        db.execute('INSERT INTO H_2026 VALUES (?,?,?,?,?,?,?,?)', (oid, 'P', 'synthetic.alternate', stamp, *[str(v + 1) for v in values]))
                ref = f'sim.{n}.{case}'
                datasets.append(dict(id=ref, backend='database', database_mapping='synthetic.power', object_id=oid, measurement_id='P', source_id=source, object_name=f'Fictional grid {n}', indicator='synthetic load', unit='MW', value_kind='power', semantics_confirmed=True, origin='synthetic', step_minutes=15, definition='Entirely fictional deterministic samples. Conflict case exposes an alternate source when queried without a source ID.'))
                oracle[ref] = dict(count=len(vals), mean=sum(vals)/len(vals), min=min(vals), max=max(vals), expected_points=days*96)
    config = dict(data_backend='database', measurement={'mode':'disabled'}, database=dict(driver='sqlite', origin='synthetic', data_path='data.sqlite', schemas=['main'], source_id='synthetic-database-v1'), database_series=[dict(id='synthetic.power', table_pattern='main.H_{year}', value_columns=['V00','V01','V02','V03'], sample_seconds=900, bucket_seconds=3600)], limits={'cache_path':None}, datasets=datasets)
    (root / 'gateway.json').write_text(json.dumps(config, sort_keys=True, indent=2)+'\n')
    manifest = dict(origin='synthetic', backend='database', version=1, parameters=dict(objects=objects,days=days,seed=seed,profile=profile), schema=schema, source_id='synthetic-database-v1', window=[start.isoformat()+'+08:00', (start+timedelta(days=days)).isoformat()+'+08:00'], oracle=oracle, cases=['complete','missing','source_ambiguity','missing_annual_table'], files={name:dict(sha256=hashlib.sha256((root/name).read_bytes()).hexdigest()) for name in ['data.sqlite','gateway.json']})
    manifest['scale'] = dict(physical_series_rows=objects*(days*24*4-1), logical_samples=objects*(days*96*4-4), object_count=objects, days=days, sqlite_bytes=(root/'data.sqlite').stat().st_size, indexes=['PRIMARY KEY (ID, MEAS_TYPE, DATASOURCE_ID, CREATE_TIME)'])
    (root / 'manifest.json').write_text(json.dumps(manifest, sort_keys=True, indent=2)+'\n')
    return manifest


def validate(root):
    """Verify the entire fixture against deterministic generation, not self-asserted hashes."""
    import tempfile
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError('fixture must be a real directory')
    expected = {'data.sqlite', 'gateway.json', 'manifest.json'}
    if {p.name for p in root.iterdir()} != expected or any((root/n).is_symlink() or not (root/n).is_file() for n in expected):
        raise ValueError('unexpected files or symlinks in fixture')
    if any((root/n).stat().st_size > 256_000_000 for n in expected):
        raise ValueError('fixture exceeds size limit')
    manifest = json.loads((root/'manifest.json').read_text())
    with tempfile.TemporaryDirectory() as tmp:
        reference = Path(tmp)/'reference'
        regenerated = build(reference, **manifest['parameters'])
        for name in expected:
            if (root/name).read_bytes() != (reference/name).read_bytes():
                raise ValueError('fixture differs from deterministic synthetic generation: '+name)
    return regenerated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--objects', type=int, default=None)
    parser.add_argument('--days', type=int, default=None)
    parser.add_argument('--seed', type=int, default=0)
    parser.add_argument('--profile', choices=PROFILES, default='small')
    args = parser.parse_args()
    manifest = build(args.output_dir, objects=args.objects, days=args.days, seed=args.seed, profile=args.profile)
    print(json.dumps({'config':str(args.output_dir/'gateway.json'), 'origin':manifest['origin']}))

if __name__ == '__main__':
    main()
