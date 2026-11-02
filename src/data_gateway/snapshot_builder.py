"""Build versioned SQLite files from local lossless export chunks, with resumable imports."""
import base64
from contextlib import contextmanager
import csv
import fcntl
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3

from .database.drivers import quote


def _hash(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        while b := stream.read(4 * 1024 * 1024):
            h.update(b)
    return h.hexdigest()


def _atomic(path, value):
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2))
    tmp.replace(path)


@contextmanager
def _lock(path):
    with path.open('a') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError('Another builder owns this snapshot') from exc
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _connection(path):
    c = sqlite3.connect(path)
    c.execute('PRAGMA journal_mode=DELETE')
    c.execute('PRAGMA synchronous=NORMAL')
    c.execute('PRAGMA cache_size=-65536')
    c.execute('CREATE TABLE IF NOT EXISTS _dg_info (key TEXT PRIMARY KEY,value TEXT NOT NULL)')
    c.execute('CREATE TABLE IF NOT EXISTS _dg_imports (table_ref TEXT,file TEXT,sha256 TEXT,rows INTEGER,PRIMARY KEY(table_ref,file))')
    c.commit()
    return c


def build_snapshot(export_directory, output_directory, groups=None, reserve_bytes=5 * 1024**3):
    export, output = Path(export_directory).resolve(), Path(output_directory).resolve()
    groups = set(groups or {'full_metadata', 'full_model', 'recent_history'})
    if not groups or groups - {'full_metadata', 'full_model', 'recent_history'}:
        raise ValueError('Unknown snapshot groups')
    with (export / 'export-scope.csv').open() as scope_file:
        scope = list(csv.DictReader(scope_file))
    entries, identity = [], hashlib.sha256((export / 'export-scope.csv').read_bytes())
    for item in scope:
        owner, name = item['schema'], item['table']
        if not all(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', x) for x in [owner, name]):
            raise ValueError('Invalid source identifier')
        directory = export / 'data' / (owner + '.' + name)
        schema_path, table_path = directory / 'schema.json', directory / 'table.json'
        if schema_path.is_symlink() or table_path.is_symlink():
            raise ValueError('Export metadata cannot be a symlink')
        schema, meta = json.loads(schema_path.read_text()), json.loads(table_path.read_text())
        if meta.get('limit') != 0 or meta['schema'] != owner or meta['table'] != name:
            raise ValueError('Limited or mismatched table export')
        if sum(x['rows'] for x in meta['chunks']) != meta['rows']:
            raise ValueError('Export table row totals are inconsistent')
        identity.update(schema_path.read_bytes()); identity.update(table_path.read_bytes())
        entries.append((item, directory, schema, meta))
    source_id = identity.hexdigest()
    bundle_id = hashlib.sha256((source_id + '|' + ','.join(sorted(groups))).encode()).hexdigest()
    priority = {'full_metadata': 0, 'full_model': 1, 'recent_history': 2}
    entries.sort(key=lambda e: (priority[e[0]['decision']], int(e[0].get('source_used_bytes') or 0)))
    output.mkdir(parents=True, exist_ok=True)
    with _lock(output / '.build.lock'):
        if shutil.disk_usage(output).free < reserve_bytes:
            raise OSError('Snapshot disk reserve reached before build')
        connections = {}
        try:
            for role in ['metadata', 'data']:
                c = _connection(output / (role + '.sqlite'))
                previous = c.execute("SELECT value FROM _dg_info WHERE key='snapshot_id'").fetchone()
                if previous and previous[0] != source_id:
                    c.close()
                    raise ValueError('Export identity changed; build a different output snapshot')
                previous_bundle = c.execute("SELECT value FROM _dg_info WHERE key='bundle_id'").fetchone()
                if previous_bundle and previous_bundle[0] != bundle_id:
                    c.close()
                    raise ValueError('Snapshot groups changed; build a different output snapshot')
                c.execute("INSERT OR REPLACE INTO _dg_info VALUES ('snapshot_id',?)", (source_id,))
                c.execute("INSERT OR REPLACE INTO _dg_info VALUES ('bundle_id',?)", (bundle_id,))
                c.execute("INSERT OR REPLACE INTO _dg_info VALUES ('state','building')")
                c.commit()
                c.set_progress_handler(lambda: int(shutil.disk_usage(output).free < reserve_bytes), 100000)
                connections[role] = c
            manifest = output / 'manifest.json'
            manifest.unlink(missing_ok=True)
            catalog = connections['metadata']
            catalog.execute('CREATE TABLE IF NOT EXISTS _dg_tables (source_schema TEXT,source_table TEXT,physical_name TEXT,storage TEXT,category TEXT,row_count INTEGER,schema_json TEXT,imported INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(source_schema,source_table))')
            for item, directory, schema, meta in entries:
                physical = 't_' + hashlib.sha256((item['schema'] + '\0' + item['table']).encode()).hexdigest()[:32]
                storage = 'metadata' if item['decision'] == 'full_metadata' else 'data'
                catalog.execute('INSERT OR IGNORE INTO _dg_tables (source_schema,source_table,physical_name,storage,category,row_count,schema_json) VALUES (?,?,?,?,?,?,?)',
                                (item['schema'], item['table'], physical, storage, item['decision'], meta['rows'], json.dumps(schema, ensure_ascii=False)))
            catalog.commit()
            built, total_rows = 0, 0
            for item, directory, schema, meta in entries:
                if item['decision'] not in groups:
                    continue
                ref = item['schema'] + '.' + item['table']
                physical, storage = catalog.execute('SELECT physical_name,storage FROM _dg_tables WHERE source_schema=? AND source_table=?', (item['schema'], item['table'])).fetchone()
                target = connections[storage]
                columns = schema['columns']
                names = [x['name'] for x in columns]
                if not names or len(set(names)) != len(names):
                    raise ValueError('Invalid source column set')
                kinds = ['INTEGER' if x['type_name'].upper() in {'INTEGER', 'INT', 'BIGINT', 'SMALLINT', 'TINYINT', 'BIT'} else
                         'BLOB' if x.get('encoding') == 'base64' else 'TEXT' for x in columns]
                target.execute('CREATE TABLE IF NOT EXISTS ' + quote(physical) + ' (' + ','.join(quote(n) + ' ' + k for n, k in zip(names, kinds)) + ')')
                target.commit()
                insert = 'INSERT INTO ' + quote(physical) + ' VALUES (' + ','.join('?' for _ in names) + ')'
                for chunk in meta['chunks']:
                    filename = chunk['file']
                    if Path(filename).name != filename or '/' in filename or '\\' in filename:
                        raise ValueError('Invalid export chunk path')
                    done = target.execute('SELECT sha256,rows FROM _dg_imports WHERE table_ref=? AND file=?', (ref, filename)).fetchone()
                    if done:
                        if done != (chunk['sha256'], chunk['rows']):
                            raise ValueError('Imported chunk identity changed')
                        continue
                    if shutil.disk_usage(output).free < reserve_bytes:
                        raise OSError('Snapshot disk reserve reached; import stopped without publishing')
                    path = directory / filename
                    if path.is_symlink() or path.stat().st_size != chunk['bytes'] or _hash(path) != chunk['sha256']:
                        raise ValueError('Export chunk integrity mismatch')
                    read_rows = 0
                    with target:
                        batch = []
                        with gzip.open(path, 'rt', encoding='utf-8') as stream:
                            for line in stream:
                                row = json.loads(line)
                                if not isinstance(row, list) or len(row) != len(names) or not all(v is None or isinstance(v, str) for v in row):
                                    raise ValueError('Invalid exported row shape')
                                values = [None if v is None else int(v) if k == 'INTEGER' else base64.b64decode(v, validate=True) if k == 'BLOB' else v for v, k in zip(row, kinds)]
                                batch.append(values); read_rows += 1
                                if len(batch) == 1000:
                                    target.executemany(insert, batch); batch.clear()
                            if batch:
                                target.executemany(insert, batch)
                        if read_rows != chunk['rows']:
                            raise ValueError('Decoded chunk row count mismatch')
                        target.execute('INSERT INTO _dg_imports VALUES (?,?,?,?)', (ref, filename, chunk['sha256'], read_rows))
                    _atomic(output / 'progress.json', {'state': 'building', 'table': ref, 'built_tables': built,
                                                      'table_rows': sum(r[0] for r in target.execute('SELECT rows FROM _dg_imports WHERE table_ref=?', (ref,))), 'snapshot_id': source_id})
                imported = target.execute('SELECT COALESCE(SUM(rows),0) FROM _dg_imports WHERE table_ref=?', (ref,)).fetchone()[0]
                if imported != meta['rows']:
                    raise ValueError('Imported table row totals mismatch')
                # Preserve source constraints as metadata; nullable or duplicate source keys never cause dropped rows.
                primary = [r['COLUMN_NAME'] for r in sorted(schema.get('primary_and_unique_keys', []), key=lambda r: int(r.get('POSITION') or 0)) if r.get('CONSTRAINT_TYPE') == 'P']
                lookup = primary or [n for n in ['ID', 'OBJ_ID', 'MEAS_ID', 'DATASOURCE_ID', 'MEAS_TYPE', 'CREATE_TIME'] if n in names]
                if lookup:
                    target.execute('CREATE INDEX IF NOT EXISTS ' + quote('idx_' + physical) + ' ON ' + quote(physical) + '(' + ','.join(quote(n) for n in lookup) + ')')
                    target.commit()
                from .database.access_indexes import ensure_table_access_indexes
                if ensure_table_access_indexes(target, physical, names):
                    target.commit()
                catalog.execute('UPDATE _dg_tables SET imported=1 WHERE source_schema=? AND source_table=?', (item['schema'], item['table']))
                catalog.commit(); built += 1; total_rows += meta['rows']
            for role, c in connections.items():
                if c.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                    raise ValueError('SQLite quick_check failed: ' + role)
                c.execute("INSERT OR REPLACE INTO _dg_info VALUES ('state','complete')")
                c.commit()
            report = {'complete': True, 'snapshot_id': source_id, 'bundle_id': bundle_id, 'groups': sorted(groups), 'tables': built,
                      'rows': total_rows, 'catalog_tables': len(entries), 'all_export_tables_built': built == len(entries),
                      'metadata_path': 'metadata.sqlite', 'data_path': 'data.sqlite', 'source_export': str(export)}
            _atomic(manifest, report); _atomic(output / 'progress.json', report)
            return report
        finally:
            for c in connections.values():
                c.close()
