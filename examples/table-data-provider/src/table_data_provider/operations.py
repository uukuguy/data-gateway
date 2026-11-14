"""数据方自己的表操作，供 MCP、HTTP 和进程内函数共用。

MCP 与 HTTP 用标准库读取 sqlite。进程内函数只调用网关已经打开的数据源，本模块不导入 data-gateway。
"""
from pathlib import Path
import json
import sqlite3
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, validate_call


class Result(BaseModel):
    """目录工具的读取结果。字段对齐网关要校验的结果对象，但定义在本包内。"""
    model_config = ConfigDict(extra='forbid')
    status: Literal['ok', 'partial', 'unavailable', 'error']
    data: Any = None
    gaps: list[Any] = Field(default_factory=list)
    provenance: dict[str, Any] = Field(default_factory=dict)
    calculation: dict[str, Any] | None = None


class NativeRecordPage(BaseModel):
    """Native read result. This is not the gateway Result contract."""
    model_config = ConfigDict(extra='forbid')
    code: str
    columns: list[str]
    rows: list[dict[str, Any]]
    next_offset: int | None = None


def _quote(name):
    if not isinstance(name, str) or not name or '\x00' in name:
        raise ValueError('非法标识符')
    return '"' + name.replace('"', '""') + '"'


class SqliteTables:
    """Equality filters and pages over one sqlite file. Names come from the catalog, not from raw SQL."""

    def __init__(self, path, schemas, source_id, origin, max_rows):
        self.path, self.schemas = path, list(schemas)
        self.source_id, self.origin, self.max_rows = source_id, origin, max_rows

    def _connect(self):
        connection = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    def _read(self, function):
        connection = self._connect()
        try:
            return function(connection)
        finally:
            connection.close()

    def _limits(self, limit, offset):
        if type(limit) is not int or not 1 <= limit <= self.max_rows or type(offset) is not int or offset < 0:
            raise ValueError(f'limit 必须在 1 到 {self.max_rows} 之间，offset 必须大于等于 0')

    def _schema(self, table):
        if not isinstance(table, str) or table.count('.') != 1:
            raise ValueError('表名必须是 schema.table')
        schema, name = table.split('.', 1)
        allowed = {item.casefold() for item in self.schemas}
        if schema.casefold() not in allowed or not name:
            raise ValueError('表不在可见 schema 中')
        return name

    def _physical(self, connection, name):
        row = connection.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name = ? COLLATE NOCASE", (name,)).fetchone()
        if row is None or row['name'].startswith(('sqlite_', '_dg_')):
            raise ValueError('未知表')
        return row['name']

    def _columns(self, connection, physical):
        rows = connection.execute('PRAGMA table_info(' + _quote(physical) + ')').fetchall()
        columns = [{'name': row['name'], 'data_type': row['type'] or '', 'nullable': not row['notnull']} for row in rows]
        if not columns:
            raise ValueError('未知表')
        return columns, [row['name'] for row in rows if row['pk']]

    def list_tables(self, query='', limit=50, offset=0):
        self._limits(limit, offset)
        if 'main' not in {item.casefold() for item in self.schemas}:
            return {'tables': [], 'total': 0, 'next_offset': None}
        needle = query.casefold()
        names = self._read(lambda connection: [row['name'] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','view') ORDER BY name")])
        found = []
        for name in names:
            if name.startswith(('sqlite_', '_dg_')):
                continue
            ref = 'main.' + name
            if needle and needle not in ref.casefold():
                continue
            found.append({'schema': 'main', 'table': name, 'table_ref': ref})
        page = found[offset:offset + limit]
        return {'tables': page, 'total': len(found), 'next_offset': offset + limit if offset + limit < len(found) else None}

    def describe_table(self, table):
        name = self._schema(table)
        def read(connection):
            physical = self._physical(connection, name)
            return (physical, *self._columns(connection, physical))
        physical, columns, primary = self._read(read)
        return {'schema': 'main', 'table': physical, 'table_ref': 'main.' + physical, 'columns': columns, 'primary_key': primary}

    def query_records(self, table, columns=None, filters=None, limit=20, offset=0):
        self._limits(limit, offset)
        name = self._schema(table)
        def read(connection):
            physical = self._physical(connection, name)
            described, primary = self._columns(connection, physical)
            known = {column['name'].casefold(): column['name'] for column in described}
            selected = list(known.values()) if columns is None else [_known(known, item) for item in columns]
            if not selected or len(selected) != len(set(selected)):
                raise ValueError('字段必须取自该表且不能重复')
            clauses, parameters = [], []
            for key, value in (filters or {}).items():
                column = _known(known, key)
                clause, bound = _equality(column, value)
                clauses.append(clause)
                parameters.extend(bound)
            order = primary or selected[:1]
            sql = 'SELECT ' + ','.join(_quote(column) for column in selected) + ' FROM ' + _quote(physical)
            if clauses:
                sql += ' WHERE ' + ' AND '.join(clauses)
            sql += ' ORDER BY ' + ','.join(_quote(column) for column in order) + ' LIMIT ? OFFSET ?'
            fetched = connection.execute(sql, [*parameters, limit + 1, offset]).fetchall()
            rows = [{column: _cell(row[column]) for column in selected} for row in fetched[:limit]]
            return physical, selected, rows, len(fetched) > limit
        physical, selected, rows, more = self._read(read)
        return {'table': 'main.' + physical, 'columns': selected, 'rows': rows,
                'next_offset': offset + limit if more else None}


def _known(known, name):
    if not isinstance(name, str) or name.casefold() not in known:
        raise ValueError('未知字段')
    return known[name.casefold()]


def _equality(column, raw):
    """Scalar equality, or the gateway's {op: eq, value} form. Other operators are refused."""
    if isinstance(raw, dict):
        if set(raw) != {'op', 'value'} or raw.get('op') != 'eq':
            raise ValueError('只接受等值过滤')
        raw = raw.get('value')
    if raw is None:
        return _quote(column) + ' IS NULL', []
    if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
        raise ValueError('过滤值只能是字符串、数字或空')
    return _quote(column) + ' = ?', [raw]


def _cell(value):
    if isinstance(value, bytes):
        return value.hex()
    return value


def _database(path):
    config = json.loads(Path(path).read_text())
    database = config.get('database')
    if not isinstance(database, dict):
        raise ValueError('配置需要 database 对象')
    if database.get('driver') != 'sqlite':
        raise ValueError('本示例只读取 sqlite 文件')
    raw = database.get('data_path')
    if not isinstance(raw, str) or not raw:
        raise ValueError('sqlite 需要 data_path')
    file_path = Path(raw)
    if not file_path.is_absolute():
        file_path = Path(path).resolve().parent / file_path
    file_path = file_path.resolve()
    if not file_path.is_file():
        raise ValueError('sqlite 文件不存在')
    schemas = database.get('schemas') or ['main']
    if not isinstance(schemas, list) or not schemas or any(not isinstance(item, str) or not item for item in schemas):
        raise ValueError('schemas 必须是非空名称列表')
    source_id = database.get('source_id') or 'table-data-provider'
    if not isinstance(source_id, str) or not source_id:
        raise ValueError('source_id 必须是非空字符串')
    origin = database.get('origin') or 'synthetic'
    max_rows = database.get('max_rows', 1000)
    if type(max_rows) is not int or not 1 <= max_rows <= 5000:
        raise ValueError('max_rows 必须在 1 到 5000 之间')
    return SqliteTables(file_path, schemas, source_id, origin, max_rows)


class TableOperations:
    def __init__(self, backend):
        self.backend = backend

    @classmethod
    def from_file(cls, path):
        return cls(_database(path))

    def _ok(self, operation, data):
        provenance = {}
        source_id = getattr(self.backend, 'source_id', None)
        origin = getattr(self.backend, 'origin', None)
        if isinstance(source_id, str) and source_id:
            provenance['source_id'] = source_id
        if isinstance(origin, str) and origin:
            provenance['origin'] = origin
        return {'status': 'ok', 'data': data, 'gaps': [], 'provenance': provenance, 'calculation': {'operation': operation}}

    @validate_call
    def catalog_list_tables(self, query: str = '', limit: int = 50, offset: int = 0) -> Result:
        """列出可见表；保留准确表引用，不证明记录覆盖完整。"""
        return self._ok('table_catalog', self.backend.list_tables(query=query, limit=limit, offset=offset))

    @validate_call
    def catalog_describe_table(self, table: str) -> Result:
        """读取实际字段、原始类型及主键，不推断业务含义和单位。"""
        return self._ok('table_definition', self.backend.describe_table(table=table))

    @validate_call
    def catalog_read_rows(self, table: str, columns: list[str] | None = None, filters: dict[str, str | int | float | None] | None = None, limit: int = 20, offset: int = 0) -> Result:
        """参数绑定的等值过滤和分页查询；不接收SQL。"""
        return self._ok('table_records', self.backend.query_records(table=table, columns=columns, filters=filters, limit=limit, offset=offset))

    @validate_call
    def native_records(self, code: str, limit: int = 20, offset: int = 0, columns: list[str] | None = None, match: dict | None = None) -> NativeRecordPage:
        """按表引用读取记录。code 是 schema.table。match 沿用参数绑定过滤。不接收 SQL，也不做文本搜索或指定排序。"""
        page = self.backend.query_records(table=code, columns=columns, filters=match, limit=limit, offset=offset)
        return NativeRecordPage(code=code, columns=page['columns'], rows=page['rows'], next_offset=page['next_offset'])
