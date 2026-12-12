"""Bounded relational exploration compiled from discovered identifiers and bound values."""
import hashlib
import json
import re
import time
from .declared_types import numeric_type, temporal_kind, valid_temporal_bound
from .join_review import composite_counts, composite_keys, join_review, observe_keys
from grid_database.database.drivers import quote
from data_gateway.source_errors import SourceError
from data_gateway.contracts import ArgumentRejection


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
    def __init__(self, backend, aggregate_cache_path=None):
        self.backend = backend
        self.aggregate_cache_path = aggregate_cache_path

    def _compile(self, request):
        allowed = {'table', 'join_key_check', 'columns', 'filters', 'joins', 'group_by', 'aggregates', 'limit', 'cache_policy', 'purpose'}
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
        if request.get('cache_policy', 'use') not in {'use', 'bypass'}:
            raise ValueError('cache_policy must be use or bypass')
        if request.get('purpose') not in {None, 'exact_reconciliation'}:
            raise ValueError('Unsupported query purpose')
        limit = request.get('limit', 100)
        self.backend._page_limits(limit, 0)
        aliases, types, tables = {}, {}, []
        # Dameng cache_identity identifies the connection, not the current schema.
        # Recheck each authorized table once per compilation, including join targets.
        schema_bindings = {}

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
            aliases[alias] = table
            types[alias] = {c['name']: c['data_type'] for c in desc['columns']}
            tables.append({'alias': alias, 'table_ref': table.key, 'estimated_rows': table.row_count,
                           'row_count_is_exact': False, 'primary_key': desc['primary_key']})
            return table.physical + ' ' + quote(alias)

        def field(ref, path):
            alias, sep, name = ref.partition('.') if isinstance(ref, str) else ('', '', '')
            if not sep or alias not in aliases:
                raise ArgumentRejection('Use a declared alias and field name. The base alias is t.',
                    path=path, correctable=False, legal_value_source='request.table and preceding request.joins[].alias',
                    next_action='review_aliases')
            if name not in types[alias]:
                raise ArgumentRejection('Field absent from the current table definition. Verify its meaning before preparing again.',
                    path=path, correctable=False, legal_value_source='describe_data_table columns[].name',
                    next_action={'tool':'describe_data_table', 'arguments':{'table':aliases[alias].key}})
            return quote(alias) + '.' + quote(name), types[alias][name]

        source = add(request.get('table'), 't', '/request/table')
        joins = request.get('joins', [])
        if not isinstance(joins, list) or len(joins) > 2:
            raise ValueError('At most two explicit equality joins')
        for join_index, join in enumerate(joins):
            if set(join) != {'table', 'alias', 'left', 'right', 'kind'} or join['kind'] not in {'inner', 'left'}:
                raise ValueError('Join requires table, alias, left, right, kind=inner|left')
            left, left_type = field(join['left'], f'/request/joins/{join_index}/left')
            left = self.backend.driver.ordering(left, left_type)
            target = add(join['table'], join['alias'], f'/request/joins/{join_index}/table')
            right, _ = field(join['right'], f'/request/joins/{join_index}/right')
            if join['right'].split('.')[0] != join['alias']:
                raise ArgumentRejection('Right key must belong to the new join table',
                    path=f'/request/joins/{join_index}/right', correctable=False,
                    legal_value_source=f'/request/joins/{join_index}/alias', next_action='review_aliases')
            source += ' ' + join['kind'].upper() + ' JOIN ' + target + ' ON ' + left + '=' + right
        parameters, conditions = [], []
        precision_time_filter = False
        filters = request.get('filters', [])
        if not isinstance(filters, list) or len(filters) > 30:
            raise ValueError('At most 30 filters')
        for filter_index, f in enumerate(filters):
            if set(f) != {'field', 'op', 'value'}:
                raise ValueError('Filter requires field, op, value')
            col, dtype = field(f['field'], f'/request/filters/{filter_index}/field')
            op, value = f['op'], f['value']
            temporal = temporal_kind(dtype)
            if temporal and dtype.upper() not in {'DATE', 'TIMESTAMP', 'DATETIME', 'TIME'}:
                precision_time_filter = True
            if op == 'range':
                if not isinstance(value, list) or len(value) != 2 or None in value:
                    raise ValueError('range requires inclusive start and exclusive end')
                if temporal:
                    for bound, v in enumerate(value):
                        if not valid_temporal_bound(temporal, v):
                            raise ArgumentRejection(
                                'TIME requires clock bounds. DATE, DATETIME and TIMESTAMP require calendar bounds.',
                                path=f'/request/filters/{filter_index}/value/{bound}', correctable=False)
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
        groups = request.get('group_by', [])
        aggregates = request.get('aggregates', [])
        check = request.get('join_key_check')
        if check is not None:
            alias = next((alias for alias, key in composite_keys(tables, types).items() if key == check), None)
            if (not joins or alias is None or request.get('columns', []) != []
                    or groups != [] or aggregates != []):
                raise ArgumentRejection('Use one complete ordered composite primary key with joins and no other projection.',
                    path='/request/join_key_check', correctable=False,
                    legal_value_source='join_review.composite_key_projections', next_action='prepare_again')
        columns = request.get('columns', groups if aggregates or check is not None else ['t.' + x for x in types['t']][:20])
        if not all(isinstance(x, list) for x in [groups, aggregates, columns]) or len(columns)+len(aggregates)>40:
            raise ValueError('Select at most 40 outputs')
        if groups and not aggregates or aggregates and columns != groups:
            raise ArgumentRejection('Aggregate projections must exactly equal group_by; group_by requires aggregates. 本调用未执行。', path='/request/columns' if aggregates else '/request/group_by', value=columns if aggregates else groups, example=groups if aggregates else None, legal_value_source='describe_gateway_contract: execute_data_query request columns/group_by/aggregates', correctable=False)
        projections, names, numeric = [], [], False
        projection_key = 'columns' if 'columns' in request else 'group_by' if aggregates else 'table'
        for index, ref in enumerate(columns):
            path = '/request/table' if projection_key == 'table' else f'/request/{projection_key}/{index}'
            expression, _ = field(ref, path)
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
            groups = check
            fields = [field(ref, f'/request/join_key_check/{i}')[0] for i, ref in enumerate(check)]
            names, inner, outer = composite_counts(fields, alias, quote)
            projections = [inner]
        if not names or len(names) != len(set(names)):
            raise ValueError('Select nonempty unique output names')
        sql = 'SELECT '+','.join(projections)+' FROM '+source
        if conditions: sql += ' WHERE '+' AND '.join(conditions)
        if groups: sql += ' GROUP BY '+','.join(field(x, f'/request/group_by/{i}')[0] for i, x in enumerate(groups))
        if check is not None:
            sql = 'SELECT ' + outer + ' FROM (' + sql + ') "dg_key_groups"'
        # Ordering by all selected values is deterministic for distinct values, not a unique row identity.
        sql += ' ORDER BY '+','.join(str(i+1) for i in range(len(names)))
        identity = {'request':request, 'source':self.backend.source_id, 'revision':self.backend.driver.cache_identity()}
        if schema_bindings:
            identity['schema_bindings'] = schema_bindings
        if precision_time_filter and self.backend.driver.name == 'sqlite':
            identity['temporal_comparison'] = 'DG_TIME/1'
        ref = hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode()).hexdigest()
        warnings = ['Output limit does not bound scanned rows; driver timeout remains active',
                    'No unit conversion or business aggregation validity is inferred',
                    'Ordering is not a unique identity; no stable pagination promise']
        if schema_bindings:
            warnings.append('Query reference checks column definitions and primary keys. It does not pin data or view contents.')
        if joins: warnings.append('Joins may multiply rows; validate key cardinality before aggregation')
        if numeric: warnings.append('Engine arithmetic may round decimals; retain original source values for exact calculations')
        if request.get('purpose') == 'exact_reconciliation':
            warnings.append('Direct source read does not prove cross-request snapshot consistency or business semantics')
        plan={'query_ref':ref, 'tables':tables, 'outputs':names, 'limit':limit,
            'warnings':warnings, 'cost_estimate_kind':'catalog_counts_only', 'filtered_rows_estimate':None,
            'business_semantics_verified':False, 'query_executed':False}
        if joins:
            plan['join_review'] = join_review(request, tables, types)
        if request.get('purpose') == 'exact_reconciliation':
            from data_gateway.evidence_scope import reconciliation_scope
            plan.update(query_purpose='exact_reconciliation', aggregate_cache_bypassed=True,
                        exact_reconciliation=reconciliation_scope(),
                        transaction_snapshot_verified=False)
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
        return sql,parameters,plan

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
        from grid_database.database.drivers import _temporal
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
        if not columns:
            return None
        statement = 'SELECT ' + ','.join(quote(column) for column in columns) + ' FROM ' + table.physical + ' LIMIT 1'
        try:
            with self.backend.driver.session(timeout=2) as session:
                rows = session.read(statement, (), 1)
        except Exception:
            return None
        return rows[0] if rows else None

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
        if request.get('cache_policy') == 'bypass' or request.get('purpose') == 'exact_reconciliation':
            return None
        from grid_database.database.aggregate_cache import cached_aggregate
        found = cached_aggregate(self, request, plan)
        if found is None:
            return None
        row, info = found
        warning = info.pop('warning')
        return {**plan, 'query_executed': True, 'rows': [row], 'truncated': False, 'returned_rows': 1,
                'whole_result_returned': True, 'aggregate_cache': info,
                'warnings': [*plan['warnings'], warning]}

    def prepare(self, request):
        plan = self._compile(request)[2]
        cached = self._cached_aggregate(request, plan)
        if cached is not None:
            info = cached['aggregate_cache']
            plan['aggregate_cache'] = {'available': True, 'data_scan': False, 'basis': info['basis'], 'row_count': info['row_count']}
            plan['query_executed'] = False
        return plan

    def query(self, request, expected_query_ref=None):
        sql, parameters, plan = self._compile(request)
        if expected_query_ref is not None and expected_query_ref != plan['query_ref']:
            raise ValueError('Query or source changed; prepare again')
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
        truncated = len(rows)>plan['limit']
        rows = rows[:plan['limit']]
        if len(json.dumps(rows, ensure_ascii=False, default=str).encode()) > 2_000_000:
            raise SourceError('source_response_limit', 'Result exceeds 2 MB; select fewer fields or rows')
        if 'join_review' in plan:
            observe_keys(plan['join_review'], rows, truncated)
        return {**plan, 'query_executed':True, 'rows':rows, 'truncated':truncated,
                'returned_rows':len(rows), 'whole_result_returned':not truncated}

    def profile(self, table, columns, filters=None, sample_rows=100):
        if not isinstance(columns,list) or not 1<=len(columns)<=20 or not 1<=sample_rows<=500:
            raise ValueError('Select 1..20 fields and 1..500 sample rows')
        page = self.backend.query_records(table, columns=columns, filters=filters, limit=sample_rows, _unordered=True)
        summaries=[]
        for name in page['columns']:
            values=[r[name] for r in page['rows']]
            unique=list(dict.fromkeys(v for v in values if v is not None))
            summaries.append({'field':name, 'null_count':sum(v is None for v in values),
                'distinct_nonnull_values_in_sample':len(unique), 'examples':unique[:5]})
        return {'table_ref':self.backend._table(table).key, 'sample_rows':len(page['rows']),
                'sample_truncated':page['next_offset'] is not None, 'columns':summaries,
                'whole_table_verified':False, 'sampling':'physical prefix without global sorting; not stable, random or representative'}

    def check_relation(self, left_table, left_field, right_table, right_field, sample_rows=50):
        if type(sample_rows) is not int or not 1<=sample_rows<=100:
            raise ValueError('Relation check allows 1..100 sampled rows')
        self.backend.query_records(right_table, columns=[right_field], limit=1, _unordered=True)
        page=self.backend.query_records(left_table, columns=[left_field], limit=sample_rows, _unordered=True)
        left_field=page['columns'][0]
        keys=list(dict.fromkeys(r[left_field] for r in page['rows'] if r[left_field] is not None))
        counts={'unmatched_keys':0,'single_match_keys':0,'multiple_match_keys':0}
        deadline = time.monotonic() + 30
        for key in keys:
            if time.monotonic() > deadline:
                raise SourceError('query_timeout', 'Relation sample budget exceeded; reduce sample_rows')
            rows=self.backend.query_records(right_table,columns=[right_field],filters={right_field:key},limit=2,_unordered=True)['rows']
            counts[['unmatched_keys','single_match_keys','multiple_match_keys'][min(len(rows),2)]]+=1
        return {**counts, 'sample_rows':len(page['rows']), 'distinct_nonnull_keys':len(keys),
                'null_key_rows':sum(r[left_field] is None for r in page['rows']),
                'sample_truncated':page['next_offset'] is not None, 'whole_table_verified':False,
                'business_relation_verified':False, 'limitations':['Checks equality on a physical prefix, not referential integrity of the full tables']}
