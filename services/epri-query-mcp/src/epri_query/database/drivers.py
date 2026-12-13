"""Database engines: connection, dialect and physical catalog only; no business rules."""
from contextlib import contextmanager
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo
from decimal import Decimal
import hashlib
import json
import os
import re
from pathlib import Path
import sqlite3
import stat
import sys
import threading
import time

from .declared_types import temporal_kind

from ..errors import SourceError


def quote(name):
    if not isinstance(name, str) or not name or '\x00' in name:
        raise ValueError('Invalid identifier')
    return '"' + name.replace('"', '""') + '"'


def scalar(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat(sep=' ') if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, bytes):
        import base64
        return base64.b64encode(value).decode('ascii')
    return str(value)


def _time_parts(value):
    # Compare source-local ISO timestamps without dropping fractional-second precision.
    fraction = re.search(r'(?<=:\d{2})\.(\d+)(?=Z|[+-]\d{2}:\d{2}|$)', value)
    subsecond = Decimal('0.' + fraction.group(1)) if fraction else Decimal(0)
    whole = value[:fraction.start()] + value[fraction.end():] if fraction else value
    if re.match(r'^\d{2}:\d{2}', whole):
        whole = '1970-01-01T' + whole
    stamp = datetime.fromisoformat(whole.replace('Z', '+00:00'))
    return stamp, subsecond


def _time_key(value):
    stamp, subsecond = _time_parts(value)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=ZoneInfo('Asia/Shanghai'))
    return Decimal(int(stamp.timestamp())) + subsecond


def range_key(value, driver):
    """Match the SQLite comparator. Keep unzoned Dameng bounds in local calendar order."""
    if driver == 'sqlite':
        return False, _time_key(value)
    stamp, fraction = _time_parts(value)
    return stamp.tzinfo is not None, (stamp, fraction)


def _compare_time(a, b):
    left, right = _time_key(a), _time_key(b)
    return (left > right) - (left < right)


def _temporal(data_type):
    return temporal_kind(data_type) is not None


def _declared_column(row):
    number = lambda v: int(v) if v is not None else None
    return {'name': row['COLUMN_NAME'], 'data_type': row['DATA_TYPE'],
            'length': number(row.get('DATA_LENGTH')), 'precision': number(row.get('DATA_PRECISION')),
            'scale': number(row.get('DATA_SCALE')), 'nullable': row.get('NULLABLE') == 'Y'}


@dataclass(frozen=True)
class Table:
    schema: str
    name: str
    physical: str
    kind: str = 'table'
    category: str = 'source_records'
    available: bool = True
    row_count: int | None = None
    stored_schema: dict | None = None

    @property
    def key(self):
        return self.schema + '.' + self.name


class DBAPISession:
    def __init__(self, connection):
        self.connection = connection

    def read(self, sql, parameters=(), max_rows=1000):
        if not sql.lstrip().upper().startswith('SELECT '):
            raise ValueError('Only generated SELECT statements are supported')
        cursor = self.connection.cursor()
        try:
            cursor.execute(sql, tuple(parameters))
            names = [str(c[0]) for c in cursor.description]
            rows = cursor.fetchmany(max_rows + 1)
            if len(rows) > max_rows:
                raise SourceError('source_response_limit', 'Database row budget exceeded')
            return [dict(zip(names, (scalar(v) for v in row))) for row in rows]
        except Exception as exc:
            if re.search(r'CODE:\s*-608\b', str(exc)):
                raise SourceError('query_timeout', 'Database statement exceeded its configured time budget') from exc
            raise
        finally:
            cursor.close()


