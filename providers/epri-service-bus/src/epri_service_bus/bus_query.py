"""Catalog-bound read-only queries over the production service bus.

Both request styles compile to the same AST, budget checks and result artifacts.
No database connection, implicit catalog refresh, or source retry exists here.
"""
from copy import deepcopy
from datetime import datetime,timedelta
import hashlib
import json
import logging
import math
import re
import time
from zoneinfo import ZoneInfo
import sqlglot
from sqlglot import exp
from sqlglot.optimizer.qualify import qualify
from .model_sources import IDENTIFIER,SERVICE,integer
from .source_directory import SourceDirectory,DEFINITIONS
from .measurement import SourceError

FUNCTIONS={'COUNT','SUM','AVG','MIN','MAX','ABS','ROUND','CEIL','FLOOR','COALESCE','NULLIF','CAST','TRY_CAST','CASE','IF',
           'AND','OR','NOT','BETWEEN','EXISTS','ROW_NUMBER','RANK','DENSE_RANK','LAG','LEAD','FIRST_VALUE','LAST_VALUE','TIME_TO_STR','TO_CHAR','MOD','SIGN','GREATEST','LEAST','SQRT','POWER'}
NAME=re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,127}\Z')
LOG=logging.getLogger('data_gateway')
def digest(data):return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
def literal(value):
    if type(value) not in (str,int,float,bool,type(None)) or isinstance(value,float) and not math.isfinite(value):raise ValueError('Use finite scalar parameter values')
    if isinstance(value,str) and len(value)>10000:raise ValueError('Parameter string too long')
    return exp.convert(value)

