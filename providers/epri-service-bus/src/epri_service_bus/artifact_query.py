"""Adapt bounded saved bus artifacts to the existing shared read-only SQL engine."""
from contextlib import contextmanager
from types import SimpleNamespace
import hashlib
import json
import math
import re
import sqlite3
import time
from data_gateway.query_values import quote

class ArtifactBackend:
    def __init__(self,store,source,bindings,timeout=20,source_validator=None):
        if not isinstance(bindings,dict) or not 1<=len(bindings)<=32:raise ValueError('Use 1..32 artifact table bindings')
        self.store=store;self.source_id=source;self.bindings=bindings;self.tables={};self.rows={};self.inputs=[];total=0;size=0;cells=0
        for index,(alias,reference) in enumerate(sorted(bindings.items())):
            references=reference if isinstance(reference,list) else [reference]
            if not 1<=len(references)<=128:raise ValueError('Use 1..128 saved page references per table')
            collected=[];columns=set()
            for ref in references:
                if not isinstance(ref,str) or not re.fullmatch(r'artifact:[a-f0-9]{64}',ref):raise ValueError('Gateway execution requires explicit artifact:<result_ref> bindings; first fetch a bounded source projection')
                document=store.get(ref[9:]);data=document['data'];meta=data.get('metadata',{})
                valid=meta.get('source_environment')=='production' and meta.get('model_source_id')==source
                if source_validator is not None:valid=bool(source_validator(source,meta))
                if not valid:raise ValueError('Artifact must belong to the requested production source; do not mix test/other providers')
                rows=data.get('rows')
                if not isinstance(rows,list) or any(not isinstance(r,dict) for r in rows):raise ValueError('Artifact must contain record-shaped rows')
                total+=len(rows);size+=len(json.dumps(rows,allow_nan=False).encode());cells+=sum(len(r) for r in rows)
                if total>50000 or size>32*1024*1024 or cells>1000000:raise ValueError('Gateway artifact input exceeds 50000 rows / 32 MB / 1000000 cells')
                collected.extend(rows);columns.update(meta.get('columns',data.get('columns',[])));columns.update(k for r in rows for k in r)
                self.inputs.append({'ref':ref[9:],'metadata':meta,'rows':len(rows)})
            if not columns:raise ValueError('Empty artifact needs declared result columns')
            if len(columns)>128 or any(not isinstance(c,str) or not c or '\x00' in c for c in columns):raise ValueError('Artifact columns exceed budget or have invalid names')
            key='artifact_table_'+str(index);self.rows[key]=(sorted(columns),collected)
            self.tables[str(reference)]=SimpleNamespace(available=True,key=key,physical='main.'+quote(key),row_count=len(collected))
        self.input_rows=total;self.input_bytes=size
        self.driver=ArtifactDriver(self.rows,timeout)
        self.driver.identity=hashlib.sha256(json.dumps({'source':source,'bindings':bindings},sort_keys=True).encode()).hexdigest()
    def _table(self,reference):
        if str(reference) not in self.tables:raise ValueError('Unknown artifact table binding')
        return self.tables[str(reference)]
    @staticmethod
    def _page_limits(limit,offset):
        if type(limit) is not int or not 1<=limit<=5000 or offset!=0:raise ValueError('Artifact query limit must be 1..5000')
    @staticmethod
    def _value(v):
        if v is None or type(v) in (str,int,float,bool):
            if isinstance(v,float) and not math.isfinite(v):raise ValueError('Nonfinite query parameter')
            return v
        raise ValueError('Only scalar query parameter values supported')

class ArtifactDriver:
    name='sqlite'
    def __init__(self,rows,timeout):self.rows=rows;self.timeout=timeout;self.identity=None
    def cache_identity(self):return self.identity
    @contextmanager
    def session(self):
        connection=sqlite3.connect(':memory:')
        try:
            for name,(columns,rows) in self.rows.items():
                connection.execute('CREATE TABLE '+quote(name)+' ('+','.join(quote(c) for c in columns)+')')
                def encode(v):
                    if isinstance(v,(dict,list)):return json.dumps(v,sort_keys=True,allow_nan=False)
                    return v
                connection.executemany('INSERT INTO '+quote(name)+' VALUES ('+','.join('?' for _ in columns)+')',([encode(row.get(c)) for c in columns] for row in rows))
            began=time.monotonic();connection.set_progress_handler(lambda:int(time.monotonic()-began>self.timeout),1000)
            yield SimpleNamespace(connection=connection)
        finally:connection.close()