class SQLiteDriver:
    name = 'sqlite'
    temporal_key_limit = 20000

    def __init__(self, data_path=None, metadata_path=None, timeout=20):
        self.data_path = Path(data_path).resolve() if data_path else None
        self.metadata_path = Path(metadata_path).resolve() if metadata_path else self.data_path
        if self.metadata_path is None:
            raise ValueError('SQLite metadata_path or data_path is required')
        self.timeout = timeout
        self._temporal_keys = OrderedDict()
        self._temporal_lock = threading.RLock()

    def cache_identity(self):
        paths = {str(p): p for p in [self.metadata_path, self.data_path] if p is not None}
        identity = {}
        for name, path in paths.items():
            try:
                main = path.stat()
            except FileNotFoundError as exc:
                raise SourceError('source_not_connected', 'Configured SQLite file is not available') from exc
            if not stat.S_ISREG(main.st_mode):
                raise SourceError('source_not_connected', 'Configured SQLite file is not available')
            identity[name] = [main.st_ino, main.st_size, main.st_mtime_ns]
            # Uncheckpointed commits may only touch the WAL. Ignore empty WALs
            # and the shared-memory index, which can change on a read alone.
            try:
                wal = Path(name + '-wal').stat()
            except FileNotFoundError:
                continue
            if wal.st_size:
                identity[name + '-wal'] = [wal.st_ino, wal.st_size, wal.st_mtime_ns]
        return identity

    @staticmethod
    def source_revision(source_id, identity):
        # Keep sqlite-v1 identical in both independently packaged MCP services.
        payload = json.dumps({'source': source_id, 'revision': identity}, sort_keys=True)
        return 'sqlite-v1:' + hashlib.sha256(payload.encode()).hexdigest()

    def temporal_candidates(self, table, column, bounds):
        """Exact native time keys allow an indexed prefilter without changing time semantics."""
        identity = self.cache_identity()
        key = (json.dumps(identity, sort_keys=True), table.physical, column)
        with self._temporal_lock:
            if key not in self._temporal_keys:
                with self.session() as session:
                    rows = session.read('SELECT DISTINCT '+quote(column)+' FROM '+table.physical+
                        ' ORDER BY '+quote(column)+' LIMIT '+str(self.temporal_key_limit+1),
                        max_rows=self.temporal_key_limit+1)
                if identity != self.cache_identity():
                    raise SourceError('source_changed', 'Source changed while indexing native time keys')
                values = None
                if len(rows) <= self.temporal_key_limit:
                    try:
                        values = [(row[column], _time_key(str(row[column]))) for row in rows if row[column] is not None]
                    except (ValueError, TypeError, OverflowError):
                        pass  # Preserve the original query behavior for unsupported source encodings.
                self._temporal_keys[key] = values
                while len(self._temporal_keys) > 8:
                    self._temporal_keys.popitem(last=False)
            values = self._temporal_keys[key]
            self._temporal_keys.move_to_end(key)
        if values is None:
            return None
        left, right = (_time_key(str(value)) for value in bounds)
        selected = [raw for raw, stamp in values if left <= stamp < right]
        return selected if len(selected) <= 500 else None

    @contextmanager
    def session(self, timeout=None):
        from ..execution_budget import checkpoint, remaining_timeout, stop_requested
        timeout = remaining_timeout(self.timeout if timeout is None else timeout)
        connection = sqlite3.connect(self.metadata_path.as_uri() + '?mode=ro', uri=True, timeout=timeout)
        try:
            if self.data_path and self.data_path != self.metadata_path:
                connection.execute('ATTACH DATABASE ? AS data', (self.data_path.as_uri() + '?mode=ro',))
            connection.create_collation('DG_TIME', _compare_time)
            connection.create_collation('DG_DECIMAL', lambda a, b: (Decimal(a) > Decimal(b)) - (Decimal(a) < Decimal(b)))
            connection.execute('PRAGMA query_only=ON')
            deadline = time.monotonic() + timeout
            connection.set_progress_handler(lambda: int(stop_requested() or time.monotonic() > deadline), 1000)
            has_info = connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='_dg_info'").fetchone()
            if has_info:
                info = dict(connection.execute('SELECT key,value FROM _dg_info'))
                self._loaded_snapshot_id = info.get('snapshot_id')
                if info.get('state') != 'complete':
                    raise SourceError('snapshot_incomplete', 'SQLite snapshot has not finished building')
                if self.data_path and self.data_path != self.metadata_path:
                    data_info = dict(connection.execute('SELECT key,value FROM data._dg_info'))
                    if data_info.get('state') != 'complete' or data_info.get('snapshot_id') != info.get('snapshot_id') or data_info.get('bundle_id') != info.get('bundle_id'):
                        raise SourceError('snapshot_mismatch', 'Metadata and data must use the same completed snapshot')
            yield DBAPISession(connection)
        except sqlite3.OperationalError as exc:
            if getattr(exc,'sqlite_errorcode',None)==sqlite3.SQLITE_INTERRUPT:
                checkpoint()
                raise SourceError('query_timeout','Database query exceeded the time budget; inspect prepare_data_query and narrow indexed keys/time range') from exc
            raise
        finally:
            connection.close()

    def tables(self, schemas):
        with self.session() as s:
            registry = s.read("SELECT name FROM sqlite_master WHERE type='table' AND name='_dg_tables'", max_rows=1)
            if registry:
                rows = s.read('SELECT * FROM _dg_tables', max_rows=100000)
                return [Table(r['source_schema'], r['source_table'], quote('main' if r['storage'] == 'metadata' else 'data') + '.' + quote(r['physical_name']),
                              category=r['category'], available=bool(r['imported']) and (r['storage'] == 'metadata' or self.data_path is not None and self.data_path != self.metadata_path),
                              row_count=r['row_count'], stored_schema=json.loads(r['schema_json']))
                        for r in rows if not schemas or r['source_schema'].casefold() in {x.casefold() for x in schemas}]
            if schemas and 'main' not in {x.casefold() for x in schemas}:
                return []
            rows = s.read("SELECT name,type FROM sqlite_master WHERE type IN ('table','view') ORDER BY name", max_rows=100000)
            return [Table('main', r['name'], 'main.' + quote(r['name']), kind=r['type']) for r in rows
                    if not r['name'].startswith(('sqlite_', '_dg_'))]

    def query_plan(self, sql, parameters):
        if not sql.startswith('SELECT '):raise ValueError('Only generated SELECTs can be explained')
        with self.session() as session:
            rows=session.connection.execute('EXPLAIN QUERY PLAN '+sql,tuple(parameters)).fetchall()
        details=[str(r[3]) for r in rows]
        scans=[]
        for detail in details:
            match=re.match(r'SCAN (?:TABLE )?([a-z][a-z0-9_]*)',detail)
            if match:scans.append(match.group(1))
        return {'kind':'sqlite_explain_query_plan','details':details,'full_scan':bool(scans),
                'scan_aliases':sorted(set(scans)),'temporary_sort':any('TEMP B-TREE' in d for d in details),
                'uses_index':any('USING' in d and 'INDEX' in d for d in details),
                'estimated_runtime_seconds':None,'data_query_executed':False}

    def indexes(self, table):
        database='data' if table.physical.startswith('"data".') else 'main'
        physical=table.physical.partition('.')[2]
        output=[]
        with self.session() as session:
            for row in session.connection.execute('PRAGMA '+quote(database)+'.index_list('+physical+')').fetchall():
                columns=[r[2] for r in session.connection.execute('PRAGMA '+quote(database)+'.index_info('+quote(row[1])+')').fetchall()]
                output.append({'name':row[1],'columns':columns,'unique':bool(row[2]),
                    'partial':bool(row[4]) if len(row)>4 else None,'evidence':'connected_sqlite_index',
                    'note':'Column order matters; actual use depends on predicates and collations, inspect prepare_data_query'})
        return output

    def describe(self, table):
        connected_indexes=self.indexes(table) if table.available else []
        storage_types={}
        if table.available:
            database='data' if table.physical.startswith('"data".') else 'main'
            physical=table.physical.partition('.')[2]
            with self.session() as session:
                storage_types={r[1]:r[2] for r in session.connection.execute('PRAGMA '+quote(database)+'.table_info('+physical+')').fetchall()}
        if table.stored_schema is not None:
            raw = table.stored_schema
            primary = sorted((r for r in raw.get('primary_and_unique_keys', []) if r.get('CONSTRAINT_TYPE') == 'P'), key=lambda r: int(r['POSITION']))
            declarations = {c['COLUMN_NAME']: c for c in raw.get('source_columns', [])}
            fields = [_declared_column(declarations[c['name']]) if c['name'] in declarations else
                      dict(name=c['name'], data_type=c['type_name'], precision=c.get('precision'), scale=c.get('scale'))
                      for c in raw['columns']]
            encodings={c['name']:c.get('encoding') for c in raw['columns']}
            for field in fields:
                field['storage_data_type']=storage_types.get(field['name'])
                field['source_encoding']=encodings.get(field['name'])
            return {'columns': fields, 'primary_key': [r['COLUMN_NAME'] for r in primary], 'source_schema': raw,
                    'connected_indexes':connected_indexes}
        with self.session() as s:
            # PRAGMA identifiers come only from the physical catalog, never request SQL.
            cursor = s.connection.execute('PRAGMA main.table_info(' + quote(table.name) + ')')
            fields = cursor.fetchall()
            return {'columns': [{'name': r[1], 'data_type': r[2], 'storage_data_type':r[2], 'source_encoding':None,'nullable': not bool(r[3])} for r in fields],
                    'primary_key': [r[1] for r in sorted(fields, key=lambda r: r[5]) if r[5]],'connected_indexes':connected_indexes}

    @staticmethod
    def comparison(column, operator, data_type):
        if data_type.upper() in {'DECIMAL', 'NUMERIC'} or _temporal(data_type):
            collation = 'DG_TIME' if _temporal(data_type) else 'DG_DECIMAL'
            return 'CAST(' + column + ' AS TEXT) COLLATE ' + collation + ' ' + operator + ' CAST(? AS TEXT)'
        return column + ' ' + operator + ' ?'

    @staticmethod
    def ordering(column, data_type):
        return column + ' COLLATE DG_TIME' if _temporal(data_type) else column + ' COLLATE DG_DECIMAL' if data_type.upper() in {'DECIMAL', 'NUMERIC'} else column

    @staticmethod
    def page(sql, parameters, limit, offset):
        return sql + ' LIMIT ? OFFSET ?', [*parameters, limit, offset]


