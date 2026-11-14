"""Budgeted instance maintenance for bus-derived catalogs, independent of analysis jobs."""
from contextlib import contextmanager
from datetime import datetime,timezone
import fcntl,json,os,time
from copy import deepcopy
from pathlib import Path
from .source_directory import SourceDirectory,DEFINITIONS

DEFAULT={'enabled':False,'dictionary_interval_seconds':86400,'model_interval_seconds':86400,
         'page_size':200,'max_pages_per_tick':4,'tick_seconds':30,'excluded_services':[]}
BOUNDS={'dictionary_interval_seconds':(300,31536000),'model_interval_seconds':(300,31536000),
        'page_size':(1,200),'max_pages_per_tick':(1,8),'tick_seconds':(10,3600)}
def epoch(value):
    if not value:return None
    try:return datetime.fromisoformat(value.replace('Z','+00:00')).timestamp()
    except (ValueError,TypeError):return None

class CatalogSync:
    def __init__(self,models,root,directory=None,clock=time.time,services=None):
        self.models=models;self.root=Path(root);self.directory=directory if directory is not None else models.source_directory;self.clock=clock
        self.definitions=getattr(self.directory,'definitions',DEFINITIONS)
        from .service_directory import ServiceDirectory
        self.services=ServiceDirectory(models) if services is None else services
    def _load(self):
        path=self.root/'state.json'
        return json.loads(path.read_text()) if path.exists() else {'version':1,'sources':{}}
    @contextmanager
    def _edit(self):
        self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        with (self.root/'state.lock').open('a') as guard:
            fcntl.flock(guard,fcntl.LOCK_EX);doc=self._load()
            yield doc
            target=self.root/'state.json';tmp=self.root/'state.tmp';tmp.write_text(json.dumps(doc,ensure_ascii=False,indent=2));tmp.chmod(0o600);os.replace(tmp,target)
    def _source(self,doc,source):
        if source not in self.models.sources:raise ValueError('Unknown configured model source')
        fingerprint=self.models.fingerprint(source);sources=doc.setdefault('sources',{});saved=sources.get(source)
        if not saved or saved.get('source_fingerprint')!=fingerprint:
            presentation=list(saved.get('policy',{}).get('excluded_services',[])) if saved else []
            policy=deepcopy(DEFAULT);policy['excluded_services']=presentation
            saved={'source_fingerprint':fingerprint,'policy':policy,'jobs':{},'next_tick':0,
                   'configuration_changed':bool(saved)};sources[source]=saved
        return saved
    def targets(self,source):
        return ([('dictionary:services',self.services,'BUS_SERVICE_INTERFACES','dictionary')] if self.services else [])+[('dictionary:'+kind,self.directory,definition[0],'dictionary') for kind,definition in self.definitions.items()]+[
            ('model:'+table,self.models,table,'model') for table in self.models.sources[source]['tables']]
    def _selected(self,source,target):
        keys=[key for key,_,_,_ in self.targets(source)]
        if target is not None and target not in keys:raise ValueError('Unknown configured catalog target')
        return [target] if target is not None else keys
    def configure(self,source,patch):
        if not isinstance(patch,dict) or set(patch)-set(DEFAULT):raise ValueError('Unknown catalog synchronization policy field')
        for key,value in patch.items():
            if key=='excluded_services':
                from .service_directory import INTERFACE
                if not isinstance(value,list) or len(value)>2000 or any(not isinstance(name,str) or len(name)>256 or not INTERFACE.fullmatch(name) for name in value):raise ValueError('Invalid excluded service interface list')
            elif key=='enabled':
                if type(value) is not bool:raise ValueError('enabled must be boolean')
            elif type(value) is not int or not BOUNDS[key][0]<=value<=BOUNDS[key][1]:raise ValueError('Catalog policy value outside supported bounds: '+key)
        with self._edit() as doc:
            saved=self._source(doc,source);saved['policy'].update(patch);saved['configuration_changed']=False;saved['next_tick']=0
        return self.status(source)
    def request(self,source,target=None):
        keys=self._selected(source,target)
        with self._edit() as doc:
            saved=self._source(doc,source);saved['next_tick']=0
            for key in keys:
                job=saved['jobs'].setdefault(key,{})
                job.update(state='running' if job.get('inflight') else 'queued',requested=True,last_error=None,last_error_message=None,requested_at=self.clock())
        return self.status(source)
    def pause(self,source,target=None):
        keys=self._selected(source,target)
        with self._edit() as doc:
            saved=self._source(doc,source)
            for key in keys:saved['jobs'].setdefault(key,{}).update(state='paused',requested=False)
        return self.status(source)
    def status(self,source):
        saved=self._source(self._load(),source);policy=saved['policy'];rows=[]
        for key,view,table,kind in self.targets(source):
            index=view.index_state(source,table);job=saved['jobs'].get(key,{});at=epoch(index.get('updated_at'));age=max(0,self.clock()-at) if at is not None else None;interval=policy[kind+'_interval_seconds'];complete=index.get('complete',False)
            job_state=job.get('state','idle')
            if index.get('last_error') and not job.get('requested') and job_state=='idle':job_state='blocked'
            rows.append({**index,'target':key,'kind':kind,'job_state':job_state,'requested':job.get('requested',False),
                         'last_error':job.get('last_error') or index.get('last_error'),'last_error_message':job.get('last_error_message'),'last_attempt_at':job.get('last_attempt_at'),'last_successful_sync_at':index.get('updated_at') if complete else None,
                         'age_seconds':age,'max_age_seconds':interval,'stale':age>=interval if complete and age is not None else None,
                         'freshness':'unbuilt' if not complete else 'unknown' if age is None else 'stale' if age>=interval else 'fresh',
                         'source_change_tracking':'full_generation_pages; no source change cursor or transaction snapshot guarantee'})
        config=self.models.sources[source];bound={}
        excluded=policy.get('excluded_services',[])
        for table,binding in config['tables'].items():
            if binding['service'] not in excluded:bound.setdefault(binding['service'],[]).append(table)
        services=self.services.search(source,limit=100,excluded=excluded) if self.services else {'objects':[],'total':0,'next_offset':None}
        for row in rows:
            if row['target']=='dictionary:services':row['display_count']=services['total']
        from .service_directory import LABELS
        service_index = next((row for row in rows if row['target']=='dictionary:services'), {})
        known = bool(service_index.get('complete') or service_index.get('updated_at'))
        return {'display_name':'模型服务总线',
                'connectivity':{'state':'not_checked','checked_at':None},
                'service_catalog':{'state':'ready' if service_index.get('complete') else 'cached' if known else 'unbuilt','complete':bool(service_index.get('complete')),'last_successful_sync_at':service_index.get('last_successful_sync_at')},
                'configured_service_names':{name:LABELS.get(name.rsplit('.',1)[-1],name.rsplit('.',1)[-1]) for name in bound},
                'source_id':source,'source_enabled':config.get('enabled',True),'policy':dict(policy),
                'endpoint':{'host':config.get('host'),'port':config.get('port',20880),'protocol':'dubbo_diagnostic'},
                'origin':config.get('origin'),'data_environment':config.get('data_environment','unknown'),
                'configured_services':bound,'configured_service_count':len(bound),'services':services['objects'],
                'discovered_service_count':services['total'] if known else None,'services_next_offset':services['next_offset'],
                'service_discovery_semantics':'Observed exported interfaces; provider enablement and business data coverage are separate',
                'configuration_changed':saved.get('configuration_changed',False),'targets':rows,
                'freshness_semantics':'Last successful catalog alignment, not business observation time or live production freshness',
                'failure_policy':'Hold failed target for explicit review/resume; no automatic same-page retry'}
    def advance(self,source=None,can_access=lambda:True):
        self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        with (self.root/'runner.lock').open('a') as guard:
            try:fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:return {'state':'busy','source_requests':0}
            for selected in ([source] if source is not None else sorted(self.models.sources)):
                if selected not in self.models.sources:raise ValueError('Unknown configured model source')
                if not can_access() or not self.models.sources[selected].get('enabled',True):continue
                with self._edit() as doc:
                    saved=self._source(doc,selected)
                    for job in saved['jobs'].values():
                        if job.get('inflight'):
                            job.update(state='blocked',requested=False,inflight=False,last_error='catalog_sync_interrupted_unknown',last_error_message='Previous process stopped during a source page; inspect before explicitly resuming')
                saved=self._source(self._load(),selected);policy=saved['policy']
                if self.clock()<saved.get('next_tick',0):continue
                if not policy['enabled'] and not any(job.get('requested') and job.get('state') not in {'paused','blocked'} for job in saved['jobs'].values()):continue
                candidates=[]
                for row in self.status(selected)['targets']:
                    if row['job_state'] in {'paused','blocked'}:continue
                    if row['requested'] or policy['enabled'] and (row['refresh_in_progress'] or row['freshness']!='fresh'):candidates.append(row)
                if not candidates:continue
                row=min(candidates,key=lambda r:(not r['requested'],not r['refresh_in_progress'],epoch(r.get('last_successful_sync_at')) or 0,r['target']));key=row['target'];_,view,table,_=next(t for t in self.targets(selected) if t[0]==key);requests=0
                with self._edit() as doc:
                    current=self._source(doc,selected);current['next_tick']=self.clock()+policy['tick_seconds'];current['jobs'].setdefault(key,{}).update(state='running',requested=True,last_error=None,last_attempt_at=datetime.fromtimestamp(self.clock(),timezone.utc).isoformat())
                for _ in range(policy['max_pages_per_tick']):
                    current=self._source(self._load(),selected);job=current['jobs'].get(key,{})
                    if job.get('state')=='paused' or not can_access() or not self.models.sources[selected].get('enabled',True):break
                    try:
                        state=view.index_state(selected,table);size=state.get('page_size') if state.get('refresh_in_progress') else policy['page_size']
                        with self._edit() as doc:self._source(doc,selected)['jobs'].setdefault(key,{})['inflight']=True
                        requests+=1
                        progress=view.refresh(selected,table,max_pages=1,page_size=size or policy['page_size'],reset=False)
                        with self._edit() as doc:self._source(doc,selected)['jobs'].setdefault(key,{})['inflight']=False
                        if progress['complete'] and not progress['refresh_in_progress']:
                            with self._edit() as doc:
                                job=self._source(doc,selected)['jobs'].setdefault(key,{})
                                if job.get('state')!='paused':job.update(state='idle',requested=False,last_error=None)
                            break
                    except Exception as error:
                        with self._edit() as doc:
                            job=self._source(doc,selected)['jobs'].setdefault(key,{})
                            job['inflight']=False
                            if job.get('state')!='paused':job.update(state='blocked',requested=False,last_error=getattr(error,'reason','catalog_sync_internal_error'),last_error_message=str(error)[:240] if hasattr(error,'reason') else type(error).__name__)
                        break
                return {'state':'advanced','source_id':selected,'target':key,'source_requests':requests}
            return {'state':'idle','source_requests':0}
