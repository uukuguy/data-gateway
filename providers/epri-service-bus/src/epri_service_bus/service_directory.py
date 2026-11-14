"""Observed bus interface directory: native metadata only, never business invocation."""
from copy import deepcopy
import hashlib,json,re,os
from .model_sources import ModelSources,integer,stamp
from .measurement import PROMPT,SourceError
TABLE='BUS_SERVICE_INTERFACES'
LABELS={'ConModel':'电力容器模型','OrgModel':'组织机构模型','GenerateDevModel':'发电设备模型','TransformDevModel':'变电设备模型',
        'TransmitDevModel':'输电设备模型','DcDevModel':'直流设备模型','DistributeDevModel':'配电设备模型',
        'AuxiliaryDevModel':'辅助设备模型','ComputerDevModel':'计算机设备模型','NetworkDevModel':'网络设备模型',
        'SecurityDevModel':'安防设备模型','SoftwareModel':'软件模型','StationUnitModel':'厂站自动化模型'}
INTERFACE=re.compile(r'(?:[A-Za-z_$][A-Za-z0-9_$]*\.)+[A-Za-z_$][A-Za-z0-9_$]*\Z')
class ServiceDirectory(ModelSources):
    def __init__(self,models):
        configs=deepcopy(models.sources);self.models=models
        for config in configs.values():config['tables']={TABLE:{'service':'dcloud.model.common.ConModel','columns':['ID','NAME','INTERFACE']}}
        super().__init__(configs,models.root/'source-services',models.transport_factory)
    def fingerprint(self,source):
        c=self._source(source);identity={'source':source,'host':c['host'],'port':c.get('port',20880),'origin':c['origin'],'namespace':'native_service_directory','format':1}
        return hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    def snapshot_path(self,source):return self.root/(self.fingerprint(source)+'.snapshot.json')
    def query(self,source,table,columns=None,filters=None,page_index=1,page_size=50):
        if table!=TABLE or columns is not None or filters:raise ValueError('Only the bounded native service directory is supported')
        integer(page_index,'page_index',1,1000000);integer(page_size,'page_size',1,200);c=self._source(source,online=True);path=self.snapshot_path(source)
        if page_index==1:
            tc=self._transport_config(c);tc=tc.model_copy(update={'max_response_bytes':min(tc.max_response_bytes,65536)})
            raw=self.transport_factory(tc)._exchange(b'ls\r\n',timeout=min(5,tc.timeout_seconds));prompt=PROMPT.search(raw)
            if prompt is None:raise SourceError('source_protocol_error','Service directory has no completed metadata response')
            body=raw[:prompt.start()].decode().strip();body=re.sub(r'^dubbo>\s*','',body)
            lines=[line.strip() for line in body.splitlines() if line.strip() and line.strip()!='ls']
            if any(len(line)>256 or not INTERFACE.fullmatch(line) for line in lines):raise SourceError('source_protocol_error','Unrecognized native service directory response')
            names=sorted(set(lines))
            if len(names)>2000:raise SourceError('source_response_budget','Service interface count exceeds metadata budget')
            snapshot={'interfaces':names,'read_at':stamp(),'source_fingerprint':self.fingerprint(source)};self.root.mkdir(parents=True,exist_ok=True,mode=0o700);tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(snapshot));tmp.chmod(0o600);os.replace(tmp,path)
        else:
            if not path.exists():raise SourceError('source_catalog_checkpoint_missing','Service snapshot missing; explicitly rebuild rather than requerying an unknown page')
            snapshot=json.loads(path.read_text())
            if snapshot.get('source_fingerprint')!=self.fingerprint(source):raise SourceError('source_configuration_changed','Service directory source changed')
        total=len(snapshot['interfaces']);offset=(page_index-1)*page_size;rows=[];cells=[]
        for name in snapshot['interfaces'][offset:offset+page_size]:
            row={'ID':name,'NAME':LABELS.get(name.rsplit('.',1)[-1],name.rsplit('.',1)[-1]),'INTERFACE':name};rows.append(row);cells.append({k:{'code':v,'value':v} for k,v in row.items()})
        return {'rows':rows,'source_cells':cells,'reported_count':total,'next_page':page_index+1 if offset+len(rows)<total else None,
                'read_at':snapshot['read_at'],'source_accessed':page_index==1,'discovery_method':'native_ls','provider_enablement':'not_inferred_from_interface_export'}
    def search(self,source,query='',table=None,limit=20,offset=0,excluded=None,**kwargs):
        attribute_in=None
        if excluded:
            with self._db(source) as db:
                state=db.execute('SELECT * FROM state WHERE name=?',(TABLE,)).fetchone();generation=(state['active'] or state['staging']) if state else None
                allowed=[r['id'] for r in db.execute('SELECT id FROM objects WHERE name=? AND generation=?',(TABLE,generation)) if r['id'] not in excluded]
            attribute_in={'INTERFACE':allowed}
        data=super().search(source,query,table or TABLE,limit,offset,attribute_in=attribute_in,**kwargs)
        for row in data['objects']:
            name=row['attributes']['INTERFACE'];tables=[t for t,b in self.models.sources[source]['tables'].items() if b['service']==name]
            row.update(configured=bool(tables),bound_tables=tables,provider_enabled_verified=None,
                       discovery_semantics='Exported interface metadata; not provider enablement, permission, or business read verification')
        return data