_JVM_LOCK = threading.Lock()


class JDBCSession:
    def __init__(self, connection, timeout):
        self.connection, self.timeout = connection, timeout

    def read(self, sql, parameters=(), max_rows=1000):
        if not sql.lstrip().upper().startswith('SELECT '):
            raise ValueError('Only generated SELECT statements are supported')
        statement = self.connection.prepareStatement(sql)
        try:
            from ..execution_budget import checkpoint, remaining_timeout
            statement.setQueryTimeout(max(1, int(remaining_timeout(self.timeout))))
            for i, value in enumerate(parameters, 1):
                if value is None:
                    statement.setNull(i, 0)
                elif isinstance(value, bool):
                    statement.setBoolean(i, value)
                elif isinstance(value, int):
                    statement.setLong(i, value)
                else:
                    statement.setString(i, str(scalar(value)))
            result = statement.executeQuery()
            try:
                meta = result.getMetaData()
                names = [str(meta.getColumnLabel(i)) for i in range(1, meta.getColumnCount() + 1)]
                types = [int(meta.getColumnType(i)) for i in range(1, meta.getColumnCount() + 1)]
                rows = []
                while result.next():
                    checkpoint()
                    if len(rows) >= max_rows:
                        raise SourceError('source_response_limit', 'Database row budget exceeded')
                    values = []
                    for i, kind in enumerate(types, 1):
                        text = result.getString(i)
                        values.append(None if text is None else int(str(text)) if kind in {-6, 5, 4, -5} else str(text))
                    rows.append(dict(zip(names, values)))
                return rows
            finally:
                result.close()
        finally:
            statement.close()


