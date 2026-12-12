"""Bounded persistent model jobs and MCP-compatible artifact transport."""
import base64
from concurrent.futures import ThreadPoolExecutor
from collections import OrderedDict
from contextlib import contextmanager
import hashlib
from .model_engines import BASELINE, engine_version as version
from importlib.metadata import PackageNotFoundError
import json
import math
import os
from pathlib import Path
import re
import shutil
import threading
import time
import uuid

from .analysis_store import _alive, _process_token
from .network_model_source import ModelSource, VERSION
from .regions import resolve_region_scope, REGIONS, MODEL_SCOPES, default_selection_profile
from .model_scenario import ModelScenario
from .source_errors import SourceError


class ArtifactError(SourceError):
    """A cached build cannot be reused. A new build may replace it."""


class UnavailableArtifact(ArtifactError):
    def __init__(self):
        super().__init__('model_artifact_unavailable',
                         'Package not found or evicted. Check the reference and rebuild if needed.')


class ExpiredArtifact(ArtifactError):
    def __init__(self):
        super().__init__('model_artifact_expired', 'Package expired. Discard partial bytes and rebuild.')


class InvalidArtifact(ArtifactError):
    def __init__(self):
        super().__init__('model_artifact_invalid', 'Model package or manifest is inconsistent. Discard partial bytes and rebuild.')


def _manifest(path, ref):
    try:
        data = json.loads(path.read_text())
        if not isinstance(data, dict) or data.get('artifact_ref') != ref:
            raise InvalidArtifact()
        size, expiry = data.get('bytes'), data.get('expires_at')
        if type(size) is not int or size <= 0:
            raise InvalidArtifact()
        if type(expiry) not in (int, float) or not math.isfinite(expiry):
            raise InvalidArtifact()
        if not isinstance(data.get('sha256'), str) or not re.fullmatch('[0-9a-f]{64}', data['sha256']):
            raise InvalidArtifact()
        return data
    except (ValueError, OverflowError) as exc:
        raise InvalidArtifact() from exc


