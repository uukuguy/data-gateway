"""Add verified, disjoint snapshot tables to a new copy of an immutable snapshot."""
import ctypes
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import sys

from .database.drivers import quote
from .snapshot_builder import _atomic


def _read_pair(directory):
    manifest=json.loads((directory/'manifest.json').read_text())
    if not manifest.get('complete') or not manifest.get('all_export_tables_built'):
        raise ValueError('Source snapshot must be complete')
    for role in ['metadata','data']:
        path=directory/(role+'.sqlite')
        if Path(str(path)+'-wal').exists():
            raise ValueError('Source snapshot must be immutable without a WAL')
        with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as c:
            info=dict(c.execute('SELECT key,value FROM _dg_info'))
            if any(info.get(k)!=manifest.get(k) for k in ['snapshot_id','bundle_id']) or info.get('state')!='complete':
                raise ValueError('Source snapshot pair identity mismatch')
    with sqlite3.connect((directory/'metadata.sqlite').as_uri()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row
        tables=[dict(r) for r in c.execute('SELECT * FROM _dg_tables')]
    if (len(tables)!=manifest['tables'] or any(not r['imported'] or r['storage'] not in {'metadata','data'} for r in tables)
            or sum(r['row_count'] for r in tables)!=manifest['rows']):
        raise ValueError('Source snapshot catalog is incomplete')
    return manifest,tables


def _copy(source,destination):
    if sys.platform=='darwin':
        library=ctypes.CDLL(None,use_errno=True)
        clone=library.clonefile
        clone.argtypes=[ctypes.c_char_p,ctypes.c_char_p,ctypes.c_int]
        clone.restype=ctypes.c_int
        if clone(bytes(source),bytes(destination),0)==0:
            destination.chmod(0o600)
            return
    # Fall back to an ordinary independent copy; never use a hard link.
    if shutil.disk_usage(destination.parent).free < source.stat().st_size + 5*1024**3:
        raise OSError('Insufficient space for an independent snapshot copy')
    shutil.copyfile(source,destination);destination.chmod(0o600)


def extend_snapshot(base_directory,supplement_directory,output_directory):
    base,extra,out=[Path(p).resolve() for p in [base_directory,supplement_directory,output_directory]]
    baseline,base_tables=_read_pair(base)
    supplement,extra_tables=_read_pair(extra)
    refs=lambda rows:{(r['source_schema'],r['source_table']) for r in rows}
    if refs(base_tables)&refs(extra_tables):
        raise ValueError('Snapshot tables overlap; replacement requires a separate migration')
    if {r['physical_name'] for r in base_tables}&{r['physical_name'] for r in extra_tables}:
        raise ValueError('Snapshot physical tables overlap')
    identity=hashlib.sha256(json.dumps({'base':baseline['bundle_id'],'supplement':supplement['bundle_id'],
                                      'operation':'disjoint-extension-v1'},sort_keys=True).encode()).hexdigest()
    bundle=hashlib.sha256((identity+'|complete-extension').encode()).hexdigest()
    out.mkdir(parents=True,exist_ok=False)
    report={'complete':False,'snapshot_id':identity,'bundle_id':bundle,
            'source_snapshots':[str(base),str(extra)],'base_snapshot_id':baseline['snapshot_id'],
            'supplement_snapshot_id':supplement['snapshot_id']}
    _atomic(out/'progress.json',report)
    for role in ['metadata','data']:
        _copy(base/(role+'.sqlite'),out/(role+'.sqlite'))
        with sqlite3.connect(out/(role+'.sqlite'),uri=True) as target:
            target.execute("UPDATE _dg_info SET value='building' WHERE key='state'")
            for key,value in [('snapshot_id',identity),('bundle_id',bundle)]:
                target.execute('INSERT OR REPLACE INTO _dg_info VALUES (?,?)',(key,value))
            target.execute('ATTACH DATABASE ? AS supplement',((extra/(role+'.sqlite')).as_uri()+'?mode=ro',))
            for table in [r for r in extra_tables if r['storage']==role]:
                name=table['physical_name']
                definition=target.execute("SELECT sql FROM supplement.sqlite_master WHERE type='table' AND name=?",(name,)).fetchone()
                if not definition or not definition[0]:
                    raise ValueError('Supplement physical table missing')
                target.execute(definition[0])
                target.execute('INSERT INTO main.'+quote(name)+' SELECT * FROM supplement.'+quote(name))
                actual=target.execute('SELECT COUNT(*) FROM main.'+quote(name)).fetchone()[0]
                if actual!=table['row_count']:
                    raise ValueError('Supplement actual row count mismatch')
                for (sql,) in target.execute("SELECT sql FROM supplement.sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL",(name,)).fetchall():
                    target.execute(sql)
            target.execute('INSERT INTO main._dg_imports SELECT * FROM supplement._dg_imports')
            if role=='metadata':
                target.execute('INSERT INTO main._dg_tables SELECT * FROM supplement._dg_tables')
            target.commit()
    # Both files are private until the final manifest is published.
    for role in ['metadata','data']:
        with sqlite3.connect(out/(role+'.sqlite')) as target:
            target.execute("UPDATE _dg_info SET value='complete' WHERE key='state'")
    report.update(complete=True,groups=sorted(set(baseline['groups'])|set(supplement['groups'])),
                  tables=len(base_tables)+len(extra_tables),catalog_tables=len(base_tables)+len(extra_tables),
                  rows=baseline['rows']+supplement['rows'],all_export_tables_built=True,
                  metadata_path='metadata.sqlite',data_path='data.sqlite',
                  validation='source_pair_identity_and_supplement_actual_counts; unchanged_base_pages_copied',
                  global_transaction_snapshot=False)
    _atomic(out/'manifest.json',report);_atomic(out/'progress.json',report)
    return report
