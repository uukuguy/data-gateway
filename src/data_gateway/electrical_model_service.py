"""Lifecycle adapter for electrical views using the existing model job queue."""
import json
import os
import time

from .electrical_structure import VERSION, digest
from .electrical_views import FrozenViews, SCHEMA, SCHEMA_V2
from .measurement import SourceError
from .network_model_source import ModelSource
from .regions import MODEL_SCOPES, resolve_region_scope


class ElectricalModels:
    def __init__(self, models):
        self.models = models
        self.store = FrozenViews(models.root / 'electrical', models.max_bytes, models.ttl_seconds)
        self.registry = {'grid:' + key: key for key in MODEL_SCOPES}
        self.scope_profiles = {}
        self.scope_names = {}
        self.scope_root = models.root / 'source-scopes'
        self.scope_root.mkdir(exist_ok=True, mode=0o700)
        for path in self.scope_root.glob('*.json'):
            descriptor = json.loads(path.read_text())
            self.registry[descriptor['model_ref']] = descriptor['scope']
            self.scope_names[descriptor['model_ref']] = descriptor.get('name')
            self.scope_profiles[descriptor['model_ref']] = descriptor.get('selection_profile', 'provincial')

    def model_name(self, model_ref):
        scope = self.registry[model_ref]
        if not isinstance(scope, dict):
            return resolve_region_scope(scope)['name']
        with self.models.lock:
            if self.scope_names.get(model_ref):
                return self.scope_names[model_ref]
            # Upgrade legacy descriptors with one exact directory lookup, never a model build.
            try:
                page = self.models.backend.query_records(
                    self.models.schema + '.SG_CON_PWRGRID_B', columns=['ID', 'NAME'],
                    filters={'ID': scope['object_id']}, limit=2)
            except (SourceError, ValueError):
                return None
            rows = page['rows']
            if len(rows) != 1 or not isinstance(rows[0].get('NAME'), str) or not rows[0]['NAME'].strip():
                return None
            name = rows[0]['NAME']
            self.scope_names[model_ref] = name
            self.models._save(self.scope_root / (digest(model_ref) + '.json'),
                              {'model_ref': model_ref, 'scope': scope, 'name': name,
                               'selection_profile': self.scope_profiles.get(model_ref, 'provincial')})
            return name

    def capabilities(self):
        return {'schema': SCHEMA, 'open_tool': 'open_network_model_view', 'read_tool': 'read_network_model_view',
                'source_node_breaker': {'support': 'supported', 'readiness': 'not_checked',
                    'consistency': 'captured_records; source_transaction_consistency_unverified'},
                'calculation_bus_branch': {'support': 'supported', 'readiness': 'not_checked', 'requires': 'ready_artifact_with_element_map'},
                'optimization': {'support': 'unsupported', 'readiness': 'not_checked'},
                'targets': ['model', 'station', 'device'],
                'view_schemas': [SCHEMA, SCHEMA_V2], 'default_view_schema': SCHEMA,
                'source_grid_models': [{'model_ref': ref, 'name': self.model_name(ref), 'scope': scope, 'open_arguments': {
                    'model_ref': ref, 'selection_profile': self.scope_profiles.get(ref, 'provincial')},
                    'readiness': 'not_checked'} for ref, scope in self.registry.items() if isinstance(scope, dict)],
                'source_grid_root': {'argument':'scope', 'source':'find_business_objects grid object_ref',
                    'default_selection_profile':'provincial', 'all_available_ac_selection_profile':'station',
                    'default_view_schema':SCHEMA_V2, 'omit_model_ref':True},
                'macro_default_view_schema':SCHEMA_V2, 'macro_models':['grid:three_hua','grid:state_grid'],
                'locate_tool':'locate_network_model_objects',
                'v2': {'representation':'source_node_breaker','targets':['model','grid','station','device','summary_edge','unresolved'],
                       'streams':['summary_nodes','summary_edges'], 'open_arguments':{'view_schema':SCHEMA_V2},
                       'summary_semantics':'display_only_source_line_endpoints; not electrical_equivalents'}, 'max_page_records': 1000,
                'source_coordinates': False, 'computational_readiness_implied': False,
                'source_transaction_consistency_verified': False, 'cache_policy':'reuse_frozen_capture_until_refresh_source_or_expiry'}

    def open(self, model_ref, representation='source_node_breaker', expected_model_revision=None,
             selection_ref=None, parent_view_ref=None, target=None, boundary_policy=None,
             selection_profile=None, artifact_ref=None, refresh_source=False, view_schema=None, scope=None):
        result = self._open(model_ref, representation, expected_model_revision, selection_ref,
                            parent_view_ref, target, boundary_policy, selection_profile, artifact_ref,
                            refresh_source, view_schema, scope)
        return {**result, 'name': self.model_name(result['model_ref'])}

    def _open(self, model_ref, representation, expected_model_revision, selection_ref,
              parent_view_ref, target, boundary_policy, selection_profile, artifact_ref,
              refresh_source, view_schema, scope):
        m = self.models
        if view_schema not in {None, SCHEMA, SCHEMA_V2}:
            raise SourceError('unsupported_schema', 'Use a discovered view schema')
        if scope is not None:
            if model_ref is not None or parent_view_ref is not None or representation != 'source_node_breaker':
                raise SourceError('invalid_view_request', 'Explicit scope opens a source root; omit model_ref and parent_view_ref')
            if (not isinstance(scope, dict) or set(scope) != {'source_instance', 'object_type', 'object_id'}
                    or scope.get('source_instance') != m.backend.source_id or scope.get('object_type') != 'grid'
                    or not isinstance(scope.get('object_id'), str) or not 1 <= len(scope['object_id']) <= 256):
                raise SourceError('invalid_view_request', 'Use an exact grid object_ref from this source')
            model_ref = 'grid:source-grid:' + scope['object_id']
            # Source parent-chain validation occurs in the bounded preparation job.
            with m.lock:
                self.registry[model_ref] = dict(scope)
                self.scope_profiles[model_ref] = selection_profile or self.scope_profiles.get(model_ref, 'provincial')
                m._save(self.scope_root / (digest(model_ref) + '.json'), {'model_ref': model_ref, 'scope': scope,
                        'selection_profile': self.scope_profiles[model_ref],
                        'name': self.scope_names.get(model_ref)})
        if model_ref not in self.registry:

            raise SourceError('unknown_model', 'Choose a model_ref returned by discover_network_models')
        if representation not in {'source_node_breaker', 'calculation_bus_branch'}:
            raise SourceError('unsupported_representation', 'This representation is not available')
        if artifact_ref is not None and representation == 'source_node_breaker':
            raise SourceError('invalid_view_request', 'Source views do not accept a computational artifact')
        if parent_view_ref:
            if refresh_source:
                raise SourceError('invalid_view_request', 'Refresh a root capture; child views retain their parent baseline')
            parent = self.store.describe(parent_view_ref)
            if view_schema is not None and view_schema != parent['schema']:
                raise SourceError('revision_mismatch', 'Child schema must match its parent')
            if artifact_ref is not None and parent.get('artifact_ref') != artifact_ref:
                raise SourceError('revision_mismatch', 'Parent view belongs to another artifact')
            if parent['model_ref'] != model_ref or parent['representation'] != representation:
                raise SourceError('revision_mismatch', 'Parent view belongs to another model or representation')
            if selection_ref is not None and parent['selection_ref'] != selection_ref:
                raise SourceError('revision_mismatch', 'Selection must match the frozen parent')
            if selection_profile is not None or boundary_policy is not None:
                raise SourceError('invalid_view_request', 'Child views inherit selection and boundary policy')
            if not target:
                raise SourceError('invalid_target', 'Child view requires a returned station or device reference')
            return self.store.child(parent_view_ref, target, expected_model_revision)
        view_schema = view_schema or (SCHEMA_V2 if isinstance(self.registry[model_ref], dict) or model_ref in {'grid:three_hua', 'grid:state_grid'} else SCHEMA)
        if representation == 'calculation_bus_branch':
            if view_schema != SCHEMA:
                raise SourceError('unsupported_schema', 'Calculation artifacts currently use v1; v2 summaries are source-only')
            if refresh_source or target is not None or selection_profile is not None or boundary_policy is not None:
                raise SourceError('invalid_view_request', 'Calculation root selection is fixed by its artifact')
            return self._calculation(model_ref, artifact_ref, expected_model_revision, selection_ref)
        if target is not None:
            raise SourceError('invalid_view_request', 'Open a root view before selecting a child target')
        boundary_policy = boundary_policy or 'retain_external_stub'
        if boundary_policy not in {'retain_external_stub', 'internal_only'}:
            raise SourceError('invalid_view_request', 'Unknown boundary policy')
        selection_profile = selection_profile or self.scope_profiles.get(model_ref)
        source = ModelSource(m.backend, m.rules_path, m.schema, m.max_rows, m.timeout)
        if selection_profile is not None and selection_profile not in source.rules['profiles']:
            raise SourceError('invalid_view_request', 'Choose a discovered selection profile')
        generation = m.capture_generation(refresh_source, scope=self.registry[model_ref])
        args = {'scope_id': ({**self.registry[model_ref], 'source_instance': m.backend.source_id} if isinstance(self.registry[model_ref], dict) and m.cache_dataset_id else self.registry[model_ref]), 'selection_profile': selection_profile,
                'boundary_policy': boundary_policy, '_capture_generation': generation}
        ref = digest({'type': 'view_preparation-v2', 'source': m.source_captures.key(args), 'model': model_ref,
                      'view_schema':view_schema, 'profile': selection_profile, 'boundary': boundary_policy, 'rules': source.rules,
                      'dataset': m.cache_dataset_id or m.backend.source_id, 'schema': m.schema, 'adapter': VERSION, 'capture_generation': generation})
        path = m.root / (ref + '.job.json')
        with m.lock:
            if path.exists():
                job = json.loads(path.read_text())
                if job['state'] == 'succeeded':
                    try:
                        view = self.store.describe(job['view_ref'])
                    except SourceError as exc:
                        if exc.reason != 'view_expired':
                            raise
                    else:
                        if expected_model_revision is not None and expected_model_revision != view['model_revision']:
                            raise SourceError('revision_mismatch', 'Requested model revision differs; reopen explicitly')
                        if selection_ref is not None and selection_ref != view['selection_ref']:
                            raise SourceError('revision_mismatch', 'Requested selection differs')
                        return {**view, 'last_source_read': job.get('last_source_read', view.get('capture'))}
                owner = job.get('owner_pid')
                alive = False
                if job['state'] in {'queued', 'running'} and owner:
                    try:
                        os.kill(owner, 0)
                        alive = True
                    except ProcessLookupError:
                        pass
                if ref in m.pending or alive:
                    return self._preparing(ref, model_ref, view_schema)
                if job['state'] == 'failed' and job.get('expires_at', 0) > time.time():
                    return {**m.job(ref), 'preparation_ref': ref}
            if expected_model_revision is not None or selection_ref is not None:
                raise SourceError('revision_mismatch', 'Use the retained parent_view_ref for an existing baseline')
            if len(m.pending) >= 4:
                raise SourceError('view_budget_exceeded', 'Model preparation queue is full; retry after an active job')
            job = {'job_ref': ref, 'task_type': 'view_preparation', 'state': 'queued', 'stage': 'queued',
                   'owner_pid': os.getpid(), 'created_at': time.time(), 'expires_at': time.time() + m.ttl_seconds,
                   'model_ref': model_ref}
            m._save(path, job)
            m.pending.add(ref)
            m.executor.submit(self._prepare, ref, args, view_schema)
        return self._preparing(ref, model_ref, view_schema)

    @staticmethod
    def _preparing(ref, model_ref, view_schema):
        return {'schema': view_schema, 'state': 'preparing', 'model_ref': model_ref, 'preparation_ref': ref,
                'poll_after_seconds': 2,
                'next_action': {'tool': 'get_network_model_job', 'arguments': {'job_ref': ref}}}

    def _prepare(self, ref, args, view_schema):
        from .model_job_progress import ModelJobProgress
        m = self.models
        path = m.root / (ref + '.job.json')
        progress = ModelJobProgress(m, ref)
        try:
            model = m._extract(args, progress=progress)
            progress('indexing_structure')
            view = self.store.publish(model, model['source_cache']['captured_source_instance'], view_schema=view_schema)
            if time.monotonic() - progress.started > m.timeout:
                raise SourceError('view_budget_exceeded', 'Preparation exceeded configured time budget')
            progress.finish('succeeded', view_ref=view['view_ref'], model_revision=view['model_revision'],
                            default_stream=view.get('default_stream'),
                            last_source_read=model.get('capture'), source_cache=model['source_cache'])
        except Exception as exc:
            progress.finish('failed', failed_stage=progress.stage,
                            error={'reason': getattr(exc, 'reason', 'view_preparation_failed'),
                                   'message': str(exc) if isinstance(exc, (SourceError, ValueError)) else 'Model preparation failed'})
        finally:
            with m.lock:
                m.pending.discard(ref)

    def _calculation(self, model_ref, artifact_ref, expected_model_revision, selection_ref):
        import zipfile
        from .model_element_map import hashlib_file
        if not artifact_ref:
            raise SourceError('artifact_required', 'Calculation representation requires a model artifact')
        manifest = self.models.artifact(artifact_ref)
        baseline = manifest.get('baseline')
        if not baseline or not manifest.get('element_map'):
            raise SourceError('element_map_unavailable', 'Rebuild this artifact with the current gateway')
        if baseline['model_ref'] != model_ref:
            raise SourceError('revision_mismatch', 'Artifact belongs to another registered model')
        if expected_model_revision is not None and expected_model_revision != baseline['model_revision']:
            raise SourceError('revision_mismatch', 'Artifact belongs to another source model revision')
        if selection_ref is not None and selection_ref != baseline['selection_ref']:
            raise SourceError('revision_mismatch', 'Artifact selection differs')
        if not manifest['quality'].get('power_flow_ready'):
            raise SourceError('model_not_calculation_ready', 'This artifact only contains inactive source topology')
        path = self.models.root / (artifact_ref + '.zip')
        if hashlib_file(path) != manifest['sha256']:
            raise SourceError('artifact_integrity_error', 'Artifact bytes do not match their manifest')
        with zipfile.ZipFile(path) as archive:
            for name in ['element-map.json', 'calculation-structure.json']:
                if archive.getinfo(name).file_size > self.models.max_bytes:
                    raise SourceError('view_budget_exceeded', 'Artifact structure exceeds the view budget')
            mapping = json.loads(archive.read('element-map.json'))
            streams = json.loads(archive.read('calculation-structure.json'))
        if mapping['artifact_ref'] != artifact_ref or mapping['model_revision'] != baseline['model_revision']:
            raise SourceError('artifact_integrity_error', 'Element mapping differs from artifact identity')
        derived = {**baseline, 'derivation': {'artifact_ref': artifact_ref, 'artifact_revision': manifest['sha256'],
                   'scenario_revision': mapping['scenario_revision'], 'engine': mapping['engine'],
                   'engine_version': mapping['engine_version'], 'mapping_rule_version': mapping['mapping_rule_version'],
                   'demo_only': manifest['quality'].get('demo_only', False),
                   'operating_scenario_verified': manifest['quality'].get('operating_scenario_verified', False),
                   'quality': manifest['quality']}}
        return self.store.publish_streams(derived, streams, 'calculation_bus_branch', artifact_ref)