class DamengDriver:
    name = 'dameng'
    _ALLOWED_CONFIG_KEYS = frozenset({'user', 'password', 'server', 'port', 'local_code', 'encoding', 'schema'})

    def __init__(self, credentials_file, jdbc_jar=None, timeout=20):
        self.credentials_file = Path(credentials_file).resolve()
        self.jdbc_jar = Path(jdbc_jar).resolve() if jdbc_jar else Path.home() / '.local/share/dameng/DmJdbcDriver8-8.1.5.45.jar'
        self.timeout = timeout
        self._cred_lock = threading.Lock()
        self._cred_cache = None

    def _load_credentials(self):
        stat = self.credentials_file.stat()
        stat_key = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
        with self._cred_lock:
            if self._cred_cache is not None and self._cred_cache[0] == stat_key:
                return dict(self._cred_cache[1])
        raw = json.loads(self.credentials_file.read_text())
        if not isinstance(raw, dict):
            raise ValueError('Dameng credentials must be a JSON object')
        for required in ('server', 'port', 'user', 'password'):
            if required not in raw:
                raise ValueError(f'Dameng credentials missing {required}')
        filtered = {k: v for k, v in raw.items() if k in self._ALLOWED_CONFIG_KEYS}
        with self._cred_lock:
            self._cred_cache = (stat_key, filtered)
        return dict(filtered)

    def cache_identity(self):
        config = self._load_credentials()
        return {'server': config['server'], 'port': config['port'], 'user': config['user']}

    @contextmanager
    def session(self):
        from ..execution_budget import checkpoint, remaining_timeout
        checkpoint()
        cfg = self._load_credentials()
        connection = None
        try:
            if sys.platform == 'darwin':
                import jpype
                with _JVM_LOCK:
                    if not jpype.isJVMStarted():
                        jpype.startJVM(classpath=[str(self.jdbc_jar)])
                    system = jpype.JClass('java.lang.System')
                    bypass = str(system.getProperty('socksNonProxyHosts', 'localhost|127.*|[::1]'))
                    if cfg['server'] not in bypass.split('|'):
                        system.setProperty('socksNonProxyHosts', bypass + '|' + cfg['server'])
                    jpype.JClass('java.lang.Class').forName('dm.jdbc.driver.DmDriver')
                checkpoint()
                connection = jpype.JClass('java.sql.DriverManager').getConnection(
                    f"jdbc:dm://{cfg['server']}:{int(cfg['port'])}", cfg['user'], cfg['password'])
                checkpoint()
                connection.setAutoCommit(False)
                statement = connection.createStatement()
                try:
                    statement.execute('SET TRANSACTION READ ONLY')
                finally:
                    statement.close()
                yield JDBCSession(connection, self.timeout)
            elif os.getenv('DATA_GATEWAY_DAMENG_ISOLATION') == '1':
                from .isolated_dameng import isolated_session
                with isolated_session(cfg, remaining_timeout(self.timeout)) as session:
                    yield session
            else:
                import dmPython
                connection = dmPython.connect(**cfg, autoCommit=False, connection_timeout=max(1, int(remaining_timeout(self.timeout))))
                checkpoint()
                cursor = connection.cursor()
                try:
                    cursor.execute('SET TRANSACTION READ ONLY')
                finally:
                    cursor.close()
                yield DBAPISession(connection)
        finally:
            if connection is not None:
                try:
                    connection.rollback()
                finally:
                    connection.close()

    def catalog_matches(self, tables):
        """Check exact authorized names and kinds without listing unrelated objects."""
        params = [value for table in tables for value in (table.schema, table.name)]
        expected = sorted((t.schema, t.name, t.kind) for t in tables)
        actual = []
        with self.session() as session:
            for kind, view, field in (('table', 'ALL_TABLES', 'TABLE_NAME'),
                                      ('view', 'ALL_VIEWS', 'VIEW_NAME')):
                where = ' OR '.join(f'(OWNER=? AND {field}=?)' for _ in tables)
                rows = session.read(f'SELECT OWNER,{field} FROM {view} WHERE {where}',
                                    params, max_rows=len(tables))
                actual.extend((r['OWNER'], r[field], kind) for r in rows)
        return sorted(actual) == expected

    def tables(self, schemas):
        if not schemas:
            raise ValueError('Dameng schemas must be explicitly configured')
        marks = ','.join('?' for _ in schemas)
        with self.session() as s:
            rows = s.read(f'SELECT OWNER,TABLE_NAME,NUM_ROWS FROM ALL_TABLES WHERE OWNER IN ({marks})', schemas, max_rows=100000)
            views = s.read(f'SELECT OWNER,VIEW_NAME FROM ALL_VIEWS WHERE OWNER IN ({marks})', schemas, max_rows=100000)
        return [Table(r['OWNER'], r['TABLE_NAME'], quote(r['OWNER']) + '.' + quote(r['TABLE_NAME']), row_count=int(r['NUM_ROWS']) if r['NUM_ROWS'] is not None else None) for r in rows] + [
            Table(r['OWNER'], r['VIEW_NAME'], quote(r['OWNER']) + '.' + quote(r['VIEW_NAME']), kind='view') for r in views]

    def indexes(self, table):
        with self.session() as session:
            rows = session.read('SELECT INDEX_NAME,COLUMN_NAME,COLUMN_POSITION FROM ALL_IND_COLUMNS WHERE TABLE_OWNER=? AND TABLE_NAME=? ORDER BY INDEX_NAME,COLUMN_POSITION', [table.schema, table.name], 5000)
        found = {}
        for row in rows:
            found.setdefault(row['INDEX_NAME'], []).append(row['COLUMN_NAME'])
        return [{'name': name, 'columns': columns} for name, columns in found.items()]

    def describe(self, table):
        with self.session() as s:
            fields = s.read('SELECT COLUMN_NAME,DATA_TYPE,DATA_LENGTH,DATA_PRECISION,DATA_SCALE,NULLABLE FROM ALL_TAB_COLUMNS WHERE OWNER=? AND TABLE_NAME=? ORDER BY COLUMN_ID', [table.schema, table.name], 5000)
            keys = s.read("SELECT K.COLUMN_NAME,K.POSITION FROM ALL_CONSTRAINTS C JOIN ALL_CONS_COLUMNS K ON C.OWNER=K.OWNER AND C.CONSTRAINT_NAME=K.CONSTRAINT_NAME WHERE C.OWNER=? AND C.TABLE_NAME=? AND C.CONSTRAINT_TYPE='P' ORDER BY K.POSITION", [table.schema, table.name], 1000)
        return {'columns': [_declared_column(r) for r in fields],
                'primary_key': [r['COLUMN_NAME'] for r in keys]}

    @staticmethod
    def comparison(column, operator, data_type):
        return column + ' ' + operator + ' ?'

    @staticmethod
    def ordering(column, data_type):
        return column

    @staticmethod
    def page(sql, parameters, limit, offset):
        return sql + ' OFFSET ? ROWS FETCH NEXT ? ROWS ONLY', [*parameters, offset, limit]
