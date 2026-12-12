#!/usr/bin/env python3
"""Build the complete isolated model and business source from deterministic rules."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile

from synthetic_grid_library import build as build_models, dump, sha
from synthetic_business import append_business, METRICS


def metadata(root):
    """Expose generated physical tables under the production logical schema."""
    labels={
        'SYN_GRID_OPERATION_2026':'电网供需平衡与运行指标', 'SG_CON_PWRGRID_H1_MEA_2026':'分钟电网运行量测',
        'SYN_FORECAST_2026':'日前负荷预测及发布时间', 'SYN_FLEET':'机组规划容量包络',
        'SYN_UNIT_OPERATION_2026':'机组出力及可用容量', 'SYN_MAINTENANCE':'设备检修与容量退出',
        'SYN_LINE_LIMIT':'线路规划限额', 'SYN_TRANSFER_ROUTE':'跨区交易路径',
        'SYN_TRANSFER_TS_2026':'输电计划实绩及损耗', 'SYN_STORAGE':'储能能力',
        'SYN_STORAGE_TS_2026':'储能功率与能量状态', 'SYN_DEMAND_RESPONSE':'需求响应资源',
        'SYN_DEMAND_RESPONSE_TS_2026':'需求响应执行', 'SYN_ALERT':'运行告警',
        'SG_CON_PWRGRID_H_WEATHERLIVE_2026':'省网合成气象观测',
    }
    with sqlite3.connect(root/'data.sqlite') as db:
        db.executescript('''
CREATE TABLE SG_META_TABLE(TABLE_NAME_ENG TEXT PRIMARY KEY,TABLE_NAME_CHN TEXT,OBJECT_CODE TEXT,EFFECT_FLAG TEXT,NOTES TEXT);
CREATE TABLE SG_META_PROPERTY(TABLE_NAME_ENG TEXT,PROPERTY_NAME_ENG TEXT,PROPERTY_NAME_CHN TEXT,EFFECT_FLAG TEXT,NOTES TEXT,PRIMARY KEY(TABLE_NAME_ENG,PROPERTY_NAME_ENG));
CREATE TABLE SG_META_OBJECT(CODE TEXT PRIMARY KEY,NAME_ENG TEXT,NAME_CHN TEXT,EFFECT_FLAG TEXT);
CREATE TABLE SG_SYS_MEAS_B(OBJ_ID TEXT,MEAS_ID TEXT,TABLE_NAME_ENG TEXT,NAME_CHN TEXT,DESCR TEXT,MEAS_TYPE TEXT,PRIMARY KEY(OBJ_ID,MEAS_ID));
CREATE TABLE SG_DIC_MEASTYPE(CODE TEXT PRIMARY KEY,NAME TEXT,DIMENSION TEXT,EFFECT_FLAG TEXT);
CREATE TABLE SG_META_PROPERTY_DIC(TABLE_NAME TEXT,PROPERTY_NAME TEXT,DIC_TABLE_NAME TEXT,DIC_CODE TEXT,DIC_NAME TEXT,PRIMARY KEY(TABLE_NAME,PROPERTY_NAME));
CREATE TABLE SG_DIC_SYN_DIRECTION(CODE TEXT PRIMARY KEY,NAME TEXT,EFFECT_FLAG TEXT);
''')
        db.execute('INSERT INTO SG_META_OBJECT VALUES(?,?,?,?)',('0101','PWRGRID','合成电网','Y'))
        db.execute('INSERT INTO SG_META_OBJECT VALUES(?,?,?,?)',('0429','CPSMTLINE','合成市场联络','Y'))
        db.execute('INSERT INTO SG_DIC_SYN_DIRECTION VALUES(?,?,?)',('forward','START_NODE_ID送往END_NODE_ID','Y'))
        db.execute('INSERT INTO SG_META_PROPERTY_DIC VALUES(?,?,?,?,?)',('SG_CON_CPSMTLINE_F_TRANSTIELINEDAM_2026','TLINE_DIRECTION','SG_DIC_SYN_DIRECTION','CODE','NAME'))
        db.execute('INSERT INTO SG_DIC_MEASTYPE VALUES(?,?,?,?)',('SYN_MW','合成功率','MW','Y'))
        db.executemany('INSERT INTO SG_SYS_MEAS_B VALUES(?,?,?,?,?,?)',[
            ('0101',key,'SG_CON_PWRGRID_B',label,'完全合成；分钟采样由15分钟假设信号零阶保持生成；来源synthetic:场景ID；净受入和储能放电为正','SYN_MW') for key,(label,_) in METRICS.items()])
        db.executemany('INSERT INTO SG_META_OBJECT VALUES(?,?,?,?)',[
            ('0111','PLANT','合成电厂','Y'),('0160','ESUNIT','合成储能单元','Y'),('1312','TRANSFMWD','合成变压器绕组','Y'),('1210','ACLINEEND','合成线路端','Y')])
        db.executemany('INSERT INTO SG_SYS_MEAS_B VALUES(?,?,?,?,?,?)',[
            ('0111','P_MW','SG_CON_PLANT_B','电厂有功','完全合成分钟曲线','SYN_MW'),
            ('0160','P_MW','SG_CON_ESUNIT_B','储能有功','完全合成分钟曲线','SYN_MW'),
            ('1312','P_MW','SG_DEV_TRANSFMWD_B','绕组有功','完全合成分钟曲线','SYN_MW'),
            ('1210','P_MW','SG_DEV_ACLINEEND_B','线路端有功','完全合成分钟曲线','SYN_MW')])
        db.execute('INSERT INTO SG_SYS_MEAS_B VALUES(?,?,?,?,?,?)',('0429','PLAN_MW','SG_CON_CPSMTLINE_B','合成日前交换计划','15分钟区间末标签V0015..V2400，正向送电；假设计划，非真实交易','SYN_MW'))
        tables=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        for name in tables:
            db.execute('INSERT INTO SG_META_TABLE VALUES(?,?,?,?,?)',(name,labels.get(name,name),'0101' if name=='SG_CON_PWRGRID_B' else None,'Y','完全合成；数据覆盖、单位、方向与假设见gateway://synthetic-business；SYN_为模拟扩展表，不冒充生产表。'))
            for row in db.execute('PRAGMA table_info("'+name+'")').fetchall():
                col=row[1]
                unit='MW' if col.endswith('_MW') else 'MWh' if col.endswith('_MWH') else 'Asia/Shanghai' if col in {'TIME','CREATE_TIME','DATE_TIME','TARGET_TIME','ISSUED_AT','START_TIME','END_TIME'} else ''
                db.execute('INSERT INTO SG_META_PROPERTY VALUES(?,?,?,?,?)',(name,col,METRICS.get(col,(col,''))[0],'Y',unit))
    with sqlite3.connect(root/'data.sqlite') as db, sqlite3.connect(root/'metadata.sqlite') as meta:
        meta.execute('CREATE TABLE _dg_tables(source_schema TEXT,source_table TEXT,physical_name TEXT,storage TEXT,category TEXT,row_count INTEGER,schema_json TEXT,imported INTEGER,PRIMARY KEY(source_schema,source_table))')
        for name in tables:
            columns=db.execute('PRAGMA table_info("'+name+'")').fetchall()
            types={r[1]:('TIMESTAMP' if r[1] in {'TIME','CREATE_TIME','DATE_TIME','TARGET_TIME','ISSUED_AT','START_TIME','END_TIME'} else r[2]) for r in columns}
            schema={'columns':[dict(name=r[1],type_name=types[r[1]]) for r in columns],
                    'primary_and_unique_keys':[dict(CONSTRAINT_TYPE='P',POSITION=r[5],COLUMN_NAME=r[1]) for r in columns if r[5]]}
            count=db.execute('SELECT count(*) FROM "'+name+'"').fetchone()[0]
            meta.execute('INSERT INTO _dg_tables VALUES(?,?,?,?,?,?,?,?)',('SG_DATACENTER',name,name,'data','source_records',count,json.dumps(schema),1))
    config=json.loads((root/'gateway.json').read_text())
    config['database'].update(origin='synthetic',metadata_path='metadata.sqlite',schemas=['SG_DATACENTER'])
    config['network_models']['schema_name']='SG_DATACENTER'
    config['network_models']['scope_catalog_path']='catalog.json'
    for mapping in config.get('database_series',[]):
        for key in ['object_table','table_pattern']:
            if key in mapping:mapping[key]=mapping[key].replace('main.','SG_DATACENTER.',1)
    dump(root/'gateway.json',config)


def build(root, *, profile='research', seed=20261028, specialists=True):
    root=Path(root)
    build_models(root,profile=profile,seed=seed)
    if specialists:
        from synthetic_specialists import append_specialists
        append_specialists(root,seed=seed)
    append_business(root,days=92 if profile=='research' else 2,variant_days=7 if profile=='research' else 1)
    metadata(root)
    # A later close of another SQLite handle must not change the published file
    # identity after the reader has already captured its metric revision.
    for name in ('data.sqlite', 'metadata.sqlite'):
        with closing(sqlite3.connect(root/name)) as db:
            busy, _, _ = db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
            if busy:
                raise RuntimeError('Synthetic fixture checkpoint busy: ' + name)
    files={str(p.relative_to(root)):dict(sha256=sha(p),bytes=p.stat().st_size) for p in sorted(root.rglob('*')) if p.is_file() and p.name!='manifest.json' and not p.name.endswith(('-wal','-shm'))}
    manifest=dict(origin='synthetic',version=1,backend='research_suite',parameters=dict(profile=profile,seed=seed,specialists=specialists),files=files)
    dump(root/'manifest.json',manifest)
    return manifest


def logical_sqlite(path):
    digest = hashlib.sha256()
    with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as db:
        names = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY 1")]
        for name in names:
            columns = [row[1] for row in db.execute(f'PRAGMA table_info("{name}")')]
            digest.update(name.encode())
            digest.update('\0'.join(columns).encode())
            order = ','.join(f'"{column}"' for column in columns)
            for row in db.execute(f'SELECT {order} FROM "{name}" ORDER BY {order}'):
                digest.update(repr(row).encode())
                digest.update(b'\n')
    return digest.hexdigest()


def validate(root):
    root=Path(root)
    if root.is_symlink() or not root.is_dir():raise ValueError('Invalid synthetic root')
    path=root/'manifest.json'
    if path.is_symlink() or path.stat().st_size>2_000_000:raise ValueError('Invalid manifest')
    manifest=json.loads(path.read_text())
    with tempfile.TemporaryDirectory(prefix='synthetic-suite-reference-') as tmp:
        reference=Path(tmp)/'reference'
        canonical=build(reference,**manifest['parameters'])
        expected=set(canonical['files'])|{'manifest.json'}
        actual=set()
        for p in root.rglob('*'):
            if p.is_symlink():raise ValueError('Symlink in synthetic suite')
            relative=str(p.relative_to(root))
            if relative=='.cache' or relative.startswith('.cache/') or p.name.endswith(('-wal','-shm')):continue
            if p.is_file():actual.add(relative)
        if actual!=expected:raise ValueError('Unexpected synthetic suite contents')
        for name in expected:
            if name.endswith('.sqlite'):
                if logical_sqlite(root/name)!=logical_sqlite(reference/name):
                    raise ValueError('Synthetic suite differs from canonical generation: '+name)
                continue
            if (root/name).stat().st_size!=(reference/name).stat().st_size or sha(root/name)!=sha(reference/name):
                raise ValueError('Synthetic suite differs from canonical generation: '+name)
    return canonical


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir',type=Path,required=True)
    parser.add_argument('--profile',choices=['quick','research'],default='research')
    parser.add_argument('--seed',type=int,default=20261028)
    parser.add_argument('--validate',action='store_true')
    args=parser.parse_args()
    result=validate(args.output_dir) if args.validate else build(args.output_dir,profile=args.profile,seed=args.seed)
    print(json.dumps({'origin':result['origin'],'profile':result['parameters']['profile'],'files':len(result['files'])}))
