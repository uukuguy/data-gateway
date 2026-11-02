"""Bounded relational exploration compiled from discovered identifiers and bound values."""
import hashlib
import json
import re
import time
from .drivers import quote
from ..measurement import SourceError
from ..contracts import ArgumentRejection


class Exploration:
    def __init__(self, backend):
        self.backend = backend

    def _compile(self, request):
        allowed = {'table', 'columns', 'filters', 'joins', 'group_by', 'aggregates', 'limit'}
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
            desc = self.backend.describe_table(table.key)
            aliases[alias] = table
            types[alias] = {c['name']: c['data_type'] for c in desc['columns']}
            tables.append({'alias': alias, 'table_ref': table.key, 'estimated_rows': table.row_count,
                           'row_count_is_exact': False, 'primary_key': desc['primary_key']})
            return table.physical + ' ' + quote(alias)

        def field(ref):
            if not isinstance(ref, str) or ref.count('.') != 1:
                raise ValueError('Fields must use alias.field, base alias is t')
            alias, name = ref.split('.')
            if alias not in types or name not in types[alias]:
                raise ValueError('Unknown discovered field')
            return quote(alias) + '.' + quote(name), types[alias][name]

        source = add(request.get('table'), 't', '/request/table')
        joins = request.get('joins', [])
        if not isinstance(joins, list) or len(joins) > 2:
            raise ValueError('At most two explicit equality joins')
        for join_index, join in enumerate(joins):
            if set(join) != {'table', 'alias', 'left', 'right', 'kind'} or join['kind'] not in {'inner', 'left'}:
                raise ValueError('Join requires table, alias, left, right, kind=inner|left')
            left, left_type = field(join['left'])
            left = self.backend.driver.ordering(left, left_type)
            target = add(join['table'], join['alias'], f'/request/joins/{join_index}/table')
            right, _ = field(join['right'])
            if join['right'].split('.')[0] != join['alias']:
                raise ValueError('Right key must belong to the new join table')
            source += ' ' + join['kind'].upper() + ' JOIN ' + target + ' ON ' + left + '=' + right
        parameters, conditions = [], []
        filters = request.get('filters', [])
        if not isinstance(filters, list) or len(filters) > 30:
            raise ValueError('At most 30 filters')
        for f in filters:
            if set(f) != {'field', 'op', 'value'}:
                raise ValueError('Filter requires field, op, value')
            col, dtype = field(f['field'])
            op, value = f['op'], f['value']
            if op == 'range':
                if not isinstance(value, list) or len(value) != 2 or None in value:
                    raise ValueError('range requires inclusive start and exclusive end')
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
        columns = request.get('columns', groups if aggregates else ['t.' + x for x in types['t']][:20])
        if not all(isinstance(x, list) for x in [groups, aggregates, columns]) or len(columns)+len(aggregates)>40:
            raise ValueError('Select at most 40 outputs')
        if groups and not aggregates or aggregates and columns != groups:
            raise ArgumentRejection('Aggregate projections must exactly equal group_by; group_by requires aggregates. 本调用未执行。', path='/request/columns' if aggregates else '/request/group_by', value=columns if aggregates else groups, example=groups if aggregates else None, legal_value_source='describe_gateway_contract: execute_data_query request columns/group_by/aggregates', correctable=False)
        projections, names, numeric = [], [], False
        for ref in columns:
            expression, _ = field(ref)
            projections.append(expression + ' AS ' + quote(ref)); names.append(ref)
        for a in aggregates:
            if set(a) != {'op', 'field', 'as'} or a['op'] not in {'count', 'count_distinct', 'min', 'max', 'sum', 'avg'}:
                raise ValueError('Aggregate requires op=count|count_distinct|min|max|sum|avg, field, as')
            name = a['as']
            if not isinstance(name, str) or not re.fullmatch('[A-Za-z][A-Za-z0-9_]{0,31}', name):
                raise ValueError('Use a short aggregate alias')
            expr, dtype = ('*', '') if a['field'] == '*' and a['op'] == 'count' else field(a['field'])
            if a['op'] in {'sum', 'avg'}:
                if not any(k in dtype.upper() for k in ['INT', 'NUMBER', 'NUMERIC', 'DECIMAL', 'REAL', 'FLOAT', 'DOUBLE']):
                    raise ValueError('Numeric aggregation requires a declared numeric field; no implicit text cast')
                numeric = True
            if a['op'] in {'min', 'max', 'count_distinct'}:
                expr = self.backend.driver.ordering(expr, dtype)
            expression = 'COUNT(DISTINCT '+expr+')' if a['op']=='count_distinct' else a['op'].upper()+'('+expr+')'
            projections.append(expression+' AS '+quote(name)); names.append(name)
        if not names or len(names) != len(set(names)):
            raise ValueError('Select nonempty unique output names')
        sql = 'SELECT '+','.join(projections)+' FROM '+source
        if conditions: sql += ' WHERE '+' AND '.join(conditions)
        if groups: sql += ' GROUP BY '+','.join(field(x)[0] for x in groups)
        # Ordering by all selected values is deterministic for distinct values, not a unique row identity.
        sql += ' ORDER BY '+','.join(str(i+1) for i in range(len(names)))
        identity = {'request':request, 'source':self.backend.source_id, 'revision':self.backend.driver.cache_identity()}
        ref = hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode()).hexdigest()
        warnings = ['Output limit does not bound scanned rows; driver timeout remains active',
                    'No unit conversion or business aggregation validity is inferred',
                    'Ordering is not a unique identity; no stable pagination promise']
        if joins: warnings.append('Joins may multiply rows; validate key cardinality before aggregation')
        if numeric: warnings.append('Engine arithmetic may round decimals; retain original source values for exact calculations')
        plan={'query_ref':ref, 'tables':tables, 'outputs':names, 'limit':limit,
            'warnings':warnings, 'cost_estimate_kind':'catalog_counts_only', 'filtered_rows_estimate':None,
            'business_semantics_verified':False, 'query_executed':False}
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

    def prepare(self, request):
        return self._compile(request)[2]

    def query(self, request, expected_query_ref=None):
        sql, parameters, plan = self._compile(request)
        if expected_query_ref is not None and expected_query_ref != plan['query_ref']:
            raise ValueError('Query or source changed; prepare again')
        sql, bound = self.backend.driver.page(sql, parameters, plan['limit']+1, 0)
        with self.backend.driver.session() as session:
            rows = session.read(sql, bound, plan['limit']+1)
        truncated = len(rows)>plan['limit']
        rows = rows[:plan['limit']]
        if len(json.dumps(rows, ensure_ascii=False, default=str).encode()) > 2_000_000:
            raise SourceError('source_response_limit', 'Result exceeds 2 MB; select fewer fields or rows')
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
