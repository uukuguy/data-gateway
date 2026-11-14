"""Configured model reads and a durable, explicitly refreshed object directory.

No database fallback, measurement endpoint mutation, automatic source scan, or SQL
entry point. A directory generation is promoted only after bounded pages finish.
"""
from contextlib import closing, contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import uuid

from data_gateway.contracts import MeasurementConfig
from .measurement import DubboDiagnosticTransport, PROMPT, SourceError

IDENTIFIER = re.compile(r'[A-Z][A-Z0-9_]{0,127}\Z')
SERVICE = re.compile(r'dcloud\.model\.(?:common|dev|wide|auto)\.[A-Za-z][A-Za-z0-9]*\Z')


def integer(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{name} must be an integer in [{low},{high}]')
    return value


def stamp():
    return datetime.now(timezone.utc).isoformat()


class ModelSources:
    def __init__(self, sources, root, transport_factory=DubboDiagnosticTransport):
        if not isinstance(sources, dict):
            raise ValueError('Model sources must be a configuration object')
        self.sources = deepcopy(sources)
        self.root = Path(root)
        self.transport_factory = transport_factory
        for source, config in self.sources.items():
            if not isinstance(source, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', source):
                raise ValueError('Invalid model source ID')
            if not isinstance(config, dict) or set(config)-{'host','port','origin','tables','timeout_seconds','max_response_bytes','enabled','data_environment'}:
                raise ValueError('Invalid model source configuration')
            if config.get('data_environment','unknown') not in {'unknown','historical_copy','live_production','test'}:
                raise ValueError('Invalid source data environment')
            if config.get('origin') not in {'test','production'}:
                raise ValueError('Model source requires explicit test/production origin')
            if type(config.get('enabled', True)) is not bool:
                raise ValueError('enabled must be boolean')
            if not isinstance(config.get('host'), str) or not config['host'].strip():
                raise ValueError('Model source host required')
            integer(config.get('port',20880),'port',1,65535)
            tables=config.get('tables')
            if not isinstance(tables,dict):raise ValueError('Model tables must be configured')
            self._transport_config(config)
            for table, entry in tables.items():
                if not isinstance(table,str) or not IDENTIFIER.fullmatch(table):raise ValueError('Invalid configured table')
                if not isinstance(entry,dict) or set(entry)-{'service','columns','key_column','name_column','label'}:
                    raise ValueError('Invalid table definition')
                if not isinstance(entry.get('service'),str) or not SERVICE.fullmatch(entry['service']):raise ValueError('Invalid model service')
                columns=entry.get('columns')
                if not isinstance(columns,list) or not columns or any(not isinstance(c,str) or not IDENTIFIER.fullmatch(c) for c in columns) or len(set(columns))!=len(columns):
                    raise ValueError('Configured model columns must be unique identifiers')
                if entry.get('key_column','ID') not in columns or entry.get('name_column','NAME') not in columns:
                    raise ValueError('Directory key and name must be configured columns')

    @staticmethod
    def _transport_config(config):
        return MeasurementConfig(mode='dubbo_diagnostic',host=config['host'],port=config.get('port',20880),
            timeout_seconds=config.get('timeout_seconds',20),max_response_bytes=config.get('max_response_bytes',1024*1024))

    def _source(self, source, *, online=False):
        if source not in self.sources:raise ValueError('Unknown model source; discover configured sources first')
        config=self.sources[source]
        if online and not config.get('enabled',True):raise SourceError('source_not_connected','Model source disabled in configuration')
        return config

    def fingerprint(self, source):
        config={k:v for k,v in self._source(source).items() if k not in {'enabled','timeout_seconds','max_response_bytes'}}
        return hashlib.sha256(json.dumps({'source':source,'config':config},sort_keys=True,separators=(',',':')).encode()).hexdigest()

    def discover(self):
        from .source_directory import SourceDirectory, DEFINITIONS
        directory=self.source_directory
        sources={}
        for name,c in self.sources.items():
            sources[name]={'origin':c['origin'],'data_environment':c.get('data_environment','unknown'),
                'environment_semantics':'origin describes business lineage; data_environment describes this connected copy; neither verifies freshness',
                'verification_scope':'not_checked_by_this_discovery','enabled':c.get('enabled',True),
                'endpoint':{'host':c['host'],'port':c.get('port',20880)},
                'tables':deepcopy(c['tables']),'source_fingerprint':self.fingerprint(name),'live_data_verified':False,
                'dictionaries':{kind:directory.search(name,kind,limit=1)['tables'][0] for kind in DEFINITIONS}}
        return {'sources':sources,'directory_query':'auto_cache_or_bounded_source; source_for_live; cache_for_offline','refresh':'explicit_bounded_pages_or_configured_instance_sync',
            'scope':'Configured business table bindings and source dictionary progress; metadata registration does not verify business access',
            'directory_tools':['search_bus_directory','refresh_bus_directory','search_bus_catalog','refresh_bus_catalog']}

    def query(self, source, table, columns=None, filters=None, page_index=1, page_size=50, search_predicate=None):
        config=self._source(source,online=True)
        if table not in config['tables']:raise ValueError('Table is not configured for this model source')
        definition=config['tables'][table];allowed=definition['columns']
        columns=allowed if columns is None else columns
        if not isinstance(columns,list) or not columns or len(columns)>64 or any(c not in allowed for c in columns) or len(set(columns))!=len(columns):
            raise ValueError('Columns must be unique configured fields')
        integer(page_index,'page_index',1,1000000);integer(page_size,'page_size',1,200)
        filters=[] if filters is None else filters
        if not isinstance(filters,list) or len(filters)>10:raise ValueError('At most 10 structured filters supported')
        predicates=[]
        for f in filters:
            if not isinstance(f,dict) or set(f)!={'field','op','value'} or f['field'] not in allowed or f['op']!='eq' or not isinstance(f['value'],str) or len(f['value'])>256 or any(ord(c)<32 for c in f['value']):
                raise ValueError('Filter requires configured field, eq, and a bounded string value')
            predicates.append(f["field"]+"='"+f['value'].replace("'","''")+"'")
        request={'tableName':table,'pageSize':page_size,'pageIndex':page_index,'propertyList':','.join(columns),
                 'orderStr':definition.get('key_column','ID')+' ASC'}
        if search_predicate:predicates.append(search_predicate)
        if predicates:request['filter']=' AND '.join(predicates)
        transport_config=self._transport_config(config)
        command=('invoke '+definition['service']+'.getDataList('+json.dumps(request,ensure_ascii=True,allow_nan=False,separators=(',',':'))+')\r\n').encode('ascii')
        from data_gateway.diagnostics import span
        with span('source.read') as phase:
            phase.update(source_access_attempted=True)
            raw=self.transport_factory(transport_config)._exchange(command,timeout=transport_config.timeout_seconds)
            phase.update(source_response_received=True)
        packet=self._packet(raw)
        code=packet.get('code')
        if str(code) not in {'200','302'}:raise SourceError('source_business_error',f'Model source code={code}; request rejected')
        data=packet.get('data')
        if isinstance(data,str):
            try:data=json.loads(data)
            except ValueError as error:raise SourceError('source_protocol_error','Invalid model data JSON') from error
        if str(code)=='302':data={'count':0,'values':[]}
        if isinstance(data,list):total=None;cells=data
        elif isinstance(data,dict):total=data.get('count');cells=data.get('values')
        else:raise SourceError('source_protocol_error','Invalid model result wrapper')
        if total is not None and (type(total) is not int or total<0):raise SourceError('source_protocol_error','Invalid model count')
        if not isinstance(cells,list) or len(cells)>page_size:raise SourceError('source_protocol_error','Model page exceeds requested size or has invalid records')
        rows=[];code_only_fields={}
        for record in cells:
            if not isinstance(record,dict) or set(record)-set(columns):raise SourceError('source_protocol_error','Unexpected model fields')
            row={}
            for field,cell in record.items():
                if isinstance(cell,dict):
                    if 'value' in cell:
                        row[field]=cell['value']
                    elif isinstance(cell.get('code'),str) and cell['code']:
                        row[field]=cell['code']
                        code_only_fields[field]=code_only_fields.get(field,0)+1
                    else:raise SourceError('source_protocol_error','Dictionary cell missing value and usable source code')
                else:row[field]=cell
            rows.append(row)
        offset=(page_index-1)*page_size
        if total is not None and len(rows)>max(0,total-offset):raise SourceError('source_protocol_error','Model count contradicts page')
        if total is not None and not rows and offset<total:raise SourceError('source_protocol_error','Empty page before reported end')
        next_page=page_index+1 if ((offset+len(rows)<total) if total is not None else len(rows)==page_size) else None
        return {'source_id':source,'origin':config['origin'],'data_environment':config.get('data_environment','unknown'),'source_fingerprint':self.fingerprint(source),'service':definition['service'],
                'table':table,'rows':rows,'source_cells':cells,'reported_count':total,'page_index':page_index,'page_size':page_size,
                'next_page':next_page,'read_at':stamp(),'transaction_snapshot_verified':False,
                'cell_decoding':{'code_only_fields':code_only_fields,'semantics':'Code-only cells retain the original source code; translated value is unavailable, not inferred'}}

    @staticmethod
    def _packet(raw):
        try:
            prompt=PROMPT.search(raw)
            if prompt is None:raise ValueError('Missing prompt')
            text=raw[:prompt.start()].decode().strip()
            text=re.sub(r'^dubbo>[ \t]*(?:\r?\n)?','',text).lstrip()
            text=re.sub(r'\r?\nelapsed: \d+ ms\.\s*$','',text)
            packet=json.loads(text)
            if isinstance(packet,str):packet=json.loads(packet)
            if not isinstance(packet,dict) or type(packet.get('code')) not in (str,int):raise ValueError('Missing source code')
            return packet
        except (ValueError,UnicodeError,TypeError) as error:
            raise SourceError('source_protocol_error','Malformed model source response') from error

    @contextmanager
    def _db(self, source):
        self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        path=self.root/(self.fingerprint(source)+'.sqlite3')
        with closing(sqlite3.connect(path,timeout=10)) as db, db:
            path.chmod(0o600);db.row_factory=sqlite3.Row
            db.execute('CREATE TABLE IF NOT EXISTS state (name TEXT PRIMARY KEY, active TEXT, staging TEXT, next_page INTEGER, page_size INTEGER, expected INTEGER, complete INTEGER, updated TEXT, last_error TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS objects (name TEXT, generation TEXT, id TEXT, label TEXT, record TEXT, PRIMARY KEY(name,generation,id))')
            existing={row[1] for row in db.execute('PRAGMA table_info(state)')}
            for column in ('active_updated TEXT','active_expected INTEGER'):
                if column.split()[0] not in existing:db.execute('ALTER TABLE state ADD COLUMN '+column)
            yield db

    def index_state(self,source,table):
        """Local generation progress without searching or reading source records."""
        if table not in self._source(source)['tables']:raise ValueError('Unknown configured catalog table')
        with self._db(source) as db:
            row=db.execute('SELECT * FROM state WHERE name=?',(table,)).fetchone()
            if row is None:return {'table':table,'indexed_count':0,'complete':False,'refresh_in_progress':False,'next_page':None,'updated_at':None,'reported_count':None,'last_error':None,'page_size':None}
            active=row['active'];generation=active or row['staging'];count=db.execute('SELECT count(*) FROM objects WHERE name=? AND generation=?',(table,generation)).fetchone()[0]
            staging=db.execute('SELECT count(*) FROM objects WHERE name=? AND generation=?',(table,row['staging'])).fetchone()[0] if row['staging'] else 0
            return {'table':table,'indexed_count':count,'complete':bool(active and row['complete']),'refresh_in_progress':bool(row['staging']),
                    'next_page':row['next_page'] if row['staging'] else None,'updated_at':row['active_updated'] if active else row['updated'],
                    'reported_count':row['active_expected'] if active else row['expected'],'last_error':row['last_error'],
                    'page_size':row['page_size'],'staging_count':staging,'staging_expected':row['expected'] if row['staging'] else None,'generation':active,'staging_generation':row['staging']}

    def refresh(self, source, table, max_pages=1, page_size=100, reset=False):
        config=self._source(source,online=True)
        if table not in config['tables']:raise ValueError('Unknown model table')
        integer(max_pages,'max_pages',1,8);integer(page_size,'page_size',1,200)
        if type(reset) is not bool:raise ValueError('reset must be boolean')
        # Hold a per-source SQLite write lock to prevent two workers advancing the same page.
        with self._db(source) as db:
            db.execute('BEGIN IMMEDIATE')
            state=db.execute('SELECT * FROM state WHERE name=?',(table,)).fetchone()
            if state is None:
                db.execute('INSERT INTO state (name,active,staging,next_page,page_size,expected,complete,updated,last_error) VALUES (?,?,?,?,?,?,?,?,?)',(table,None,uuid.uuid4().hex,1,page_size,None,0,None,None))
            elif reset or not state['staging']:
                db.execute('DELETE FROM objects WHERE name=? AND generation<>COALESCE(?,\'\')',(table,state['active']))
                db.execute('UPDATE state SET staging=?,next_page=1,page_size=?,expected=NULL,last_error=NULL WHERE name=?',(uuid.uuid4().hex,page_size,table))
            elif state['page_size']!=page_size:raise ValueError('Continue refresh with the same page_size or reset explicitly')
            db.commit()
        for _ in range(max_pages):
            try:
                with self._db(source) as db:
                    db.execute('BEGIN IMMEDIATE')
                    state=db.execute('SELECT * FROM state WHERE name=?',(table,)).fetchone()
                    if not state['staging']:break
                    page=self.query(source,table,page_index=state['next_page'],page_size=state['page_size'])
                    if state['expected'] is not None and page['reported_count']!=state['expected']:
                        raise SourceError('source_changed_during_refresh','Reported model count changed; reset refresh to start a new generation')
                    key=config['tables'][table].get('key_column','ID');label=config['tables'][table].get('name_column','NAME')
                    for record,cells in zip(page['rows'],page['source_cells'],strict=True):
                        codes={k:(v.get('code') if isinstance(v,dict) else v) for k,v in cells.items()}
                        identifier=codes.get(key) if isinstance(codes.get(key),str) and codes[key] else record.get(key)
                        if not isinstance(identifier,str) or not identifier:raise SourceError('source_protocol_error','Directory row has no string key')
                        stored={'values':record,'codes':codes,'missing_translation_fields':[k for k,v in cells.items() if isinstance(v,dict) and 'value' not in v]}
                        try:db.execute('INSERT INTO objects VALUES (?,?,?,?,?)',(table,state['staging'],identifier,str(record.get(label) or ''),json.dumps(stored,ensure_ascii=False)))
                        except sqlite3.IntegrityError as error:raise SourceError('source_pagination_changed','Duplicate key across pages; reset refresh') from error
                    complete=page['next_page'] is None
                    db.execute('UPDATE state SET next_page=?,expected=?,updated=?,last_error=NULL WHERE name=?',(page['next_page'],page['reported_count'],page['read_at'],table))
                    if complete:
                        db.execute('UPDATE state SET active=staging,staging=NULL,complete=1,active_updated=updated,active_expected=expected WHERE name=?',(table,))
                        db.execute('DELETE FROM objects WHERE name=? AND generation<>?',(table,state['staging']))
            except SourceError as error:
                with self._db(source) as db:db.execute('UPDATE state SET last_error=? WHERE name=?',(error.reason,table))
                raise
        return next(row for row in self.search(source)['tables'] if row['table']==table)

    def search(self, source, query='', table=None, limit=20, offset=0, filters=None, exclude_id=None, service=None, attribute_in=None, source_lookup=False):
        config=self._source(source)
        if not isinstance(query,str) or len(query)>256:raise ValueError('query must be a bounded string')
        integer(limit,'limit',1,100);integer(offset,'offset',0,10000000)
        if table is not None and table not in config['tables']:raise ValueError('Unknown model table')
        filters=[] if filters is None else filters
        if service is not None and service not in {v['service'] for v in config['tables'].values()}:raise ValueError('No configured object directory for this service')
        if attribute_in is not None:
            if table is None or not isinstance(attribute_in,dict) or len(attribute_in)!=1:raise ValueError('Bounded attribute set requires one configured table')
            for field,values in attribute_in.items():
                if field not in config['tables'][table]['columns'] or not isinstance(values,list) or len(values)>2000 or any(not isinstance(v,str) or len(v)>256 for v in values):raise ValueError('Invalid bounded directory attribute set')
        if not isinstance(filters,list) or len(filters)>10:raise ValueError('At most 10 structured directory filters supported')
        if filters and table is None:raise ValueError('Filtered directory search requires a configured table')
        for item in filters:
            if not isinstance(item,dict) or set(item)!={'field','op','value'} or item['field'] not in config['tables'][table]['columns'] or item['op']!='eq' or not isinstance(item['value'],str) or len(item['value'])>256:
                raise ValueError('Directory filter requires a configured field, eq and a bounded string')
        if exclude_id is not None and (not isinstance(exclude_id,str) or len(exclude_id)>256):raise ValueError('Invalid excluded directory ID')
        tables=[];objects=[];total=0
        with self._db(source) as db:
            for name in sorted(config['tables']):
                if table is not None and table!=name:continue
                if service is not None and config['tables'][name]['service']!=service:continue
                state=db.execute('SELECT * FROM state WHERE name=?',(name,)).fetchone()
                generation=(state['active'] or state['staging']) if state else None
                visible=db.execute('SELECT count(*) FROM objects WHERE name=? AND generation=?',(name,generation)).fetchone()[0]
                tables.append({'table':name,'indexed_count':visible,'complete':bool(state and state['active'] and state['complete']),
                    'next_page':state['next_page'] if state and state['staging'] else None,'refresh_in_progress':bool(state and state['staging']),
                    'updated_at':(state['active_updated'] if state['active'] else state['updated']) if state else None,
                    'refresh_updated_at':state['updated'] if state else None,
                    'reported_count':(state['active_expected'] if state['active'] else state['expected']) if state else None,'last_error':state['last_error'] if state else None})
                escaped=query.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
                where="name=? AND generation=? AND (id LIKE ? ESCAPE '\\' OR label LIKE ? ESCAPE '\\')"
                params=(name,generation,'%'+escaped+'%','%'+escaped+'%')
                if exclude_id is not None:
                    where+=' AND id<>?'
                    params+=(exclude_id,)
                for item in filters:
                    where+=" AND json_extract(record,'$.codes."+item['field']+"')=?"
                    params+=(item['value'],)
                if attribute_in is not None:
                    for field,values in attribute_in.items():
                        if values:
                            where+=" AND json_extract(record,'$.values."+field+"') IN ("+','.join('?' for _ in values)+')'
                            params+=tuple(values)
                        else:where+=' AND 0'
                found=db.execute('SELECT count(*) FROM objects WHERE '+where,params).fetchone()[0]
                remaining=max(0,limit-len(objects))
                if remaining and offset<total+found:
                    rows=db.execute('SELECT id,label,record FROM objects WHERE '+where+' ORDER BY id LIMIT ? OFFSET ?',(*params,remaining,max(0,offset-total)))
                    for r in rows:
                        stored=json.loads(r['record'])
                        objects.append({'source_id':source,'table':name,'object_id':r['id'],'name':r['label'],
                            'attributes':stored.get('values',stored),'source_codes':stored.get('codes',{}),
                            'missing_translation_fields':stored.get('missing_translation_fields',[])})
                total+=found
        if source_lookup and (source_lookup == 'force' or not objects or any(not item['complete'] for item in tables)):
            return self._search_source(source, query, table, limit, offset, filters, exclude_id, service, attribute_in, tables)
        return {'source_id':source,'origin':config['origin'],'data_environment':config.get('data_environment','unknown'),'source_fingerprint':self.fingerprint(source),'objects':objects,'total':total,
            'next_offset':offset+len(objects) if offset+len(objects)<total else None,'tables':tables,'read_from':'local_index',
            'source_accessed':False,'transaction_snapshot_verified':False}

    def _search_source(self, source, query, table, limit, offset, filters, exclude_id, service, attribute_in, states):
        from .source_search import search_source
        return search_source(self, source, query, table, limit, offset, filters, exclude_id, service, attribute_in, states)

    def find_organizations(self, **kwargs):
        from .organizations import Organizations
        return Organizations(self).find(**kwargs)

    def get_organization(self, **kwargs):
        from .organizations import Organizations
        return Organizations(self).get(**kwargs)

    @property
    def source_directory(self):
        if not hasattr(self,'_source_directory'):
            from .source_directory import SourceDirectory
            self._source_directory=SourceDirectory(self)
        return self._source_directory

    def refresh_directory(self, source, kind, max_pages=1, page_size=100, reset=False):
        return self.source_directory.refresh(source,kind,max_pages,page_size,reset)

    def search_directory(self, source, kind, query='', table=None, limit=20, offset=0, object_code=None, metric_id=None, bound_tables=None, source_lookup=False):
        return self.source_directory.search(source,kind,query,table,limit,offset,object_code=object_code,metric_id=metric_id,bound_tables=bound_tables,source_lookup=source_lookup)
