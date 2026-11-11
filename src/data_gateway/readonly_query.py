"""Native SQLite SELECT/WITH execution over request-local logical table bindings."""
from contextlib import contextmanager
import hashlib
import json
import math
import re
import sqlite3
import time

from data_gateway.query_values import quote,scalar
from data_gateway.source_errors import SourceError


class ReadonlySQL:
    VERSION='native-readonly-sql-v1'
    MAX_BYTES=2_000_000

    def __init__(self, backend):
        self.backend=backend

    def _request(self, sql, tables, parameters, max_rows):
        if self.backend.driver.name!='sqlite':
            raise SourceError('sql_backend_not_supported','Native SQL adapter is currently available for SQLite only')
        if not isinstance(sql,str) or not sql.strip() or len(sql.encode())>65536:
            raise ValueError('SQL must contain one nonempty statement of at most 65536 bytes')
        first=re.sub(r'\A(?:\s+|--[^\n]*(?:\n|$)|/\*.*?\*/)*','',sql,flags=re.S)
        if not re.match(r'(?:SELECT|WITH)\b',first,re.I):
            raise ValueError('Only a single native SELECT or WITH query is accepted')
        if not isinstance(tables,dict) or len(tables)>1000:
            raise ValueError('tables must map SQL-local names to discovered table_ref values')
        resolved=[];names=set()
        for alias,reference in tables.items():
            if not isinstance(alias,str) or not re.fullmatch('[A-Za-z_][A-Za-z0-9_]{0,127}',alias) or alias.lower().startswith('sqlite_'):
                raise ValueError('SQL-local table names must be simple identifiers, excluding sqlite_ names')
            if alias.casefold() in names:raise ValueError('SQL-local table names must be distinct ignoring case')
            names.add(alias.casefold())
            table=self.backend._table(reference)
            if not table.available:raise SourceError('source_not_connected','A bound source table is not connected')
            resolved.append((alias,table))
        parameters={} if parameters is None else parameters
        if not isinstance(parameters,(dict,list)) or len(parameters)>10000:
            raise ValueError('Use a named-parameter object or positional list with at most 10000 values')
        if isinstance(parameters,dict):
            if any(not isinstance(k,str) or not re.fullmatch('[A-Za-z_][A-Za-z0-9_]*',k) for k in parameters):
                raise ValueError('Named parameter keys must be simple names without the colon prefix')
            bound={k:self.backend._value(v) for k,v in parameters.items()}
        else:bound=[self.backend._value(v) for v in parameters]
        if len(json.dumps(bound,ensure_ascii=False).encode())>self.MAX_BYTES:
            raise ValueError('Bound parameters exceed 2 MB')
        self.backend._page_limits(max_rows,0)
        identity=self.backend.driver.cache_identity()
        fingerprint={'version':self.VERSION,'sql':sql,'tables':{a:t.key for a,t in resolved},'parameters':bound,
                     'max_rows':max_rows,'source':self.backend.source_id,'identity':identity}
        ref=hashlib.sha256(json.dumps(fingerprint,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        return resolved,bound,identity,ref

    @contextmanager
    def _connection(self, resolved):
        with self.backend.driver.session() as session:
            connection=session.connection
            # Source files stay mode=ro. Only ephemeral views are constructed by trusted code.
            connection.execute('PRAGMA query_only=OFF')
            for alias,table in resolved:
                connection.execute('CREATE TEMP VIEW '+quote(alias)+' AS SELECT * FROM '+table.physical)
            connection.execute('PRAGMA query_only=ON')
            connection.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH,65536+32)
            connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,self.MAX_BYTES)
            physical={}
            for _,table in resolved:
                database,name=table.physical.split('.',1)
                physical[(database.strip('"').replace('""','"').casefold(),name.strip('"').replace('""','"').casefold())]=table.key
            views={alias.casefold() for alias,_ in resolved}
            reads={};denied=[]
            allowed={sqlite3.SQLITE_SELECT,sqlite3.SQLITE_FUNCTION,getattr(sqlite3,'SQLITE_RECURSIVE',33)}
            def authorize(action,a,b,database,context):
                if action==sqlite3.SQLITE_READ:
                    key=((database or '').casefold(),(a or '').casefold())
                    if key in physical:
                        reads.setdefault(physical[key],set()).add(b or '*')
                        return sqlite3.SQLITE_OK
                    if key[0]=='temp' and key[1] in views:return sqlite3.SQLITE_OK
                elif action==sqlite3.SQLITE_FUNCTION:
                    if (b or a or '').casefold() not in {'load_extension','readfile','writefile','eval','shell'}:
                        return sqlite3.SQLITE_OK
                elif action in allowed:return sqlite3.SQLITE_OK
                denied.append(action)
                return sqlite3.SQLITE_DENY
            connection.set_authorizer(authorize)
            try:yield connection,reads,denied
            except sqlite3.Error as exc:
                self._translate_sql_error(exc, denied)
            finally:connection.set_authorizer(None)

    def _translate_sql_error(self, exc, denied):
        if getattr(exc,'sqlite_errorcode',None)==sqlite3.SQLITE_INTERRUPT:
            raise SourceError('query_timeout','Native SQL exceeded the configured query time budget; extraction strategy is chosen by the caller') from exc
        if denied:
            raise SourceError('sql_readonly_violation','Only SELECT/WITH reads of the explicitly bound source tables are permitted') from exc
        if getattr(exc,'sqlite_errorcode',None)==sqlite3.SQLITE_TOOBIG:
            raise SourceError('source_response_limit','A native SQL value exceeds the 2 MB value limit') from exc
        raise SourceError('sql_invalid_query',str(exc)[:500]) from exc

    def _sql_call(self, denied, function):
        try:
            return function()
        except sqlite3.Error as exc:
            self._translate_sql_error(exc, denied)

    @staticmethod
    def _note_statement(observation, sql, resolved, plan=None):
        """Keep the executed statement and plan in the local diagnostic file."""
        observation['sql'] = sql
        observation['tables'] = [table.key for _, table in resolved]
        if plan is not None:
            observation['full_scan'] = plan['full_scan']
            observation['temporary_sort'] = plan['temporary_sort']
            observation['plan'] = plan['details'][:32]

    def _run(self, sql, tables, parameters, max_rows, execute, expected_query_ref=None):
        resolved,bound,identity,ref=self._request(sql,tables,parameters,max_rows)
        if expected_query_ref is not None and expected_query_ref!=ref:
            raise ValueError('SQL, bindings, limits or source changed; prepare again')
        from data_gateway.diagnostics import span
        start=time.monotonic()
        with self._connection(resolved) as (connection,reads,denied):
            with span('sql.plan') as planned:
                self._note_statement(planned, sql, resolved)
                explained=self._sql_call(denied, lambda: connection.execute('EXPLAIN QUERY PLAN '+sql,bound).fetchall())
                details=[r[3] for r in explained]
                plan={'kind':'sqlite_explain_query_plan','details':details,
                    'full_scan':any(re.match(r'SCAN\b',d) for d in details),
                    'uses_index':any('USING' in d and 'INDEX' in d for d in details),
                    'index_rule':'full_scan 只表示计划行以 SCAN 开头；USING INDEX 时仍然用了索引。定位须匹配 describe_data_table.index_use 的前缀，不能对索引列套函数。',
                    'temporary_sort':any('TEMP B-TREE' in d for d in details),
                    'data_query_executed':False,'estimated_runtime_seconds':None}
                self._note_statement(planned, sql, resolved, plan)
            result={'query_ref':ref,'query_executed':execute,'dialect':'sqlite','llm_required':False,
                'table_bindings':[{'sql_name':a,'table_ref':t.key,'estimated_rows':t.row_count,
                    'row_count_is_exact':False} for a,t in resolved],
                'execution_plan':plan,'execution_allowed':True,'max_rows':max_rows,
                'max_result_bytes':self.MAX_BYTES,'query_timeout_seconds':self.backend.driver.timeout,'row_format':'array',
                'warnings':['Native SQL uses actual storage types; source DECIMAL/NUMERIC may be losslessly stored as TEXT. Inspect storage_data_type before comparison/aggregation',
                    'Native SQL arithmetic/type coercion follows SQLite; no business meaning or unit conversion is inferred',
                    'Scan plans are informational; batching, pagination and extraction strategy belong to the agent',
                    'Result ordering is determined by the supplied SQL; no implicit paging cursor or total count'],
                'business_semantics_verified':False,'result_scope':'Submitted SQL result only; an explicit SQL LIMIT or filter does not imply whole-table coverage'}
            if plan['full_scan'] or plan['temporary_sort']:
                result['warnings'].append('This plan scanned or built a temporary tree. Read execution_plan.details and describe_data_table.index_use before rewriting. Match a leading index prefix with bound parameters, and do not wrap indexed columns in CAST, SUBSTR, DATE or other functions. Do not repeat this unchanged statement.')
            if execute:
                with span('sql.execute') as executing:
                    self._note_statement(executing, sql, resolved, plan)
                    cursor=self._sql_call(denied, lambda: connection.execute(sql,bound))
                try:
                    columns=[str(c[0]) for c in cursor.description]
                    rows=[];size=len(json.dumps(columns,ensure_ascii=False).encode());reasons=[]
                    with span('sql.fetch') as fetched:
                        try:
                            while True:
                                row=self._sql_call(denied, cursor.fetchone)
                                if row is None:break
                                if len(rows)>=max_rows:
                                    reasons.append('max_rows');break
                                values=[scalar(v) for v in row]
                                if any(isinstance(v,float) and not math.isfinite(v) for v in values):
                                    raise SourceError('sql_non_finite_result','SQL produced a non-finite value; handle or cast it explicitly')
                                length=len(json.dumps(values,ensure_ascii=False,allow_nan=False).encode())+2
                                if size+length>self.MAX_BYTES:
                                    if not rows:raise SourceError('source_response_limit','One result row exceeds 2 MB')
                                    reasons.append('max_result_bytes');break
                                rows.append(values);size+=length
                        finally:
                            fetched['row_count']=len(rows)
                    result.update(columns=columns,rows=rows,returned_rows=len(rows),truncated=bool(reasons),
                        whole_result_returned=not reasons,truncation_reasons=reasons,result_data_bytes=size)
                finally:cursor.close()
            result['accessed_tables']=sorted(reads)
            result['source_columns_read']={table:sorted(fields) for table,fields in reads.items()}
        if identity!=self.backend.driver.cache_identity():raise SourceError('source_changed','Source changed during SQL execution; retry')
        result['elapsed_seconds']=round(time.monotonic()-start,6)
        return result

    def prepare(self, sql, tables, parameters=None, max_rows=200):
        return self._run(sql,tables,parameters,max_rows,False)

    def query(self, sql, tables, parameters=None, max_rows=200, expected_query_ref=None):
        return self._run(sql,tables,parameters,max_rows,True,expected_query_ref)
