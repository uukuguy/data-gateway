"""Bounded relational exploration compiled from discovered identifiers and bound values."""
import hashlib
import json
import re
import time
from .declared_types import decimal_text_columns, numeric_type, temporal_kind, valid_temporal_bound
from .aggregate_review import aggregate_review, observe_aggregates
from .join_review import key_counts_sql, composite_keys, join_review, observe_keys
from .drivers import quote, range_key
from .field_candidates import column_comments, field_context
from .foreign_keys import require_declared_join
from ..errors import SourceError
from ..errors import ArgumentRejection


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _next_day_bound(value):
    """Exclusive end one calendar day after a stored timestamp, keeping its text shape."""
    text = str(value).strip()
    match = re.match(r'^(\d{4})-(\d{2})-(\d{2})([ T].*)?$', text)
    if not match:
        return None
    from datetime import date, timedelta
    try:
        day = date(int(match.group(1)), int(match.group(2)), int(match.group(3))) + timedelta(days=1)
    except ValueError:
        return None
    rest = match.group(4) or ''
    if not rest:
        return day.isoformat()
    fraction = '.000000' if '.' in rest else ''
    return f'{day.isoformat()}{rest[0]}00:00:00{fraction}'


class Exploration:
    def __init__(self, backend, aggregate_cache_path=None, *, service_instance=None,
                 data_environment='unknown'):
        self.service_instance = service_instance
        self.data_environment = data_environment
        self.backend = backend
        self.aggregate_cache_path = aggregate_cache_path

    def _check_revision(self, revision, *, executed):
        if self.backend.driver.cache_identity() != revision:
            raise SourceError('source_changed', 'Source changed; prepare again', executed=executed)

    def _compile(self, request, expected_revision=None):
        revision = self.backend.read_identity(expected_revision)
        allowed = {'table', 'expected_field_context_sha256', 'join_coverage_check', 'join_key_check', 'base_key_check', 'columns', 'filters', 'joins', 'group_by', 'aggregates', 'limit'}
        if not isinstance(request, dict):
            raise ArgumentRejection('request must be an object. 本调用未执行。', path='/request', value=request)
        unknown = sorted(set(request) - allowed)
        if unknown:
            key = unknown[0]
            error = ArgumentRejection('Unknown query attributes: ' + ', '.join(unknown) + '。本调用未执行。',
                path='/request/' + key.replace('~', '~0').replace('/', '~1'), value=request[key],
                correctable=False, legal_value_source='describe_gateway_contract: execute_data_query request; allowed: ' + ', '.join(sorted(allowed)))
            error.scope['rejected_attributes'] = [{'path':'/request/' + k.replace('~', '~0').replace('/', '~1'), 'value':request[k]} for k in unknown]
            raise error
        limit = request.get('limit', 100)
        self.backend._page_limits(limit, 0)
        aliases, types, tables = {}, {}, []
        # Dameng cache_identity identifies the connection, not the current schema.
        # Recheck each authorized table once per compilation, including join targets.
        schema_bindings = {}
        decimal_text = set()
        uses_decimal_text = False

        def add(name, alias, path):
            if not re.fullmatch('[a-z][a-z0-9_]{0,15}', alias) or alias in aliases:
                raise ValueError('Use distinct short lower-case aliases')
            try:
                table = self.backend.require_physical_table(name)
            except ArgumentRejection as error:
                error.scope['path'] = path
                raise
            if not table.available:
                raise SourceError('source_not_connected', 'Requested table is not connected')
            if self.backend.driver.name == 'dameng':
                if table.key not in schema_bindings:
                    current = self.backend.describe_table(table.key, refresh=True)
                    if not current['columns']:
                        raise SourceError('schema_unavailable', 'No visible column definitions. Rediscover the table.',
                                          path=path, executed=False)
                    schema_bindings[table.key] = {
                        'columns': current['columns'], 'primary_key': current['primary_key'],
                        'physical': table.physical, 'kind': table.kind}
                desc = schema_bindings[table.key]
            else:
                desc = self.backend.describe_table(table.key)
            if alias == 't' and request.get('expected_field_context_sha256') is not None:
                definition = current if self.backend.driver.name == 'dameng' else desc
                comments = column_comments(self.backend.driver, definition)
                if field_context(definition, comments) != request['expected_field_context_sha256']:
                    raise SourceError('field_context_changed', 'Rediscover base columns and review field matches again.',
                                      path='/request/expected_field_context_sha256', executed=False,
                                      next_action={'tool': 'describe_data_table', 'arguments': {'table': name}})
            aliases[alias] = table
            decimal_text.update((alias, key) for key in decimal_text_columns(self.backend.driver.name, desc['columns']))
            types[alias] = {c['name']: c['data_type'] for c in desc['columns']}
            tables.append({'alias': alias, 'table_ref': table.key, 'estimated_rows': table.row_count,
                           'schema_sha256': _fingerprint([desc['columns'], desc['primary_key']]),
                           'row_count_is_exact': False, 'primary_key': desc['primary_key']})
            return table.physical + ' ' + quote(alias)

        def field(ref, path, *, projected=False):
            nonlocal uses_decimal_text
            alias, sep, name = ref.partition('.') if isinstance(ref, str) else ('', '', '')
            if not sep or alias not in aliases:
                raise ArgumentRejection('Use a declared alias and field name. The base alias is t.',
                    path=path, correctable=False, legal_value_source='request.table and preceding request.joins[].alias',
                    next_action='review_aliases')
            if name not in types[alias]:
                raise ArgumentRejection('Field absent from the current table definition. Verify its meaning before preparing again.',
                    path=path, correctable=False, legal_value_source='describe_data_table columns[].name',
                    next_action={'tool':'describe_data_table', 'arguments':{'table':aliases[alias].key}})
            expression = quote(alias) + '.' + quote(name)
            if (alias, name) in decimal_text:
                uses_decimal_text = True
                # Comparisons, joins and extrema already call the driver with this type.
                if projected:
                    expression = self.backend.driver.ordering(expression, 'DECIMAL')
                return expression, 'DECIMAL'
            return expression, types[alias][name]

        joins = request.get('joins', [])
        if not isinstance(joins, list) or len(joins) > 2:
            raise ValueError('At most two explicit equality joins')
        # A cached table can have become a view, or a short name can be ambiguous.
        base = request.get('table')
        if self.backend.driver.name == 'dameng' and isinstance(base, str) and base:
            self.backend.refresh_query_tables([base] + [j.get('table') for j in joins if isinstance(j, dict)])
        base_source = source = add(base, 't', '/request/table')
        paired = request.get('join_coverage_check') is not None
        base_conditions, base_parameters = [], []
        for join_index, join in enumerate(joins):
            if set(join) - {'additional_pairs', 'foreign_key_direction'} != {'table', 'alias', 'left', 'right', 'kind'} or join['kind'] not in {'inner', 'left'}:
                raise ValueError('Join requires table, alias, left, right, kind=inner|left')
            extra = join.get('additional_pairs', [])
            if not isinstance(extra, list) or len(extra) > 39:
                raise ValueError('At most 40 equality pairs per join')
            path = f'/request/joins/{join_index}'
            left, left_type = field(join['left'], path + '/left')
            target = add(join['table'], join['alias'], path + '/table')
            left_alias = join['left'].partition('.')[0]
            seen = {'left': set(), 'right': set()}
            predicates = []
            for index, pair in enumerate([join, *extra]):
                if index and (not isinstance(pair, dict) or set(pair) != {'left', 'right'}):
                    raise ValueError('Each additional join pair requires left and right')
                pair_path = path if not index else f'{path}/additional_pairs/{index - 1}'
                for side, required in (('left', left_alias), ('right', join['alias'])):
                    ref = pair[side]
                    if not isinstance(ref, str) or ref.partition('.')[0] != required or ref in seen[side]:
                        raise ArgumentRejection(
                            'Use distinct fields from the same two aliases in each equality pair.',
                            path=pair_path + '/' + side, correctable=False,
                            legal_value_source=required, next_action='review_aliases')
                    seen[side].add(ref)
                if index:
                    left, left_type = field(pair['left'], pair_path + '/left')
                right, _ = field(pair['right'], pair_path + '/right')
                predicates.append(self.backend.driver.ordering(left, left_type) + '=' + right)
            require_declared_join(self.backend, join, aliases, types, path)
            source += ' ' + join['kind'].upper() + ' JOIN ' + target + ' ON ' + ' AND '.join(predicates)
        parameters, conditions = [], []
        precision_time_filter = False
        windows = {}
        filters = request.get('filters', [])
        if not isinstance(filters, list) or len(filters) > 30:
            raise ValueError('At most 30 filters')
        membership_values = 0
        for filter_index, f in enumerate(filters):
            if set(f) != {'field', 'op', 'value'}:
                raise ValueError('Filter requires field, op, value')
            col, dtype = field(f['field'], f'/request/filters/{filter_index}/field')
            start_condition, start_param = len(conditions), len(parameters)
            op, value = f['op'], f['value']
            temporal = temporal_kind(dtype)
            if temporal and dtype.upper() not in {'DATE', 'TIMESTAMP', 'DATETIME', 'TIME'}:
                precision_time_filter = True
            if op == 'in':
                if not isinstance(value, list) or not value or None in value:
                    raise ValueError('in requires a nonempty list of non-null values')
                membership_values += len(value)
                if membership_values > 100:
                    raise ValueError('At most 100 values across all in filters')
                # Preserve the driver's decimal and time comparison semantics.
                equal = self.backend.driver.comparison(col, '=', dtype)
                conditions.append('(' + ' OR '.join([equal] * len(value)) + ')')
                parameters.extend(self.backend._value(v) for v in value)
            elif op == 'range':
                if not isinstance(value, list) or len(value) != 2 or None in value:
                    raise ValueError('range requires inclusive start and exclusive end')
                if temporal:
                    for bound, v in enumerate(value):
                        if not valid_temporal_bound(temporal, v):
                            raise ArgumentRejection(
                                'TIME requires clock bounds. DATE, DATETIME and TIMESTAMP require calendar bounds.',
                                path=f'/request/filters/{filter_index}/value/{bound}', correctable=False)
                    zoned, start = range_key(value[0], self.backend.driver.name)
                    end_zoned, end = range_key(value[1], self.backend.driver.name)
                    window = windows.setdefault(f['field'], {'kind': temporal, 'indexes': [], 'zoned': zoned,
                                                            'start': start, 'end': end})
                    if zoned != end_zoned or zoned != window['zoned']:
                        raise ArgumentRejection('Use consistent timezone conventions for each time field.',
                                                path=f'/request/filters/{filter_index}/value', correctable=False)
                    window['start'] = max(start, window['start'])
                    window['end'] = min(end, window['end'])
                    if window['start'] >= window['end']:
                        raise ArgumentRejection('Time ranges on the same field must have a nonempty intersection.',
                                                path=f'/request/filters/{filter_index}/value', correctable=False)
                    window['indexes'].append(filter_index)
                for symbol, v in zip(['>=', '<'], value):
                    conditions.append(self.backend.driver.comparison(col, symbol, dtype))
                    parameters.append(self.backend._value(v))
            elif op in {'eq', 'ne', 'gt', 'gte', 'lt', 'lte'}:
                value = self.backend._value(value)
                if value is None:
                    if op not in {'eq', 'ne'}:
                        raise ValueError('NULL supports eq/ne')
                    conditions.append(col + (' IS NULL' if op == 'eq' else ' IS NOT NULL'))
                else:
                    symbol = {'eq':'=', 'ne':'<>', 'gt':'>', 'gte':'>=', 'lt':'<', 'lte':'<='}[op]
                    conditions.append(self.backend.driver.comparison(col, symbol, dtype))
                    parameters.append(value)
            else:
                raise ValueError('Unsupported filter operator')
            if paired and f['field'].startswith('t.'):
                base_conditions.extend(conditions[start_condition:])
                base_parameters.extend(parameters[start_param:])
        groups = request.get('group_by', [])
        aggregates = request.get('aggregates', [])
        baseline = request.get('base_key_check') is not None
        check_name = 'base_key_check' if baseline else 'join_key_check'
        check = request.get(check_name)
        if paired:
            check_name = 'join_coverage_check'
            check = request[check_name]
            alias = 't'
            key = tables[0]['primary_key'] or []
            if (not joins or baseline or request.get('join_key_check') is not None
                    or request.get('columns', []) != [] or groups or aggregates
                    or not 1 <= len(key) <= 40 or any(k not in types['t'] for k in key)
                    or check != ['t.' + k for k in key]):
                raise ArgumentRejection(
                    'Keep joins and filters, use the complete base primary key and no other projection.',
                    path='/request/join_coverage_check', correctable=False,
                    legal_value_source='join_review.coverage_projection', next_action='prepare_again')
        elif check is not None:
            alias = next((alias for alias, key in composite_keys(tables, types).items() if key == check), None)
            wrong_scope = (bool(joins) or request.get('join_key_check') is not None) if baseline else not joins
            if wrong_scope or alias is None or request.get('columns', []) != [] or groups or aggregates:
                raise ArgumentRejection(
                    'Use one complete ordered composite primary key and no other projection. '
                    'base_key_check requires an unjoined base table. join_key_check requires joins.',
                    path='/request/' + check_name, correctable=False,
                    legal_value_source='join_review.base_count_check' if baseline else 'join_review.composite_key_projections',
                    next_action='prepare_again')
        columns = request.get('columns', groups if aggregates or check is not None else ['t.' + x for x in types['t']][:20])
        if not all(isinstance(x, list) for x in [groups, aggregates, columns]) or len(columns)+len(aggregates)>40:
            raise ValueError('Select at most 40 outputs')
        if groups and not aggregates or aggregates and columns != groups:
            raise ArgumentRejection('Aggregate projections must exactly equal group_by; group_by requires aggregates. 本调用未执行。', path='/request/columns' if aggregates else '/request/group_by', value=columns if aggregates else groups, example=groups if aggregates else None, legal_value_source='describe_gateway_contract: execute_data_query request columns/group_by/aggregates', correctable=False)
        projections, names, numeric = [], [], False
        projection_key = 'columns' if 'columns' in request else 'group_by' if aggregates else 'table'
        for index, ref in enumerate(columns):
            path = '/request/table' if projection_key == 'table' else f'/request/{projection_key}/{index}'
            expression, _ = field(ref, path, projected=True)
            projections.append(expression + ' AS ' + quote(ref)); names.append(ref)
        for aggregate_index, a in enumerate(aggregates):
            if set(a) != {'op', 'field', 'as'} or a['op'] not in {'count', 'count_distinct', 'min', 'max', 'sum', 'avg'}:
                raise ValueError('Aggregate requires op=count|count_distinct|min|max|sum|avg, field, as')
            name = a['as']
            if not isinstance(name, str) or not re.fullmatch('[A-Za-z][A-Za-z0-9_]{0,31}', name):
                raise ValueError('Use a short aggregate alias')
            expr, dtype = ('*', '') if a['field'] == '*' and a['op'] == 'count' else field(a['field'], f'/request/aggregates/{aggregate_index}/field')
            if a['op'] in {'sum', 'avg'}:
                if not numeric_type(dtype):
                    raise ValueError('Numeric aggregation requires a declared numeric field; no implicit text cast')
                numeric = True
            if a['op'] in {'min', 'max', 'count_distinct'}:
                expr = self.backend.driver.ordering(expr, dtype)
            expression = 'COUNT(DISTINCT '+expr+')' if a['op']=='count_distinct' else a['op'].upper()+'('+expr+')'
            projections.append(expression+' AS '+quote(name)); names.append(name)
        if check is not None:
            fields = [field(ref, f'/request/{check_name}/{i}', projected=True)[0] for i, ref in enumerate(check)]
            names, sql = key_counts_sql(fields, alias, quote, source, conditions, baseline=baseline)
            if paired:
                base_names, base_sql = key_counts_sql(fields, alias, quote, base_source, base_conditions, baseline=True)
                names = base_names + names
                sql = f'SELECT * FROM ({base_sql}) "dg_base" CROSS JOIN ({sql}) "dg_joined"'
                parameters = base_parameters + parameters
        else:
            if not names or len(names) != len(set(names)):
                raise ValueError('Select nonempty unique output names')
            sql = 'SELECT '+','.join(projections)+' FROM '+source
            if conditions: sql += ' WHERE '+' AND '.join(conditions)
            if groups: sql += ' GROUP BY '+','.join(field(x, f'/request/group_by/{i}', projected=True)[0] for i, x in enumerate(groups))
        # Ordering by all selected values is deterministic for distinct values, not a unique row identity.
        sql += ' ORDER BY '+','.join(str(i+1) for i in range(len(names)))
        identity = {'request':request, 'source':self.backend.source_id, 'revision':revision,
                    'service_instance':self.service_instance, 'data_environment':self.data_environment}
        if schema_bindings:
            identity['schema_bindings'] = schema_bindings
        if uses_decimal_text:
            identity['decimal_comparison'] = 'DG_DECIMAL/1'
        if precision_time_filter and self.backend.driver.name == 'sqlite':
            identity['temporal_comparison'] = 'DG_TIME/1'
        ref = hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode()).hexdigest()
        warnings = ['Output limit does not bound scanned rows; driver timeout remains active',
                    'No unit conversion or business aggregation validity is inferred',
                    'Ordering is not a unique identity; no stable pagination promise']
        if schema_bindings:
            warnings.append('Query reference checks column definitions and primary keys. It does not pin data or view contents.')
        if baseline:
            warnings.append('Grouped base key counts may scan the entire filtered table. Any null component makes a key incomplete.')
        if paired:
            warnings.append('One statement scans base and joined rows separately. Only base filters apply to base counts. Review omitted predicates and scan cost before execution.')
        if joins: warnings.append('Joins may multiply rows; validate key cardinality before aggregation')
        if uses_decimal_text:
            warnings.append('SQLite compares text-backed decimals numerically. Use decimal strings for exact bounds. '
                            'Equivalent spellings can share one group.')
        if numeric: warnings.append('Engine arithmetic may round decimals; retain original source values for exact calculations')
        plan={'query_ref':ref, 'request_sha256':_fingerprint(request), 'tables':tables, 'outputs':names, 'limit':limit,
            'warnings':warnings, 'cost_estimate_kind':'catalog_counts_only', 'filtered_rows_estimate':None,
            'business_semantics_verified':False, 'query_executed':False}
        if request.get('expected_field_context_sha256') is not None:
            plan['field_context_sha256'] = request['expected_field_context_sha256']
        if joins:
            plan['join_review'] = join_review(request, tables, types, _fingerprint)
        if not plan.get('join_review', {}).get('is_key_check'):
            if review := aggregate_review(aggregates, groups, windows):
                plan['aggregate_review'] = review
        if self.backend.driver.name == 'sqlite':
            # Request-independent comparison only. A connection identity on
            # other drivers cannot establish a revision of their data.
            plan['source_revision'] = self.backend.driver.source_revision(self.backend.source_id, revision)
            warnings.append('Compare source_revision across SQLite queries; restart the evidence set on change. File identity is not a transaction snapshot.')
        explain=getattr(self.backend.driver,'query_plan',None)
        if explain:
            bounded,bound=self.backend.driver.page(sql,parameters,limit+1,0)
            execution_plan=explain(bounded,bound)
            plan['execution_plan']=execution_plan
            large={t['alias'] for t in tables if t['estimated_rows'] is not None and t['estimated_rows']>=100000}
            risky_scan=bool(large & set(execution_plan['scan_aliases']))
            plan['execution_allowed']=True
            plan['scan_risk']='high' if risky_scan else 'unknown' if any(t['estimated_rows'] is None for t in tables) else 'bounded_or_indexed'
            plan['cost_estimate_kind']='sqlite_query_plan_and_catalog_counts'
        else:
            plan['execution_plan']={'kind':'not_available','data_query_executed':False}
            plan['execution_allowed']=True
            plan['scan_risk']='unknown'
        plan['execution_policy']='Caller chooses the extraction strategy; plans are informational, existing request/resource limits apply'
        plan['next_actions']=[] if plan.get('scan_risk')!='high' else [
            {'tool':'describe_data_table','arguments':{'table':tables[0]['table_ref']},
             'purpose':'Inspect fields/indexes and choose a bounded/programmatic extraction strategy; the caller decides whether to execute'},
            {'tool':'profile_data_table','arguments':{'table':tables[0]['table_ref'],
             'columns':[r.split('.')[1] for r in columns if r.startswith('t.')][:3] or list(types['t'])[:3],'sample_rows':3},
             'purpose':'A physical-prefix sample is available without sorting the whole table'}]
        plan['next_actions'] = [a for a in plan['next_actions'] if a['tool'] != 'profile_data_table']
        self._check_revision(revision, executed=False)
        return sql,parameters,plan,revision

    def _equalities(self, request):
        found = {}
        for item in request.get('filters') or []:
            if not isinstance(item, dict) or item.get('op') != 'eq':
                continue
            field = item.get('field')
            if isinstance(field, str) and field.count('.') == 1 and field.startswith('t.'):
                found[field.split('.', 1)[1]] = item.get('value')
        return found

    def _seek_prefix(self, described):
        """Leading index columns a generated predicate can actually seek."""
        from .drivers import _temporal
        types = {column['name']: str(column.get('data_type') or '') for column in described.get('columns') or []}
        wraps_time = self.backend.driver.name == 'sqlite'
        best_prefix, best_columns = [], []
        for index in described.get('connected_indexes') or []:
            columns = [name for name in index.get('columns') or [] if isinstance(name, str) and name]
            prefix = []
            for name in columns:
                if wraps_time and _temporal(types.get(name, '')):
                    break
                prefix.append(name)
            if len(prefix) > len(best_prefix):
                best_prefix, best_columns = prefix, columns
        temporal = [name for name, kind in types.items() if _temporal(kind)]
        time_column = next((name for name in best_columns if name in temporal), None)
        if time_column is None and temporal:
            time_column = temporal[0]
        seeks = bool(time_column) and time_column in best_prefix and not (wraps_time and _temporal(types.get(time_column, '')))
        return best_prefix, best_columns, time_column, seeks

    def _sample_row(self, table, columns):
        # A timeout must not trigger another source query or invent an example.
        return None

    def _timeout(self, request, plan, statement):
        """The data statement was submitted and then cancelled. Name the usable keys."""
        table = self.backend._table(plan['tables'][0]['table_ref'])
        described = self.backend.describe_table(table.key)
        prefix, columns, time_column, time_seeks = self._seek_prefix(described)
        equalities = self._equalities(request)
        missing = [name for name in prefix if name not in equalities]
        sample_columns = list(dict.fromkeys([*prefix, *([time_column] if time_column and time_column not in prefix else [])]))
        sample = self._sample_row(table, sample_columns)
        filters = []
        if sample:
            for name in prefix:
                if sample.get(name) is not None:
                    filters.append({'field': 't.' + name, 'op': 'eq', 'value': sample[name]})
            if time_column and sample.get(time_column) is not None:
                start = str(sample[time_column])
                end = _next_day_bound(start)
                if end:
                    filters.append({'field': 't.' + time_column, 'op': 'range', 'value': [start, end]})
        fields = [*prefix, *([time_column] if time_column and time_column not in prefix else [])]
        seconds = self.backend.driver.timeout
        parts = [f'查询已提交，扫描超过 {seconds:g} 秒后被取消。executed 为 true。']
        if prefix:
            parts.append('可用索引列顺序是 ' + '、'.join(prefix) + '。')
            if missing:
                parts.append('必须先等值约束 ' + '、'.join(missing[:1]) + '。')
                if missing[1:]:
                    parts.append('还可以继续等值约束 ' + '、'.join(missing[1:]) + '。')
            else:
                parts.append('等值列已经带上，扫描仍然超过预算。')
        else:
            parts.append('没有可以从第一列等值定位的索引。')
        if time_column:
            parts.append(time_column + ' 按一天或一条序列做左闭右开 range。')
            if not time_seeks:
                parts.append('只写 ' + time_column + ' 范围不能走索引。')
        parts.append('不要原样重试，也不要只提高时间预算。')
        if filters:
            shown = '，'.join(item['field'] + (' range ' + ' ~ '.join(str(v) for v in item['value']) if item['op'] == 'range' else ' = ' + str(item['value'])) for item in filters)
            parts.append('一条能在预算内完成的例子是 ' + shown + '。')
        execution = plan.get('execution_plan') or {}
        scope = {
            'executed': True, 'retry_same_request': False, 'query_timeout_seconds': seconds,
            'table': table.key, 'fields': fields, 'index_columns': columns,
            'usable_leading_prefixes': [prefix[:count] for count in range(1, len(prefix) + 1)],
            'required_equality': missing[:1], 'time_predicate_seeks': time_seeks,
            'time_slice': '一天或一条序列，左闭右开',
            'statement': statement,
            'execution_plan': {key: execution[key] for key in ('kind', 'full_scan', 'uses_index', 'details') if key in execution},
        }
        if time_column:
            scope['time_column'] = time_column
        if filters:
            aggregates = request.get('aggregates') if isinstance(request.get('aggregates'), list) and request.get('aggregates') else [
                {'op': 'count', 'field': 't.' + (prefix[0] if prefix else fields[0]), 'as': 'n'}]
            limit = request.get('limit') if isinstance(request.get('limit'), int) else 5
            columns = request.get('group_by') if isinstance(request.get('group_by'), list) and request.get('group_by') else []
            scope['suggested_filters'] = filters
            scope['suggested_request'] = {'table': request.get('table'), 'columns': columns, 'filters': filters,
                                          'aggregates': aggregates, 'limit': limit}
            if columns:
                scope['suggested_request']['group_by'] = columns
        if execution.get('details'):
            scope['execution_plan']['details'] = list(execution['details'])[:8]
        raise SourceError('query_timeout', ''.join(parts), **scope)

    def _cached_aggregate(self, request, plan):
        return None

    def prepare(self, request, expected_revision=None):
        plan = self._compile(request, expected_revision)[2]
        cached = self._cached_aggregate(request, plan)
        if cached is not None:
            info = cached['aggregate_cache']
            plan['aggregate_cache'] = {'available': True, 'data_scan': False, 'basis': info['basis'], 'row_count': info['row_count']}
            plan['query_executed'] = False
        return plan

    def _verify_executed_plan(self, request, plan, revision):
        if self.backend.driver.name != 'dameng':
            self._check_revision(revision, executed=True)
            return
        # Compile metadata only. Do not pass verification failures to _timeout:
        # the statement already ran, and no recovery read should be issued.
        try:
            current = self._compile(request)[2]
        except Exception as exc:
            raise SourceError('schema_recheck_failed',
                              'Query ran but its source schema could not be rechecked. Rows discarded.',
                              executed=True, rows_discarded=True) from exc
        if current['query_ref'] != plan['query_ref']:
            raise SourceError('source_changed', 'Source or schema changed during the query. Rows discarded.',
                              executed=True, rows_discarded=True)
        plan['schema_rechecked'] = True

    def query(self, request, expected_query_ref=None, expected_revision=None):
        sql, parameters, plan, revision = self._compile(request, expected_revision)
        if expected_query_ref is not None and expected_query_ref != plan['query_ref']:
            raise ArgumentRejection('Query or source changed; prepare again',
                                    path='/expected_query_ref', next_action='prepare_again')
        cached = self._cached_aggregate(request, plan)
        if cached is not None:
            return cached
        sql, bound = self.backend.driver.page(sql, parameters, plan['limit']+1, 0)
        try:
            with self.backend.driver.session() as session:
                rows = session.read(sql, bound, plan['limit']+1)
        except SourceError as exc:
            if exc.reason != 'query_timeout':
                raise
            self._timeout(request, plan, sql)
        self._verify_executed_plan(request, plan, revision)
        truncated = len(rows)>plan['limit']
        rows = rows[:plan['limit']]
        if len(json.dumps(rows, ensure_ascii=False, default=str).encode()) > 2_000_000:
            raise SourceError('source_response_limit', 'Result exceeds 2 MB; select fewer fields or rows')
        if 'aggregate_review' in plan:
            observe_aggregates(plan['aggregate_review'], rows, truncated)
        if 'join_review' in plan:
            observe_keys(plan['join_review'], rows, truncated)
        return {**plan, 'query_executed':True, 'rows':rows, 'truncated':truncated,
                'returned_rows':len(rows), 'whole_result_returned':not truncated}
