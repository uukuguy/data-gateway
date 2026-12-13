"""Shared catalog, validation and parameterized queries for every database driver."""
import math

from .declared_types import decimal_text_columns
from .drivers import quote
from ..errors import SourceError


class DatabaseBackend:
    def __init__(self, driver, source_id='database', schemas=None, snapshot_id=None, max_rows=1000, allowed_tables=()):
        self.driver, self.source_id = driver, source_id
        self.schemas = list(schemas or [])
        self.snapshot_id, self.max_rows = snapshot_id, max_rows
        self.allowed_tables = tuple(allowed_tables)
        self._tables = None
        self._descriptions = {}
        self._catalog_identity = None

    def read_identity(self, expected_revision=None):
        if expected_revision is not None and self.driver.name != 'sqlite':
            raise SourceError('source_revision_unavailable', 'Driver cannot verify the requested data revision.',
                              path='/expected_source_revision', executed=False, source_accessed=False,
                              next_action='review_source')
        identity = self.driver.cache_identity()
        if expected_revision is not None and expected_revision != self.driver.source_revision(self.source_id, identity):
            raise SourceError('source_revision_mismatch', 'Source revision changed. Restart evidence collection.',
                              path='/expected_source_revision', executed=False, next_action='restart_evidence')
        return identity

    def provenance(self):
        return {'data_backend': 'database', 'database_driver': self.driver.name,
                'source_instance': self.source_id, 'metadata_snapshot': self.snapshot_id or getattr(self.driver, '_loaded_snapshot_id', None),
                'source_nature': 'sqlite_snapshot' if self.driver.name == 'sqlite' else 'configured_database',
                'measurement_availability_verified': False}

    def _catalog(self, refresh=False):
        identity = self.driver.cache_identity()
        if refresh or self._tables is None or identity != self._catalog_identity:
            from fnmatch import fnmatchcase
            self._tables = [t for t in self.driver.tables(self.schemas) if any(fnmatchcase(t.key.casefold(), p.casefold()) for p in self.allowed_tables)]
            self._descriptions.clear()
            self._catalog_identity = identity
        return self._tables

    def refresh_query_tables(self, names):
        """A short name needs the full current catalog to rule out ambiguity."""
        previous = self._tables
        catalog = self._catalog()
        if catalog is not previous:
            return
        matches = getattr(self.driver, 'catalog_matches', None)
        if matches and all(isinstance(name, str) for name in names):
            keys = set(names)
            exact = [t for t in catalog if t.key in keys]
            if len(exact) == len(keys) == len({t.key for t in exact}) and matches(exact):
                return
        self._catalog(refresh=True)

    def _table(self, name):
        return self.require_physical_table(name)

    def require_physical_table(self, name):
        from ..errors import ArgumentRejection, unique_table_ref

        legal = 'search_data_catalog 返回的 tables[] 中 readable 为 true 的完整 table_ref'
        if not isinstance(name, str) or not name:
            raise ArgumentRejection('必须给出物理表名。本调用未执行。', path='/table',
                                    correctable=False, legal_value_source=legal)
        catalog = self._catalog()
        folded = name.casefold()
        found = [t for t in catalog if folded in {t.key.casefold(), t.name.casefold()}]
        # A full catalog reference preserves the spelling of quoted identifiers.
        exact = [t for t in found if t.key == name]
        if len(exact) == 1:
            return exact[0]
        if len(found) == 1:
            return found[0]
        if found:
            keys = sorted(t.key for t in found)
            error = ArgumentRejection(
                '物理表名有歧义。本调用未执行。请核对目录并使用大小写一致的完整 table_ref。',
                path='/table', value=name, correctable=False, example=keys[:8],
                legal_value_source=legal,
                next_action={'tool': 'search_data_catalog', 'arguments': {'query': name}})
            error.scope.update(candidate_count=len(keys), examples_truncated=len(keys) > 8)
            raise error
        suggestion = unique_table_ref(name, [(t.key, t.name) for t in catalog if t.available])
        message = '未知物理表。本调用未执行。'
        message += f' 未改写请求。唯一接近的物理表是 {suggestion}。' if suggestion else ' 没有唯一的表名改法。'
        raise ArgumentRejection(
            message, path='/table', value=name, correctable=suggestion is not None,
            suggestion=suggestion, legal_value_source=legal,
            next_action={'tool': 'search_data_catalog', 'arguments': {'refresh': True}})

    def _page_limits(self, limit, offset):
        if type(limit) is not int or not 1 <= limit <= self.max_rows or type(offset) is not int or offset < 0:
            raise ValueError(f'limit must be 1..{self.max_rows}; offset must be nonnegative')

    def list_tables(self, schema=None, query='', limit=50, offset=0, refresh=False, required_columns=None, metadata_terms=None, *, exact_table=False):
        self._page_limits(limit, offset)
        if type(exact_table) is not bool or (exact_table and (
                not isinstance(query, str) or not all(query.partition('.')[::2]) or '\x00' in query)):
            raise ValueError('exact_table requires a qualified table_ref in query')
        selected = [
            t for t in self._catalog(refresh)
            if (schema is None or t.schema.casefold() == schema.casefold())
            and (query == t.key if exact_table else query.casefold() in t.key.casefold())
        ]
        if required_columns is not None:
            from .column_search import filter_columns
            selected = filter_columns(self.driver, selected, required_columns)
        if metadata_terms is not None:
            from .column_search import match_terms
            hits = match_terms(self.driver, selected, metadata_terms)
            selected = [t for t in selected if (t.schema, t.name) in hits]
        selected.sort(key=lambda t: t.key)
        data = [{'schema': t.schema, 'table': t.name, 'table_ref': t.key, 'kind': t.kind,
                 'category': t.category, 'readable': t.available, 'estimated_rows': t.row_count,
                 'row_count_is_exact': False} for t in selected[offset:offset+limit]]
        if metadata_terms is not None:
            for item in data:
                item['metadata_matches'] = hits[item['schema'], item['table']]
                item['business_semantics_verified'] = False
        return {'tables': data, 'total': len(selected), 'next_offset': offset+limit if offset+limit < len(selected) else None}

    def describe_table(self, table, *, refresh=False):
        source = self._table(table)
        if refresh or source.key not in self._descriptions:
            self._descriptions[source.key] = self.driver.describe(source)
        return {'schema': source.schema, 'table': source.name, 'table_ref': source.key,
                'category': source.category, 'readable': source.available, **self._descriptions[source.key]}

    @staticmethod
    def _value(value):
        if value is None or type(value) in {str, int, bool} or type(value) is float and math.isfinite(value):
            return value
        raise ValueError('Filter values must be scalar and finite')

    def query_records(self, table, columns=None, filters=None, query='', order_by=None, limit=20, offset=0, include_total=False, _unordered=False, _temporal_index=False):
        from ..errors import ArgumentRejection, unique_near_name
        self._page_limits(limit, offset)
        source = self.require_physical_table(table)
        if not source.available:
            raise SourceError('source_not_connected', 'This table is cataloged but its data file is not connected')
        definition = self.describe_table(source.key)
        types = {c['name']: c['data_type'] for c in definition['columns']}
        # Quoted identifiers can differ even when their Unicode folds match.
        available = {}
        for column in types:
            key = column.casefold()
            available[key] = column if key not in available else None

        def field(name, path):
            if isinstance(name, str) and name in types:
                return name
            if isinstance(name, str) and name.casefold() in available:
                match = available[name.casefold()]
                if match is None:
                    raise ArgumentRejection(
                        '多个源字段忽略大小写后相同，请使用目录中的精确字段名。本调用未执行。',
                        path=path, value=name, executed=False, correctable=False,
                        legal_value_source='该物理表 describe_source_table 或 describe_data_table 的 columns[].name。')
                return match
            suggestion = unique_near_name(name, types) if isinstance(name, str) else None
            message = '未知源字段。本调用未执行。'
            message += f' 未改写请求。唯一接近的字段是 {suggestion}。' if suggestion else ' 没有唯一的字段改法。'
            raise ArgumentRejection(
                message, path=path, value=name if isinstance(name, str) else None, executed=False,
                correctable=suggestion is not None, suggestion=suggestion,
                legal_value_source='该物理表 describe_source_table 或 describe_data_table 的 columns[].name。搜索不完整时不是全量名单。')

        projection = [field(item, f'/columns/{index}') for index, item in enumerate(columns)] if columns is not None else list(types)
        if not projection or len(projection) != len(set(projection)):
            raise ValueError('Select distinct source fields')
        decimal_text = decimal_text_columns(self.driver.name, definition['columns'])
        for name in decimal_text:
            types[name] = 'DECIMAL'
        conditions, parameters = [], []
        temporal_identity = None
        for field_name, raw in (filters or {}).items():
            canonical = field(field_name, '/filters/' + str(field_name).replace('~', '~0').replace('/', '~1'))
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
                # Only mapped series opt in, and only a leading temporal key is eligible.
                # Keep the semantic comparisons above; this is an exact storage prefilter.
                if (_temporal_index and self.driver.name == 'sqlite'
                        and definition['primary_key'][:1] == [canonical]
                        and types[canonical].upper() in {'DATE', 'TIMESTAMP', 'DATETIME', 'TIME'}):
                    candidate_identity = self.driver.cache_identity()
                    candidates = self.driver.temporal_candidates(source, canonical, value)
                    if candidates is not None:
                        temporal_identity = candidate_identity
                        conditions.append(col + ' IN (' + ','.join('?' for _ in candidates) + ')' if candidates else '1=0')
                        parameters.extend(candidates)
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
        if order_by:
            example = []
            problem = None
            for index, item in enumerate(order_by):
                if isinstance(item, str) and item.casefold() in available:
                    example.append(field(item, f'/order_by/{index}'))
                    continue
                if isinstance(item, str) and item.startswith('-') and item[1:].casefold() in available:
                    example.append(field(item[1:], f'/order_by/{index}'))
                    problem = problem or (index, item, 'descending')
                    continue
                problem = problem or (index, item, 'unknown')
            if problem:
                index, item, kind = problem
                if kind == 'descending':
                    raise ArgumentRejection(
                        'order_by 不接受前导 "-"，也不表示倒序。只接受原字段名并按升序排列。本调用未执行。',
                        path=f'/order_by/{index}', value=item, executed=False, correctable=True, example=example,
                        legal_value_source='该物理表 describe_source_table 或 describe_data_table 的 columns[].name')
                field(item, f'/order_by/{index}')
            ordering = example
        else:
            ordering = primary or [projection[0]]
        if not ordering:
            raise ValueError('Source order is required')
        stable = not _unordered and bool(primary) and set(primary).issubset(ordering) and not decimal_text.intersection(primary)
        sql = 'SELECT ' + ','.join(quote(c) for c in projection) + ' FROM ' + source.physical + where
        if not _unordered:sql += ' ORDER BY ' + ','.join(self.driver.ordering(quote(c), types[c]) for c in ordering)
        sql, bound = self.driver.page(sql, parameters, limit + 1, offset)
        with self.driver.session() as session:
            rows = session.read(sql, bound, limit + 1)
            total = session.read('SELECT COUNT(*) AS TOTAL FROM ' + source.physical + where, parameters, 1)[0]['TOTAL'] if include_total else None
        if temporal_identity is not None and temporal_identity != self.driver.cache_identity():
            raise SourceError('source_changed', 'Source changed during indexed time-range query')
        return {'table': source.key, 'columns': projection, 'rows': rows[:limit], 'total': int(total) if total is not None else None,
                'total_is_exact': total is not None, 'next_offset': offset+limit if len(rows) > limit else None,
                'stable_ordering': stable, 'primary_key': primary,
                'limitations': [] if stable else ['No unique ordering key; stable pagination is not guaranteed']}
