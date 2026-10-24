"""Shared catalog, validation and parameterized queries for every database driver."""
import math

from .drivers import quote
from ..measurement import SourceError


class DatabaseBackend:
    def __init__(self, driver, source_id='database', schemas=None, snapshot_id=None, max_rows=1000):
        self.driver, self.source_id = driver, source_id
        self.schemas = list(schemas or [])
        self.snapshot_id, self.max_rows = snapshot_id, max_rows
        self._tables = None
        self._descriptions = {}
        self._catalog_identity = None

    def provenance(self):
        return {'data_backend': 'database', 'database_driver': self.driver.name,
                'source_instance': self.source_id, 'metadata_snapshot': self.snapshot_id or getattr(self.driver, '_loaded_snapshot_id', None),
                'source_nature': 'sqlite_snapshot' if self.driver.name == 'sqlite' else 'configured_database',
                'measurement_availability_verified': False}

    def _catalog(self, refresh=False):
        identity = self.driver.cache_identity()
        if refresh or self._tables is None or identity != self._catalog_identity:
            self._tables = self.driver.tables(self.schemas)
            self._descriptions.clear()
            self._catalog_identity = identity
        return self._tables

    def _table(self, name):
        if not isinstance(name, str) or not name:
            raise ValueError('Source table is required')
        found = [t for t in self._catalog() if name.casefold() in {t.key.casefold(), t.name.casefold()}]
        if len(found) != 1:
            raise ValueError('Unknown or ambiguous source table; use discovered schema.table')
        return found[0]

    def _page_limits(self, limit, offset):
        if type(limit) is not int or not 1 <= limit <= self.max_rows or type(offset) is not int or offset < 0:
            raise ValueError(f'limit must be 1..{self.max_rows}; offset must be nonnegative')

    def list_tables(self, schema=None, query='', limit=50, offset=0, refresh=False):
        self._page_limits(limit, offset)
        selected = [t for t in self._catalog(refresh) if (schema is None or t.schema.casefold() == schema.casefold()) and query.casefold() in t.key.casefold()]
        selected.sort(key=lambda t: t.key)
        data = [{'schema': t.schema, 'table': t.name, 'table_ref': t.key, 'kind': t.kind,
                 'category': t.category, 'readable': t.available, 'estimated_rows': t.row_count,
                 'row_count_is_exact': False} for t in selected[offset:offset+limit]]
        return {'tables': data, 'total': len(selected), 'next_offset': offset+limit if offset+limit < len(selected) else None}

    def describe_table(self, table):
        source = self._table(table)
        if source.key not in self._descriptions:
            self._descriptions[source.key] = self.driver.describe(source)
        return {'schema': source.schema, 'table': source.name, 'table_ref': source.key,
                'category': source.category, 'readable': source.available, **self._descriptions[source.key]}

    @staticmethod
    def _value(value):
        if value is None or type(value) in {str, int, bool} or type(value) is float and math.isfinite(value):
            return value
        raise ValueError('Filter values must be scalar and finite')

    def query_records(self, table, columns=None, filters=None, query='', order_by=None, limit=20, offset=0, include_total=False):
        self._page_limits(limit, offset)
        source = self._table(table)
        if not source.available:
            raise SourceError('source_not_connected', 'This table is cataloged but its data file is not connected')
        definition = self.describe_table(source.key)
        available = {c['name'].casefold(): c['name'] for c in definition['columns']}

        def column(name):
            if not isinstance(name, str) or name.casefold() not in available:
                raise ValueError('Unknown source field')
            return available[name.casefold()]

        projection = [column(x) for x in columns] if columns is not None else list(available.values())
        if not projection or len(projection) != len(set(projection)):
            raise ValueError('Select distinct source fields')
        types = {c['name']: c['data_type'] for c in definition['columns']}
        conditions, parameters = [], []
        for field, raw in (filters or {}).items():
            canonical = column(field)
            col = quote(canonical)
            op, value = ('eq', raw) if not isinstance(raw, dict) else (raw.get('op'), raw.get('value'))
            if isinstance(raw, dict) and set(raw) != {'op', 'value'}:
                raise ValueError('Filter requires only op and value')
            operators = {'eq': '=', 'ne': '<>', 'gt': '>', 'gte': '>=', 'lt': '<', 'lte': '<='}
            if op == 'range':
                if not isinstance(value, list) or len(value) != 2 or any(v is None for v in value):
                    raise ValueError('range requires [inclusive_start, exclusive_end]')
                conditions.extend([self.driver.comparison(col, '>=', types[canonical]), self.driver.comparison(col, '<', types[canonical])])
                parameters.extend(self._value(v) for v in value)
                continue
            if op not in operators:
                raise ValueError('Unsupported filter operator')
            value = self._value(value)
            if value is None:
                if op not in {'eq', 'ne'}:
                    raise ValueError('NULL supports only eq/ne')
                conditions.append(col + (' IS NULL' if op == 'eq' else ' IS NOT NULL'))
            else:
                conditions.append(self.driver.comparison(col, operators[op], types[canonical]))
                parameters.append(value)
        if query:
            if not isinstance(query, str) or len(query) > 500:
                raise ValueError('query must be at most 500 characters')
            value = '%' + query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
            expressions = [f"LOWER(CAST({quote(c['name'])} AS VARCHAR(4000))) LIKE LOWER(?) ESCAPE '\\'"
                           for c in definition['columns'] if c['data_type'].upper() not in {'BLOB', 'BINARY', 'VARBINARY', 'IMAGE'}]
            if not expressions:
                raise ValueError('Table has no searchable fields')
            conditions.append('(' + ' OR '.join(expressions) + ')')
            parameters.extend([value] * len(expressions))
        where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
        primary = definition['primary_key']
        ordering = [column(c) for c in order_by] if order_by else primary or [projection[0]]
        if not ordering:
            raise ValueError('Source order is required')
        stable = bool(primary) and set(primary).issubset(ordering)
        sql = 'SELECT ' + ','.join(quote(c) for c in projection) + ' FROM ' + source.physical + where
        sql += ' ORDER BY ' + ','.join(self.driver.ordering(quote(c), types[c]) for c in ordering)
        sql, bound = self.driver.page(sql, parameters, limit + 1, offset)
        with self.driver.session() as session:
            rows = session.read(sql, bound, limit + 1)
            total = session.read('SELECT COUNT(*) AS TOTAL FROM ' + source.physical + where, parameters, 1)[0]['TOTAL'] if include_total else None
        return {'table': source.key, 'columns': projection, 'rows': rows[:limit], 'total': int(total) if total is not None else None,
                'total_is_exact': total is not None, 'next_offset': offset+limit if len(rows) > limit else None,
                'stable_ordering': stable, 'primary_key': primary,
                'limitations': [] if stable else ['No unique ordering key; stable pagination is not guaranteed']}