def _file_version(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _last_use(archive):
    # Older releases touched the ZIP. Keep that history without changing its version.
    stamp = archive.stat().st_mtime_ns
    try:
        return max(stamp, archive.with_suffix('.artifact.json').stat().st_mtime_ns)
    except FileNotFoundError:
        return stamp


class NetworkModels:
    def __init__(self, backend, root, rules_path, schema='SG_DATACENTER', max_bytes=2_000_000_000,
                 ttl_seconds=604800, max_rows=500000, timeout=600,
                 cache_dataset_id=None, source_cache_max_bytes=512_000_000, scope_catalog_path=None):
        self.backend,self.root,self.rules_path,self.schema=backend,Path(root),Path(rules_path),schema
        self.max_bytes,self.ttl_seconds,self.max_rows,self.timeout=max_bytes,ttl_seconds,max_rows,timeout
        self.cache_dataset_id, self.source_cache_max_bytes = cache_dataset_id, source_cache_max_bytes
        self.scope_catalog_path = Path(scope_catalog_path) if scope_catalog_path else None
        self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.lock=threading.RLock()
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='network-model')
        self.pending=set()
        self.view_lock=threading.RLock()
        self.view_models=OrderedDict()
        self._verified_archives = OrderedDict()
        from .model_source_cache import SourceCaptures
        from .model_inspection import ModelInspections
        self.source_captures = SourceCaptures(self)
        self.inspections = ModelInspections(self)
        from .electrical_model_service import ElectricalModels
        self.electrical = ElectricalModels(self)
        # A new service instance owns this configured cache directory.
        for p in self.root.glob('*.job.json'):
            data=json.loads(p.read_text())
            owner=data.get('owner_pid')
            alive=_alive(owner, data.get('owner_token')) if owner else False
            if data['state'] in {'queued','running'} and not alive:
                data.update(state='failed',error={'reason':'model_build_interrupted','message':'Gateway restarted during build'})
                self._save(p,data)
                ref=self._ref(data['job_ref'])
                shutil.rmtree(self.root/(ref+'.building'),ignore_errors=True)
        # Building directories belong to active workers; do not remove another process's files.

    def close(self):self.executor.shutdown(wait=False)

    @staticmethod
    def _ref(ref):
        if not isinstance(ref,str) or not re.fullmatch('[a-f0-9]{64}',ref):raise ValueError('Invalid model reference')
        return ref

    @staticmethod
    def _save(path,data):
        temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
        temporary.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False))
        temporary.replace(path)

    def capture_generation(self, refresh=False, scope=None):
        path = self.root / 'capture-generation.json'
        if scope is not None:
            from .electrical_structure import digest
            key = ('source-grid:' + scope['object_id'] if isinstance(scope, dict) else
                   scope if isinstance(scope,str) and scope.startswith('source-grid:') else resolve_region_scope(scope)['scope_id'])
            path = self.root / ('capture-generation-' + digest(key) + '.json')
        with self.lock:
            if refresh:
                self._save(path, {'generation': uuid.uuid4().hex})
            return json.loads(path.read_text())['generation'] if path.exists() else 'initial'

    def _demo_profile(self):
        from .network_model_demo import load_profile
        return load_profile(self.rules_path.with_name('model-demo.json'))

    def discover(self, detail=False):
        configured = self._configured_scopes()
        if not detail:
            from .model_selection import load_rules
            rules = load_rules(self.rules_path)
            scopes = []
            for key in MODEL_SCOPES:
                definition = resolve_region_scope(key)
                profile = default_selection_profile(key)
                scopes.append({'scope_id': key, 'model_ref': 'grid:' + key, 'model_revision': None, 'name': definition['name'],
                               'scope_kind': 'regional' if key in REGIONS else ('state_grid' if key == 'state_grid' else 'composite'),
                               'coverage': '、'.join(member['name'] for member in definition['members']),
                               'selection_profile': profile,
                               'min_ac_kv': rules['profiles'][profile]['min_ac_kv'],
                               'readiness': 'not_checked'})
            if configured is not None:
                scopes = configured
            return {
                'count': len(scopes),
                'electrical_views': self.electrical.capabilities(),
                'scopes': scopes,
                'source': {'source_id': self.backend.source_id, 'driver': self.backend.driver.name,
                           'snapshot_id': self.backend.provenance()['metadata_snapshot']},
                'time_basis': 'source_snapshot_only; historical state reconstruction is not supported',
                'selection_rule_version': rules['version'],
                'selection_rule_status': rules['status'],
                'selection_note': '电压为工程初始筛选门槛，不是全电压完整覆盖，也不是电气等值。',
                'default_purpose': 'topology',
                'source_cache': {'dataset_id': self.cache_dataset_id or self.backend.source_id,
                                 'shared_across_backends': self.cache_dataset_id is not None,
                                 'policy': 'frozen_until_explicit_refresh' if self.cache_dataset_id else 'source_identity_or_explicit_refresh',
                                 'source_cache_max_bytes': self.source_cache_max_bytes,
                                 'inspection_result': 'get_network_model_job.data.inspection; check quality after succeeded'},
                'supported_purposes': ['topology', 'power_flow', 'demo_power_flow'],
                'availability': 'registered_scopes_not_readiness_verified',
                'build_enabled': True,
                'formats': {name: {'version': baseline, 'installation_verified': False}
                            for name, baseline in BASELINE.items()},
                'next_actions': {
                    'inspect': {'tool': 'inspect_network_model', 'required_arguments': ['scope_id']},
                    'build': {'tool': 'build_network_model', 'required_arguments': ['scope_id']},
                    'details': {'tool': 'discover_network_models', 'arguments': {'detail': True}},
                },
                'listing_complete': True,
                'message': f'已列出全部{len(scopes)}个登记模型范围，可直接向用户展示名称；仅查询列表到此完成，无需逐项检查或构建。',
                'warning': '登记范围不是已生成产物或计算就绪证明；选择范围后按具体用途检查准备度。SDK版本是配置基线，本次未探测安装。',
            }
        engines={}
        for name in ['pandapower','pypsa']:
            try:engines[name]={'installed':True,'version':version(name)}
            except (PackageNotFoundError,ValueError,FileNotFoundError):engines[name]={'installed':False,'install':'make model-engines'}
        return {'build_enabled':True,
                'build_requirement':'Captured source records; multi-query transaction consistency is not verified. Explicit refresh_source invalidates cached source captures',
                'implementation':'source_parameters_client_scenarios_and_explicit_demo',
                'scenario_schema':ModelScenario.model_json_schema(),
                'scenario_semantics':'Complete injection replacement; source node IDs; no measured-state claim; one explicit Slack per island',
                'scopes':configured if configured is not None else [resolve_region_scope(k) for k in MODEL_SCOPES],'formats':engines,
                'purposes':['topology','power_flow','demo_power_flow'],'default_format':'pandapower',
                'demo_profile':self._demo_profile(),
                'selection_profiles':ModelSource(self.backend,self.rules_path,self.schema).rules['profiles'],
                'boundary_policies':['retain_external_stub','internal_only'],'model_time':'source_snapshot_only',
                'topology_views':{'tool':'get_network_topology_view','optional':True,'levels':[None,'region','station','equipment'],'display_groups_are_not_electrical_equivalents':True},
                'readiness_semantics':{'power_flow_ready':'Ready for the artifact declared purpose, including explicitly assumed demo scenarios',
                                       'demo_only':'Must not be interpreted as a measured operating model','real_power_flow_ready':'Source-backed operating model readiness'},
                'workflow':['inspect_network_model','build_network_model','get_network_model_job',
                            'get_network_model_artifact','read_network_model_artifact'],
                'transport':{'encoding':'base64','max_chunk_bytes':196608,'shared_filesystem_required':False},
                'warning':'Scope names and SDK availability do not prove model completeness or power-flow readiness'}

    def _configured_scopes(self):
        """Optional source directory supplied by a deployment, independent of backend.

        Names/counts are declarations. Extraction still verifies source identity,
        ancestor membership and actual records; a catalog never grants readiness.
        """
        if self.scope_catalog_path is None:
            return None
        from .model_selection import load_rules
        rules=load_rules(self.rules_path)
        catalog=json.loads(self.scope_catalog_path.read_text())
        entries=catalog.get('entries',[])
        if not isinstance(entries,list) or len(entries)>1000:
            raise ValueError('Invalid source model catalog')
        scopes=[];seen=set()
        for entry in entries:
            ref=entry.get('source_scope',{})
            identifier=ref.get('object_id')
            if (set(ref)!={'source_instance','object_type','object_id'} or
                ref['source_instance']!=self.backend.source_id or ref['object_type']!='grid' or
                not isinstance(identifier,str) or not identifier or len(identifier)>256 or identifier in seen):
                raise ValueError('Invalid or duplicate catalog source identity')
            seen.add(identifier)
            profile=entry.get('selection_profile','provincial')
            if profile not in rules['profiles'] or not isinstance(entry.get('name'),str):
                raise ValueError('Invalid catalog name or profile')
            scopes.append({'scope_id':'source-grid:'+identifier,'model_ref':'grid:source-grid:'+identifier,
                           'model_revision':None,'name':entry['name'],'scope_kind':'source_grid',
                           'coverage':entry['name'],'selection_profile':profile,
                           'min_ac_kv':rules['profiles'][profile]['min_ac_kv'],'readiness':'not_checked',
                           'source_scope':ref,'family':entry.get('family'),'level':entry.get('level'),
                           'parent_id':entry.get('parent_id'),'declared_counts':entry.get('counts',{}),
                           'representation':entry.get('representation')})
        return scopes

    def _arguments(self,scope_id,target_format='pandapower',selection_profile=None,
                   boundary_policy='retain_external_stub',model_time=None,purpose='topology',scenario=None):
        from .model_scenario import normalize_scenario
        scenario=normalize_scenario(scenario)
        if purpose=='topology' and scenario is not None:raise ValueError('Scenario requires power_flow or demo_power_flow purpose')
        # Source directory identities already used by electrical views are also
        # valid build inputs. Keep the public string signature and verify the
        # complete ancestor chain during source extraction.
        explicit = isinstance(scope_id, str) and scope_id.startswith('source-grid:')
        if explicit:
            identifier = scope_id[len('source-grid:'):]
            if not identifier or len(identifier)>256:
                raise ValueError('Invalid source grid identifier')
            resolved_scope = {'source_instance': self.backend.source_id,
                              'object_type': 'grid', 'object_id': identifier}
            profile = 'provincial'
            for registered in self._configured_scopes() or []:
                if registered['scope_id']==scope_id:
                    profile=registered['selection_profile']
                    break
        else:
            definition=resolve_region_scope(scope_id)
            resolved_scope=definition['scope_id']
            profile=default_selection_profile(definition['scope_id'])
        if target_format not in {'pandapower','pypsa'}:raise ValueError('Supported formats: pandapower, pypsa')
        if boundary_policy not in {'retain_external_stub','internal_only'}:raise ValueError('Unsupported boundary policy')
        if model_time is not None:raise ValueError('Historical state reconstruction is not verified; omit model_time')
        if purpose not in {'topology','power_flow','demo_power_flow'}:raise ValueError('Unsupported purpose')
        rules=ModelSource(self.backend,self.rules_path,self.schema).rules
        if selection_profile is not None and selection_profile not in rules['profiles']:raise ValueError('Unknown selection profile')
        return {'scope_id':resolved_scope,'target_format':target_format,'selection_profile':selection_profile or profile,
                'boundary_policy':boundary_policy,'model_time':model_time,'purpose':purpose,'scenario':scenario}

    def open_view(self, model_ref, **arguments):
        return self.electrical.open(model_ref, **arguments)

    def locate_objects(self, view_ref, objects, expected_model_revision):
        return self.electrical.store.locate(view_ref, objects, expected_model_revision)

    def read_view(self, view_ref, stream, cursor=None, limit=200):
        return self.electrical.store.read(view_ref, stream, cursor, limit)

    def view(self,scope_id,level=None,selected_object_id=None,voltage_min_kv=None,
             node_offset=0,edge_offset=0,limit=200,expected_view_ref=None):
        from .topology_views import topology_view
        selected_station=selected_object_id.split(':',1)[1] if selected_object_id and selected_object_id.startswith('station:') else None
        normalized=self._arguments(scope_id)
        args = {'scope_id': normalized['scope_id'], 'selection_profile':normalized['selection_profile'],
                'station_id': selected_station, 'min_ac_kv': voltage_min_kv,
                '_capture_generation': self.capture_generation(scope=normalized['scope_id'])}
        key = self.source_captures.key(args)
        with self.view_lock:
            if key not in self.view_models:
                self.view_models[key] = self._extract(args)
                while len(self.view_models)>2:self.view_models.popitem(last=False)
            self.view_models.move_to_end(key)
            data=self.view_models[key]
        return topology_view(data,data['source_cache']['captured_source_instance'],level,selected_object_id,node_offset,edge_offset,limit,expected_view_ref)

    def inspect(self,scope_id,selection_profile=None,boundary_policy='retain_external_stub',model_time=None,
                purpose='topology',scenario=None,target_format='pandapower',refresh_source=False):
        args=self._arguments(scope_id,target_format,selection_profile,boundary_policy,model_time,purpose,scenario)
        args['_capture_generation'] = self.capture_generation(refresh_source, scope=args['scope_id'])
        return self.inspections.submit(args)

    def _prepare(self, source, args):
        from .network_model_parameters import convert_parameters
        from .network_model_readiness import evaluate_readiness
        from .network_model_demo import prepare_demo
        from .model_scenario import validate_source_references
        validate_source_references(source,args['scenario'])
        profile=self._demo_profile()
        parameters=convert_parameters(source,args['scenario'],profile['frequency_hz'])
        quality=evaluate_readiness(source,args['scenario'],parameters)
        source['parameter_conversion']=parameters
        source['quality']={**source['quality'],**quality}
        # Keep historical source reasons available while publishing actionable checks.
        if args['purpose']=='topology':
            if any(g['id'] in parameters['lines'] for g in parameters['issues']):
                source['quality']['blocking_reasons'].append('line_parameters_unverified')
            return source
        blockers=[c for c in quality['checks'] if c['status'] not in {'pass','not_applicable'}
                  and c['check']!='bus_reduction_and_island_balance' and 'ac_power_flow' in c['purposes']]
        if args['purpose']=='power_flow' and blockers:return source
        model=prepare_demo(source,profile,args['scenario'],parameters,strict=args['purpose']=='power_flow')
        if args['purpose']=='demo_power_flow':
            model['quality']['source_readiness']=quality['readiness']
            model['quality']['source_checks']=quality['checks']
        model['source_model']={k:v for k,v in source.items() if k!='source_identity'}
        model['source_identity']=source['source_identity']
        model['scope_ref']=source.get('scope_ref')
        model['counts']=source['counts']
        return model

    def _extract(self,args,progress=None):
        return self.source_captures.get(args, progress)

    def build(self,scope_id,target_format='pandapower',selection_profile=None,
              boundary_policy='retain_external_stub',model_time=None,purpose='topology',scenario=None,
              refresh_source=False,expected_model_revision=None):
        args=self._arguments(scope_id,target_format,selection_profile,boundary_policy,model_time,purpose,scenario)
        args['expected_model_revision'] = expected_model_revision
        generation = self.capture_generation(refresh_source, scope=args['scope_id'])
        args['_capture_generation'] = generation
        try:engine_version=version(target_format)
        except PackageNotFoundError:raise ValueError('Model SDK missing; install the models extra') from None
        fingerprint={'request':args,'source':self.source_captures.key(args),'rules':self.rules_path.read_text(),
                     'demo_profile':self.rules_path.with_name('model-demo.json').read_text() if purpose in {'demo_power_flow','power_flow'} else None,
                     'adapter':VERSION,'delivery_contract':'electrical-map-v1.3','capture_generation':generation,'engine':engine_version,'dataset':self.cache_dataset_id or self.backend.source_id,'schema':self.schema}
        ref=hashlib.sha256(json.dumps(fingerprint,sort_keys=True).encode()).hexdigest()
        with self.lock:
            path=self.root/(ref+'.job.json')
            if path.exists():
                previous=json.loads(path.read_text())
                if previous['state'] in {'queued','running'}:
                    if _alive(previous.get('owner_pid'), previous.get('owner_token')):
                        from .model_job_progress import job_response
                        return job_response({**previous,'cache_hit':False})
                if previous['state']=='succeeded':
                    try:
                        self.artifact(previous['artifact_ref'])
                        from .model_job_progress import job_response
                        return job_response({**previous,'cache_hit':True})
                    except (ValueError, ArtifactError):
                        pass
            if len(self.pending)>=4:raise ValueError('Model job queue is full; retry after a running job finishes')
            data={'owner_pid':os.getpid(),'owner_token':_process_token(os.getpid()),'job_ref':ref,'request':args,'state':'queued','stage':'queued','created_at':time.time(),
                  'expires_at':time.time()+self.ttl_seconds,'cache_hit':False}
            self._save(path,data);self.pending.add(ref)
            self.executor.submit(self._run,ref,args,fingerprint['source'])
            from .model_job_progress import job_response
            return job_response(data)

    def _run(self,ref,args,identity):
        started=time.monotonic()
        work=self.root/(ref+'.building');path=self.root/(ref+'.job.json')
        try:
            with self.lock:
                data=json.loads(path.read_text());data.update(state='running',stage='reading_source');self._save(path,data)
            model=self._extract(args)
            baseline = model['baseline']
            source_cache = model['source_cache']
            captured_source = model['source_cache']['captured_source_instance']
            if args.get('expected_model_revision') is not None and args['expected_model_revision'] != baseline['model_revision']:
                from .measurement import SourceError
                raise SourceError('revision_mismatch', 'Extracted source differs from requested model baseline')
            model=self._prepare(model,args)
            model.update(baseline=baseline, artifact_ref=ref, source_instance=captured_source)
            if args['purpose']=='power_flow' and not model['quality']['power_flow_ready']:
                with self.lock:
                    data.update(state='failed',stage='quality_check',quality=model['quality'],counts=model['counts'],
                                error={'reason':'model_not_calculation_ready','message':'Source parameters/state/injections are incomplete'})
                    self._save(path,data)
                return
            with self.lock:
                data.update(stage='exporting',counts=model['counts'],quality=model['quality'],source_cache=source_cache);self._save(path,data)
            from .network_model_export import export_model
            summary,archive=export_model(model,args['target_format'],work)
            if time.monotonic()-started>self.timeout:raise ValueError('Model build exceeded cooperative deadline')
            size=archive.stat().st_size
            if size>self.max_bytes:raise ValueError('Artifact exceeds configured cache capacity')
            with archive.open('rb') as file: digest=hashlib.file_digest(file,'sha256').hexdigest()
            with self.lock:
                target = self.root / (ref + '.zip')
                self._prune(size, replacing=target)
                archive.replace(target)
                manifest={**summary,'artifact_ref':ref,'sha256':digest,'bytes':size,'expires_at':time.time()+self.ttl_seconds,'source_cache':source_cache,
                          'transport':{'tool':'read_network_model_artifact','encoding':'base64','max_chunk_bytes':196608},
                          'package_format':'zip','files':[summary['model_file'],'quality.json','source-model.json','element-map.json','calculation-structure.json']+(['demo-assumptions.json'] if summary['quality'].get('demo_only') else ['scenario-inputs.json'] if 'scenario' in model else [])}
                self._save(self.root/(ref+'.artifact.json'),manifest)
                data.update(state='succeeded',stage='complete',artifact_ref=ref,completed_at=time.time())
                self._save(path,data)
        except Exception as exc:
            with self.lock:
                data=json.loads(path.read_text())
                data.update(state='failed',stage='failed',error={'reason':getattr(exc,'reason','model_build_failed'),'message':str(exc)[:500]})
                self._save(path,data)
        finally:
            shutil.rmtree(work,ignore_errors=True)
            with self.lock:self.pending.discard(ref)

    def _prune(self, incoming, *, replacing=None):
        # A rebuild atomically replaces this path. Charging both packages
        # against the final budget would evict unrelated historical results.
        files = sorted((p for p in self.root.glob('*.zip') if p != replacing), key=_last_use)
        total=sum(p.stat().st_size for p in files)
        for p in files:
            meta=self.root/(p.stem+'.artifact.json')
            try:
                expired = not meta.exists() or _manifest(meta, p.stem)['expires_at'] <= time.time()
            except InvalidArtifact:
                # A corrupt entry must not block publishing its replacement.
                expired = True
            if expired or total+incoming>self.max_bytes:
                total-=p.stat().st_size;p.unlink();meta.unlink(missing_ok=True)

    def _located(self, ref, suffix):
        direct=self.root/(ref+suffix)
        if direct.is_file():return direct
        parent=self.root.parent
        if not parent.is_dir():return None
        matches=[path for path in parent.glob('*/'+ref+suffix) if path.is_file()]
        return matches[0] if len(matches)==1 else None

    def job(self,job_ref):
        path=self._located(self._ref(job_ref),'.job.json')
        with self.lock:
            if path is None or not path.is_file():raise ValueError('Unknown model job')
            from .model_job_progress import job_response
            return job_response(json.loads(path.read_text()))

    def _package(self, artifact_ref):
        ref = self._ref(artifact_ref)
        meta = self._located(ref, '.artifact.json')
        archive = self._located(ref, '.zip')
        if meta is None or archive is None:
            raise UnavailableArtifact()
        if meta.parent != archive.parent:
            raise InvalidArtifact()
        data = _manifest(meta, ref)
        if data['expires_at'] <= time.time():
            raise ExpiredArtifact()
        if archive.stat().st_size != data['bytes']:
            raise InvalidArtifact()
        os.utime(meta, None)
        return data, archive, meta

    @contextmanager
    def _verified_package(self, artifact_ref, expected_sha256=None):
        # The caller holds self.lock. Hash and read the same open file, including
        # on a resumed transfer whose first requested offset is nonzero.
        manifest, archive, meta = self._package(artifact_ref)
        if expected_sha256 is not None and expected_sha256 != manifest['sha256']:
            raise SourceError('model_artifact_changed',
                              'Artifact digest changed. Discard partial bytes, read the manifest again and restart at offset 0.')
        with archive.open('rb') as file:
            before = os.fstat(file.fileno())
            if before.st_size != manifest['bytes']:
                raise InvalidArtifact()
            version = _file_version(before)
            key = (version, manifest['sha256'])
            if self._verified_archives.get(archive) != key:
                if hashlib.file_digest(file, 'sha256').hexdigest() != manifest['sha256']:
                    raise InvalidArtifact()
            yield manifest, file
            if not meta.is_file():
                raise UnavailableArtifact()
            if (_file_version(archive.stat()) != version
                    or _file_version(os.fstat(file.fileno())) != version):
                raise InvalidArtifact()
            if manifest['expires_at'] <= time.time():
                raise ExpiredArtifact()
            self._verified_archives[archive] = key
            self._verified_archives.move_to_end(archive)
            if len(self._verified_archives) > 128:
                self._verified_archives.popitem(last=False)

    @contextmanager
    def _artifact_access(self):
        with self.lock:
            try:
                yield
            except FileNotFoundError as exc:
                # Another worker may prune the package during an open or read.
                raise UnavailableArtifact() from exc

    def artifact(self, artifact_ref):
        with self._artifact_access(), self._verified_package(artifact_ref) as (manifest, _):
            return manifest

    def read(self, artifact_ref, offset=0, length=196608, expected_sha256=None):
        if type(offset) is not int or offset<0 or type(length) is not int or not 1<=length<=196608:
            raise ValueError('offset must be nonnegative; length must be 1..196608')
        if expected_sha256 is not None and (not isinstance(expected_sha256, str)
                or not re.fullmatch('[0-9a-f]{64}', expected_sha256)):
            raise ValueError('expected_sha256 must be a lowercase SHA-256 hex digest')
        with self._artifact_access(), self._verified_package(artifact_ref, expected_sha256) as (manifest, file):
            if offset > manifest['bytes']:
                raise ValueError('Offset exceeds artifact length')
            file.seek(offset)
            chunk = file.read(length)
            if len(chunk) != min(length, manifest['bytes'] - offset):
                raise InvalidArtifact()
            return {'artifact_ref':artifact_ref,'offset':offset,'bytes':len(chunk),'total_bytes':manifest['bytes'],
                    'base64':base64.b64encode(chunk).decode(),'sha256':manifest['sha256'],
                    'next_offset':offset+len(chunk) if offset+len(chunk)<manifest['bytes'] else None}
