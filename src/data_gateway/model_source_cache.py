"""Frozen model source captures shared by inspections, views and exports."""
from contextlib import contextmanager
import fcntl
import gzip
import json
import os
import time
import uuid

from .electrical_structure import digest, model_baseline
from .measurement import SourceError
from .network_model_source import ModelSource, VERSION
from .regions import resolve_region_scope, default_selection_profile


@contextmanager
def file_lock(path):
    with path.open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


class SourceCaptures:
    def __init__(self, models):
        self.models = models
        self.root = models.root / 'source-captures'
        self.root.mkdir(exist_ok=True, mode=0o700)

    def key(self, args):
        m = self.models
        explicit = isinstance(args['scope_id'], dict)
        scope = ({'scope_id': 'source-grid:' + args['scope_id']['object_id'],
                  'definition_version': 'source-subtree-v1'} if explicit else resolve_region_scope(args['scope_id']))
        source = ModelSource(m.backend, m.rules_path, m.schema, m.max_rows, m.timeout)
        # Sharing across backends is opt-in. A configured dataset is a published,
        # frozen capture, not a claim that two live databases have equal contents.
        identity = ({'dataset': m.cache_dataset_id} if m.cache_dataset_id else
                    {'source': m.backend.source_id, 'driver': m.backend.driver.name,
                     'identity': m.backend.driver.cache_identity()})
        return digest({'format': 1, 'source': identity, 'schema': m.schema, 'scope': scope,
                       'profile': args.get('selection_profile') or ('provincial' if explicit else default_selection_profile(scope['scope_id'])),
                       'boundary': args.get('boundary_policy', 'retain_external_stub'),
                       'rules': source.rules, 'adapter': VERSION, 'row_budget': m.max_rows,
                       'generation': args.get('_capture_generation', m.capture_generation(scope=args['scope_id'])),
                       'station_id': args.get('station_id'), 'min_ac_kv': args.get('min_ac_kv')})

    def get(self, args, progress=None):
        m = self.models
        key = self.key(args)
        path = self.root / (key + '.json.gz')
        if progress:
            progress('waiting_source_cache')
        with file_lock(self.root / (key + '.lock')):
            if path.exists():
                if progress:
                    progress('loading_source_cache')
                try:
                    with gzip.open(path, 'rt', encoding='utf-8') as handle:
                        model = json.load(handle)
                except (OSError, ValueError, EOFError) as exc:
                    raise SourceError('model_cache_corrupt', 'Frozen source capture is unreadable; explicitly refresh it') from exc
                path.touch()
                model['source_cache']['hit'] = True
                return model
            if progress:
                progress('extracting_source')
            source = ModelSource(m.backend, m.rules_path, m.schema, m.max_rows, m.timeout, progress=progress)
            model = source.extract(args['scope_id'], args.get('selection_profile'),
                                   args.get('boundary_policy', 'retain_external_stub'),
                                   min_ac_kv=args.get('min_ac_kv'), station_id=args.get('station_id'))
            if progress:
                progress('freezing_source')
            model['baseline'] = model_baseline(model, m.backend.source_id)
            model['source_cache'] = {'hit': False, 'capture_ref': key, 'dataset_id': m.cache_dataset_id or m.backend.source_id,
                                     'captured_backend': m.backend.driver.name, 'captured_source_instance': m.backend.source_id,
                                     'captured_at': model['capture']['read_completed_at'],
                                     'policy': 'frozen_until_explicit_refresh' if m.cache_dataset_id else 'source_identity_or_explicit_refresh',
                                     'live_source_checked': False, 'source_transaction_consistency_verified': False}
            temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
            try:
                with gzip.open(temporary, 'wt', encoding='utf-8', compresslevel=1) as handle:
                    json.dump(model, handle, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
                size = temporary.stat().st_size
                if size > m.source_cache_max_bytes:
                    raise SourceError('model_cache_capacity', 'Source capture exceeds configured source cache capacity')
                with file_lock(self.root / 'eviction.lock'):
                    files = sorted(self.root.glob('*.json.gz'), key=lambda item: item.stat().st_mtime)
                    total = sum(item.stat().st_size for item in files)
                    if total + size > m.source_cache_max_bytes:
                        raise SourceError('model_cache_capacity', 'Frozen captures occupy source capacity; increase capacity rather than silently replacing a published baseline')
                    os.chmod(temporary, 0o600)
                    temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
            return model