class BusQuery:
    def __init__(self,models,policies,store,directory=None,source_validator=None):
        if not isinstance(policies,dict):raise ValueError('Query policies must be a configuration object')
        self.models=models;self.policies=deepcopy(policies);self.store=store;self.directory=directory or SourceDirectory(models);self.source_validator=source_validator
        for source,p in self.policies.items():
            if models._source(source)['origin']!='production':raise ValueError('Autonomous query requires an explicit production source')
            if not isinstance(p,dict) or set(p)-{'service','allowed_tables','enabled','max_rows','timeout_seconds'}:raise ValueError('Invalid bus query policy')
            if not isinstance(p.get('service'),str) or not SERVICE.fullmatch(p['service']):raise ValueError('Invalid query service')
            if type(p.get('enabled',True)) is not bool:raise ValueError('Query enabled must be boolean')
            legacy_tables=p.pop('allowed_tables',None)  # Legacy configuration is accepted but cannot restrict table access.
            if legacy_tables is not None:LOG.warning('Bus query policy for source %r declares legacy allowed_tables, which is ignored and does not restrict table access',source)
            integer(p.get('max_rows',5000),'max_rows',1,5000)
            timeout=p.get('timeout_seconds',20)
            if type(timeout) not in (int,float) or not math.isfinite(timeout) or not 0<timeout<=20:raise ValueError('Query timeout must be 0..20 seconds')

    def _schema(self,source,table):
        for name,fields,keys,label in DEFINITIONS.values():
            if name==table:return {f:'UNKNOWN' for f in fields}
        columns={};offset=0
        for _ in range(20):
            page=self.directory.search(source,'fields',table=table,limit=100,offset=offset)
            if not page['tables'][0]['complete']:raise ValueError('Source field directory is incomplete; explicitly refresh kind=fields first')
            columns.update({r['attributes']['PROPERTY_NAME_ENG']:'UNKNOWN' for r in page['objects']})
            if page['next_offset'] is None:break
            offset=page['next_offset']
        else:raise ValueError('Table schema too large for bounded query preparation')
        if not columns:raise ValueError('Table fields not present in the local source dictionary')
        return columns

    def _identity(self,source,schemas):
        return digest({'source':self.models.fingerprint(source),'policy':self.policies[source],'schemas':schemas,'adapter':'bus-query/1'})

    @staticmethod
    def _conjuncts(node):
        if isinstance(node,exp.Paren):return BusQuery._conjuncts(node.this)
        return BusQuery._conjuncts(node.left)+BusQuery._conjuncts(node.right) if isinstance(node,exp.And) else [node]

    def _scan_guard(self,tree,bindings):
        estimates=[]
        for table in tree.find_all(exp.Table):
            actual=bindings[table.name.casefold()]
            if not re.search(r'_H\d+S?_MEA_',actual):continue
            scope=table.find_ancestor(exp.Select);where=scope.args.get('where');alias=table.alias_or_name.casefold();guards={}
            for part in self._conjuncts(where.this) if where else []:
                col=part.this
                if not isinstance(col,exp.Column) or col.table.casefold()!=alias:continue
                field=col.name.upper();right=part.expression if 'expression' in part.args else None
                if isinstance(part,exp.EQ) and isinstance(right,exp.Literal):guards.setdefault(field,[]).append(right.this)
                if isinstance(part,exp.In) and not part.args.get('query') and all(isinstance(v,exp.Literal) for v in part.expressions):guards.setdefault(field,[]).extend(v.this for v in part.expressions)
                if field=='CREATE_TIME' and isinstance(right,exp.Literal):
                    if isinstance(part,exp.GTE):guards['start']=right
                    elif isinstance(part,exp.LT):guards['end']=right
            if any(not guards.get(k) for k in ['ID','MEAS_TYPE','DATASOURCE_ID','start','end']):raise ValueError('Historical measurement tables require conjunctive exact ID, MEAS_TYPE, DATASOURCE_ID and CREATE_TIME>=start AND CREATE_TIME<end in their query block')
            try:
                times=[]
                for key in ['start','end']:
                    at=datetime.fromisoformat(guards[key].this)
                    at=at.replace(tzinfo=ZoneInfo('Asia/Shanghai')) if at.tzinfo is None else at.astimezone(ZoneInfo('Asia/Shanghai'))
                    guards[key].set('this',at.strftime('%Y-%m-%d %H:%M:%S.%f') if at.microsecond else at.strftime('%Y-%m-%d %H:%M:%S'));times.append(at)
                start,end=times
            except (ValueError,TypeError) as error:raise ValueError('Use concrete ISO datetime bounds for historical measurements') from error
            if not start<end or end-start>timedelta(days=7):raise ValueError('Historical query window must be positive and at most 7 days')
            if any(len(guards[k])>50 or any(len(str(v))>256 for v in guards[k]) for k in ['ID','MEAS_TYPE','DATASOURCE_ID']):raise ValueError('Historical identity set exceeds budget')
            points=math.ceil((end-start.replace(minute=0,second=0,microsecond=0)).total_seconds()/3600)*60
            for k in ['ID','MEAS_TYPE','DATASOURCE_ID']:points*=len(set(guards[k]))
            if points>50000:raise ValueError('Historical query exceeds estimated 50000 source points')
            estimates.append(points)
        if sum(estimates)>50000:raise ValueError('Combined historical source point budget exceeded')
        return {'estimated_points':sum(estimates) if estimates else None,'source_scan_plan_available':False,'source_optimization_verified':False,'estimate_kind':'logical_scope_not_physical_rows_scanned',
                'basis':'identity/window upper bound for historical tables; model scan cost unknown','max_historical_points':50000}

    def prepare_sql(self,source,sql,tables,parameters=None,max_rows=200,*,mode='sql',execution='auto'):
        if source not in self.policies:raise ValueError('Source has no autonomous query policy')
        policy=self.policies[source]
        if not policy.get('enabled',True):raise ValueError('Autonomous query disabled for source')
        integer(max_rows,'max_rows',1,policy.get('max_rows',5000))
        if execution not in {'auto','source','gateway'}:raise ValueError('execution must be auto, source or gateway')
        if not isinstance(tables,dict):raise ValueError('Table bindings must be an object')
        has_artifacts=any(isinstance(v,list) or isinstance(v,str) and v.startswith('artifact:') for v in tables.values())
        if execution=='gateway' or execution=='auto' and has_artifacts:
            return self._prepare_gateway(source,sql,tables,parameters,max_rows,mode)
        if has_artifacts:raise ValueError('Source execution cannot read artifact bindings; select gateway execution')
        if not isinstance(sql,str) or not sql.strip() or len(sql.encode())>32768:raise ValueError('SQL must be nonempty and at most 32768 bytes')
        if not isinstance(tables,dict) or not 1<=len(tables)<=8 or any(not isinstance(k,str) or not NAME.fullmatch(k) for k in tables):raise ValueError('Bind 1..8 simple local table names')
        bindings={k.casefold():v for k,v in tables.items()}
        if len(bindings)!=len(tables) or any(not isinstance(t,str) or not IDENTIFIER.fullmatch(t) for t in bindings.values()):raise ValueError('Use valid source table identifiers')
        parameters={} if parameters is None else parameters
        if not isinstance(parameters,dict) or len(parameters)>1000 or any(not isinstance(k,str) or not NAME.fullmatch(k) for k in parameters):raise ValueError('Use named scalar parameters')
        if len(json.dumps(parameters,allow_nan=False).encode())>65536:raise ValueError('Parameter payload too large')
        try:
            statements=sqlglot.parse(sql,read='postgres')
            if len(statements)!=1 or not isinstance(statements[0],exp.Select):raise ValueError('Use one read-only SELECT')
            tree=statements[0]
            if any(isinstance(n,(exp.DML,exp.DDL,exp.Command,exp.Into,exp.Lock,exp.With,exp.Union,exp.Intersect,exp.Except)) for n in tree.walk()):raise ValueError('Only SELECT/subqueries supported; source rejects CTE/WITH, use nested SELECT instead')
            if len(list(tree.walk()))>4000:raise ValueError('SQL AST exceeds budget')
            for f in tree.find_all(exp.Func):
                function=f.name.upper() if isinstance(f,exp.Anonymous) else f.sql_name()
                if function not in FUNCTIONS:raise ValueError('Unsupported read-only function: '+function)
            source_tables=list(tree.find_all(exp.Table))
            if not source_tables or any(not isinstance(t.this,exp.Identifier) or t.db or t.catalog for t in source_tables):raise ValueError('Use explicitly bound local tables only')
            if {t.name.casefold() for t in source_tables}!=set(bindings):raise ValueError('All SQL tables must exactly match explicit bindings')
            joins=list(tree.find_all(exp.Join))
            if len(joins)>8:raise ValueError('At most 8 joins allowed')
            for join in joins:
                on=join.args.get('on')
                if join.kind.upper()=='CROSS' or on is None or not any(isinstance(e.this,exp.Column) and isinstance(e.expression,exp.Column) and e.this.table.casefold()!=e.expression.table.casefold() for e in on.find_all(exp.EQ)):
                    raise ValueError('Joins require an explicit column relationship; no cartesian products')
            placeholders=list(tree.find_all(exp.Placeholder))
            if {p.name for p in placeholders}!=set(parameters) or any(not p.name for p in placeholders):raise ValueError('Named parameters must exactly match placeholders')
            for p in placeholders:p.replace(literal(parameters[p.name]))
            schemas={name:self._schema(source,table) for name,table in bindings.items()}
            tree=qualify(tree,dialect='postgres',schema=schemas,quote_identifiers=False,identify=False)
            scan=self._scan_guard(tree,bindings)
            names=tree.named_selects
            if not names or len(names)>128 or len({n.casefold() for n in names})!=len(names):raise ValueError('Use at most 128 uniquely named output columns')
            limit=tree.args.get('limit')
            if limit is not None and (not isinstance(limit.expression,exp.Literal) or not limit.expression.is_int or int(limit.expression.this)<0):raise ValueError('Use a nonnegative literal LIMIT')
            tree.set('limit',exp.Limit(expression=exp.Literal.number(min(int(limit.expression.this),max_rows+1) if limit else max_rows+1)))
            from_item=tree.args.get('from_')
            from_item=from_item.this if from_item is not None else None
            anchor_table=bindings[from_item.name.casefold()] if isinstance(from_item,exp.Table) else None
            for table in tree.find_all(exp.Table):table.set('this',exp.to_identifier('SG_DB:'+bindings[table.name.casefold()],quoted=False))
            compiled=tree.sql(dialect='postgres')
        except (sqlglot.errors.SqlglotError,TypeError,AttributeError) as error:raise ValueError('Invalid or unsupported SQL / source field reference: '+str(error)) from error
        identity=self._identity(source,schemas)
        plan={'source':source,'source_fingerprint':identity,'schemas':schemas,'tables':bindings,'anchor_table':anchor_table,'compiled_sql':compiled,'max_rows':max_rows,'mode':mode,'scan_budget':scan,'columns':names,'execution_location':'source'}
        ref=self.store.put('bus_query_plan',plan)
        return {'query_ref':ref,**{k:v for k,v in plan.items() if k!='schemas'},'source_accessed':False,'performance_guidance':['LIMIT bounds result rows, not source scans or aggregate/join work.','Source index use and execution plan are unavailable; large-query performance is unverified.','Narrow identities, time and columns before aggregates; reuse saved results for further analysis.','On timeout, retain the failed scope, narrow or partition it; no unchanged automatic retries. Gateway timeout does not prove remote execution was cancelled.'],'preparation':'local AST/catalog checks; source query not executed',
                'next_tool':'execute_bus_query' if mode=='structured' else 'execute_bus_readonly_sql'}

    def execute(self,query_ref,page_index=1,page_size=100,*,expected_mode='sql'):
        plan=self.store.get(query_ref,'bus_query_plan')['data'];source=plan['source']
        if plan['mode']!=expected_mode:raise ValueError('Execute with the same request style used during preparation')
        if source not in self.policies:raise ValueError('Query source policy removed')
        if plan.get('execution_location')=='gateway':return self._execute_gateway(query_ref,plan,page_index,page_size)
        schemas={name:self._schema(source,table) for name,table in plan['tables'].items()}
        if self._identity(source,schemas)!=plan['source_fingerprint']:raise ValueError('Source policy or fields changed; prepare again')
        integer(page_index,'page_index',1,5000);integer(page_size,'page_size',1,200);offset=(page_index-1)*page_size
        if offset>=plan['max_rows']:raise ValueError('Page exceeds prepared result row budget')
        config=self.models._source(source,online=True);policy=self.policies[source];tc=self.models._transport_config(config)
        request={'sql':plan['compiled_sql'],'tablenameeng':plan.get('anchor_table') or next(iter(plan['tables'].values())),'pageIndex':page_index,'pageSize':page_size}
        began=time.monotonic();budget=min(tc.timeout_seconds,policy.get('timeout_seconds',20))
        try:
            raw=self.models.transport_factory(tc)._exchange(('invoke '+policy['service']+'.getDataListBySQL('+json.dumps(request,separators=(',',':'))+')\r\n').encode(),timeout=budget)
        except SourceError as error:
            context=dict(stage='source_execute',source_accessed=True,source_outcome='unknown',query_ref=query_ref,
                         service=policy['service'],elapsed_ms=round((time.monotonic()-began)*1000,1),timeout_seconds=budget,
                         remote_cancellation_confirmed=False)
            for key,value in context.items():error.scope.setdefault(key,value)
            raise
        packet=self.models._packet(raw)
        if str(packet['code']) not in {'200','302'}:raise SourceError('source_business_error',f"Query rejected by source: code={packet['code']}",stage='source_response',source_accessed=True,source_outcome='failed',source_code=packet['code'],source_message=str(packet.get('message',''))[:500],query_ref=query_ref,service=policy['service'],elapsed_ms=round((time.monotonic()-began)*1000,1),timeout_seconds=budget)
        data=packet.get('data')
        if isinstance(data,str):
            try:data=json.loads(data)
            except ValueError as error:raise SourceError('source_protocol_error','Invalid source query JSON') from error
        if str(packet['code'])=='302':data={'count':0,'values':[]}
        if not isinstance(data,dict) or type(data.get('count')) is not int or data['count']<0 or not isinstance(data.get('values'),list):raise SourceError('source_protocol_error','Invalid source query wrapper')
        total=data['count'];cells=data['values']
        if len(cells)!=min(page_size,max(0,total-offset)) or any(not isinstance(r,dict) for r in cells):raise SourceError('source_protocol_error','Query page/count mismatch')
        cells=cells[:max(0,plan['max_rows']-offset)];rows=[]
        for record in cells:
            normalized={}
            for key,cell in record.items():
                value=cell.get('code') if isinstance(cell,dict) and cell.get('code') not in (None,'') else cell.get('value') if isinstance(cell,dict) else cell
                if isinstance(value,float) and not math.isfinite(value):raise SourceError('source_protocol_error','Nonfinite source query value')
                normalized[key]=value
            rows.append(normalized)
        truncated=total>plan['max_rows'];more=offset+len(rows)<min(total,plan['max_rows'])
        columns=sorted({k for r in rows for k in r}) if rows else plan['columns']
        metadata={'source_fingerprint':plan['source_fingerprint'],'source_environment':'production','origin':self.models._source(source)['origin'],'data_environment':self.models._source(source).get('data_environment','unknown'),'model_source_id':source,'service':policy['service'],
                  'model_source_fingerprint':self.models.fingerprint(source),'execution_location':'source','query_ref':query_ref,'mode':plan['mode'],'series_kind':'records','complete':not more and not truncated,'gaps':[],
                  'page_index':page_index,'page_size':page_size,'next_page':page_index+1 if more else None,'truncated':truncated,
                  'source_reported_count':total,'count_scope':'prepared capped SQL result, not whole-table count','columns':columns,
                  'source_cell_semantics':'Original code/value cells retained; source empty-string null representation is preserved','scan_budget':plan['scan_budget']}
        ref=self.store.put('records',{'rows':rows,'source_cells':cells,'columns':columns,'metadata':metadata},parents=[query_ref])
        return {'result_ref':ref,'returned_rows':len(rows),'columns':columns,'next_page':metadata['next_page'],'truncated':truncated,'metadata':metadata,'source_accessed':True,'read_tool':'read_measurement_result'}

    def _artifact_backend(self,source,tables):
        from .artifact_query import ArtifactBackend
        if any(not isinstance(k,str) or not NAME.fullmatch(k) for k in tables):raise ValueError('Use simple artifact table aliases')
        return ArtifactBackend(self.store,source,tables,timeout=self.policies[source].get('timeout_seconds',20),source_validator=self.source_validator)

    def _prepare_gateway(self,source,sql,tables,parameters,max_rows,mode):
        from data_gateway.readonly_query import ReadonlySQL
        backend=self._artifact_backend(source,tables)
        prepared=ReadonlySQL(backend).prepare(sql,tables,parameters,max_rows)
        plan={'source':source,'source_fingerprint':self._identity(source,{}),'mode':mode,'execution_location':'gateway',
              'tables':deepcopy(tables),'sql':sql,'parameters':parameters,'max_rows':max_rows,'engine_query_ref':prepared['query_ref'],'execution_plan':prepared['execution_plan']}
        ref=self.store.put('bus_query_plan',plan,parents=[r['ref'] for r in backend.inputs])
        return {'query_ref':ref,'mode':mode,'execution_location':'gateway','source_accessed':False,'input_rows':backend.input_rows,
                'execution_plan':prepared['execution_plan'],'shared_engine':'readonly_sql','max_rows':max_rows,
                'source_fingerprint':plan['source_fingerprint'],'warnings':prepared['warnings'],
                'pagination':'Execute once, then read_measurement_result offset/limit on the returned artifact',
                'next_tool':'execute_bus_query' if mode=='structured' else 'execute_bus_readonly_sql'}

    def _execute_gateway(self,query_ref,plan,page_index,page_size):
        from data_gateway.readonly_query import ReadonlySQL
        integer(page_index,'page_index',1,5000);integer(page_size,'page_size',1,200)
        if page_index!=1:raise ValueError('Gateway computes one capped artifact; use read_measurement_result offset/limit for its pages')
        source=plan['source']
        if self._identity(source,{})!=plan['source_fingerprint']:raise ValueError('Source policy changed; prepare again')
        backend=self._artifact_backend(source,plan['tables'])
        began=time.monotonic()
        try:
            answer=ReadonlySQL(backend).query(plan['sql'],plan['tables'],plan['parameters'],plan['max_rows'],expected_query_ref=plan['engine_query_ref'])
        except SourceError as error:
            error.scope.update(stage='gateway_execute',source_accessed=False,source_outcome='not_attempted',query_ref=query_ref,input_rows=backend.input_rows,available_result_refs=[r['ref'] for r in backend.inputs],execution_plan=plan['execution_plan'],elapsed_ms=round((time.monotonic()-began)*1000,1),timeout_seconds=backend.driver.timeout)
            raise
        columns=answer['columns']
        if len(columns)>128 or len(set(columns))!=len(columns):raise ValueError('Use at most 128 uniquely named output columns')
        rows=[dict(zip(columns,row,strict=True)) for row in answer['rows']]
        metadata={'source_fingerprint':plan['source_fingerprint'],'source_environment':'production','origin':self.models._source(source)['origin'],'data_environment':self.models._source(source).get('data_environment','unknown'),'model_source_id':source,
                  'model_source_fingerprint':self.models.fingerprint(source),'execution_location':'gateway','query_ref':query_ref,
                  'mode':plan['mode'],'series_kind':'records','complete':not answer['truncated'],'truncated':answer['truncated'],'gaps':[],
                  'columns':columns,'execution_plan':answer['execution_plan'],'input_rows':backend.input_rows,'inputs':backend.inputs,
                  'unit_semantics':'SQL arithmetic follows actual artifact storage types; input units retained in metadata.inputs; no implicit conversion'}
        ref=self.store.put('records',{'rows':rows,'columns':columns,'metadata':metadata},parents=[query_ref])
        return {'result_ref':ref,'returned_rows':len(rows),'columns':columns,'next_page':None,'truncated':answer['truncated'],
                'metadata':metadata,'source_accessed':False,'read_tool':'read_measurement_result'}

    @staticmethod
    def _column(name):
        if name=='*':return exp.Star()
        if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?',name):raise ValueError('Use a simple [table.]column identifier')
        parts=name.split('.');return exp.column(parts[-1],table=parts[0] if len(parts)==2 else None)

    def prepare_structured(self,source,tables,query,max_rows=200,execution='auto'):
        if not isinstance(query,dict) or set(query)-{'from','select','joins','where','group_by','order_by','limit'}:raise ValueError('Invalid structured query keys')
        if query.get('from') not in tables or not isinstance(query.get('select'),list) or not 1<=len(query['select'])<=128:raise ValueError('Bind a FROM table and 1..128 selections')
        selections=[]
        for item in query['select']:
            if isinstance(item,str):node=self._column(item)
            else:
                if not isinstance(item,dict) or set(item)-{'column','aggregate','as'}:raise ValueError('Invalid selection')
                node=self._column(item['column']);aggregate=item.get('aggregate')
                if aggregate:
                    functions={'count':exp.Count,'sum':exp.Sum,'avg':exp.Avg,'min':exp.Min,'max':exp.Max}
                    if aggregate not in functions:raise ValueError('Unsupported structured aggregate')
                    node=functions[aggregate](this=node)
                if item.get('as'):
                    if not NAME.fullmatch(item['as']):raise ValueError('Invalid output alias')
                    node=node.as_(item['as'])
            selections.append(node)
        tree=exp.select(*selections).from_(query['from'])
        for join in query.get('joins',[]):
            if set(join)-{'table','type','on'} or join.get('table') not in tables or join.get('type','inner') not in {'inner','left'}:raise ValueError('Invalid structured join')
            pairs=join.get('on',[])
            if not pairs or len(pairs)>8:raise ValueError('Join needs 1..8 column pairs')
            tree=tree.join(join['table'],on=exp.and_(*(self._column(p['left']).eq(self._column(p['right'])) for p in pairs)),join_type=join.get('type','inner'))
        predicates=[]
        operators={'eq':exp.EQ,'ne':exp.NEQ,'gt':exp.GT,'gte':exp.GTE,'lt':exp.LT,'lte':exp.LTE,'like':exp.Like}
        where=query.get('where',[])
        if not isinstance(where,list) or len(where)>50:raise ValueError('At most 50 structured conditions')
        for item in where:
            if set(item)-{'column','op','value'}:raise ValueError('Invalid condition')
            col=self._column(item['column']);op=item['op'];value=item.get('value')
            if op in {'is_null','not_null'} or (op in {'eq','ne'} and value is None):node=exp.Is(this=col,expression=exp.Null());node=exp.Not(this=node) if op in {'not_null','ne'} else node
            elif op=='in':
                if not isinstance(value,list) or not 1<=len(value)<=50:raise ValueError('IN requires 1..50 scalar values')
                node=exp.In(this=col,expressions=[literal(v) for v in value])
            elif op in operators:node=operators[op](this=col,expression=literal(value))
            else:raise ValueError('Unsupported structured operator')
            predicates.append(node)
        if predicates:tree=tree.where(exp.and_(*predicates))
        if query.get('group_by'):tree=tree.group_by(*(self._column(c) for c in query['group_by']))
        for order in query.get('order_by',[]):
            if set(order)-{'column','direction'} or order.get('direction','asc') not in {'asc','desc'}:raise ValueError('Invalid ordering')
            tree=tree.order_by(exp.Ordered(this=self._column(order['column']),desc=order.get('direction','asc')=='desc'),append=True)
        if 'limit' in query:integer(query['limit'],'limit',0,5000);tree=tree.limit(query['limit'])
        return self.prepare_sql(source,tree.sql(dialect='postgres'),tables,max_rows=max_rows,mode='structured',execution=execution)
