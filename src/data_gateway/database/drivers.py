"""Database engines: connection, dialect and physical catalog only; no business rules."""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
import json
import re
from pathlib import Path
import sqlite3
import sys
import threading
import time

from ..measurement import SourceError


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


def _time_key(value):
    # Compare source-local ISO timestamps without dropping fractional-second precision.
    fraction = re.search(r'(?<=:\d{2})\.(\d+)(?=Z|[+-]\d{2}:\d{2}|$)', value)
    subsecond = Decimal('0.' + fraction.group(1)) if fraction else Decimal(0)
    whole = value[:fraction.start()] + value[fraction.end():] if fraction else value
    if re.match(r'^\d{2}:\d{2}', whole):
        whole = '1970-01-01T' + whole
    stamp = datetime.fromisoformat(whole.replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return Decimal(int(stamp.timestamp())) + subsecond


def _compare_time(a, b):
    left, right = _time_key(a), _time_key(b)
    return (left > right) - (left < right)


def _temporal(data_type):
    return data_type.upper() in {'DATE', 'TIMESTAMP', 'DATETIME', 'TIME'}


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
        finally:
            cursor.close()


class SQLiteDriver:
    name = 'sqlite'

    def __init__(self, data_path=None, metadata_path=None, timeout=20):
        self.data_path = Path(data_path).resolve() if data_path else None
        self.metadata_path = Path(metadata_path).resolve() if metadata_path else self.data_path
        if self.metadata_path is None:
            raise ValueError('SQLite metadata_path or data_path is required')
        self.timeout = timeout

    def cache_identity(self):
        paths = {str(p): p for p in [self.metadata_path, self.data_path] if p is not None}
        if any(not p.is_file() for p in paths.values()):
            raise SourceError('source_not_connected', 'Configured SQLite file is not available')
        return {name: [p.stat().st_ino, p.stat().st_size, p.stat().st_mtime_ns] for name, p in paths.items()}

    @contextmanager
    def session(self):
        connection = sqlite3.connect(self.metadata_path.as_uri() + '?mode=ro', uri=True, timeout=self.timeout)
        try:
            if self.data_path and self.data_path != self.metadata_path:
                connection.execute('ATTACH DATABASE ? AS data', (self.data_path.as_uri() + '?mode=ro',))
            connection.create_collation('DG_TIME', _compare_time)
            connection.create_collation('DG_DECIMAL', lambda a, b: (Decimal(a) > Decimal(b)) - (Decimal(a) < Decimal(b)))
            connection.execute('PRAGMA query_only=ON')
            deadline = time.monotonic() + self.timeout
            connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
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

    def describe(self, table):
        if table.stored_schema is not None:
            raw = table.stored_schema
            primary = sorted((r for r in raw.get('primary_and_unique_keys', []) if r.get('CONSTRAINT_TYPE') == 'P'), key=lambda r: int(r['POSITION']))
            declarations = {c['COLUMN_NAME']: c for c in raw.get('source_columns', [])}
            fields = [_declared_column(declarations[c['name']]) if c['name'] in declarations else
                      dict(name=c['name'], data_type=c['type_name'], precision=c.get('precision'), scale=c.get('scale'))
                      for c in raw['columns']]
            return {'columns': fields, 'primary_key': [r['COLUMN_NAME'] for r in primary], 'source_schema': raw}
        with self.session() as s:
            # PRAGMA identifiers come only from the physical catalog, never request SQL.
            cursor = s.connection.execute('PRAGMA main.table_info(' + quote(table.name) + ')')
            fields = cursor.fetchall()
            return {'columns': [{'name': r[1], 'data_type': r[2], 'nullable': not bool(r[3])} for r in fields],
                    'primary_key': [r[1] for r in sorted(fields, key=lambda r: r[5]) if r[5]]}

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
            statement.setQueryTimeout(max(1, int(self.timeout)))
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

    def __init__(self, credentials_file, jdbc_jar=None, timeout=20):
        self.credentials_file = Path(credentials_file).resolve()
        self.jdbc_jar = Path(jdbc_jar).resolve() if jdbc_jar else Path.home() / '.local/share/dameng/DmJdbcDriver8-8.1.5.45.jar'
        self.timeout = timeout

    def cache_identity(self):
        config = json.loads(self.credentials_file.read_text())
        return {'server': config['server'], 'port': config['port'], 'user': config['user']}

    @contextmanager
    def session(self):
        cfg = json.loads(self.credentials_file.read_text())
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
                connection = jpype.JClass('java.sql.DriverManager').getConnection(
                    f"jdbc:dm://{cfg['server']}:{int(cfg['port'])}", cfg['user'], cfg['password'])
                connection.setAutoCommit(False)
                yield JDBCSession(connection, self.timeout)
            else:
                import dmPython
                connection = dmPython.connect(**cfg, autoCommit=False, connection_timeout=max(1, int(self.timeout)))
                yield DBAPISession(connection)
        finally:
            if connection is not None:
                try:
                    connection.rollback()
                finally:
                    connection.close()

    def tables(self, schemas):
        if not schemas:
            raise ValueError('Dameng schemas must be explicitly configured')
        marks = ','.join('?' for _ in schemas)
        with self.session() as s:
            rows = s.read(f'SELECT OWNER,TABLE_NAME,NUM_ROWS FROM ALL_TABLES WHERE OWNER IN ({marks})', schemas, max_rows=100000)
            views = s.read(f'SELECT OWNER,VIEW_NAME FROM ALL_VIEWS WHERE OWNER IN ({marks})', schemas, max_rows=100000)
        return [Table(r['OWNER'], r['TABLE_NAME'], quote(r['OWNER']) + '.' + quote(r['TABLE_NAME']), row_count=int(r['NUM_ROWS']) if r['NUM_ROWS'] is not None else None) for r in rows] + [
            Table(r['OWNER'], r['VIEW_NAME'], quote(r['OWNER']) + '.' + quote(r['VIEW_NAME']), kind='view') for r in views]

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
