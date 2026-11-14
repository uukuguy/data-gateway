"""Instance-owned preprocessing jobs shared by startup and workbench operations."""
from copy import copy
import fcntl
import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from .database.aggregate_cache import TableAggregateCache, _identity, _fresh, _expires_at, attempt_cache, table_build_budget, source_update_info, refresh_expired


def now():
    return datetime.now(timezone.utc).isoformat()


class AggregateManagement:
    def __init__(self, gateway):
        self.gateway = gateway
        settings = gateway.catalog.settings
        self.path = ((gateway.catalog.root / settings.limits.cache_path).resolve().with_name('table-aggregates.sqlite3')
                     if settings.data_backend == 'database' and settings.limits.cache_path else None)
        self._lock = threading.Lock()
        self._job = {'state': 'idle', 'tables': {}}

    def status(self):
        if self.path is None:
            return {'configured': False, 'tables': [], 'job': {'state': 'idle'}}
        backend = self.gateway.data_sources.primary()
        cache = TableAggregateCache(self.path)
        attempts = attempt_cache(self.path)
        rows = []
        for table in backend._catalog():
            key = _identity(backend, table)
            profile = cache.read(key)
            attempt = attempts.read(key)
            budget_info = {'estimated_rows': table.row_count, 'budget_seconds': table_build_budget(table, attempt), 'elapsed_seconds': attempt.get('elapsed_seconds') if attempt else None}
            if profile:
                rows.append({**budget_info, **source_update_info(profile), 'table_ref': table.key, 'state': 'ready' if _fresh(profile) else 'expired',
                             'built_at': profile['built_at'], 'expires_at': _expires_at(profile),
                             'marker_checked_at': profile.get('marker_checked_at'),
                             'check_columns': list((profile.get('change_markers') or {}).keys()),
                             'retry_after': attempt.get('retry_after') if attempt and attempt.get('state') in {'building','failed'} else None,
                             'supports_record_reads': False, 'record_read_verified': False,
                             'cache_kind': 'whole_table_and_months' if profile.get('months', {}).get('column') else 'whole_table_only',
                             'row_count': profile['row_count'], 'months': len(profile.get('months', {}).get('buckets', []))})
            elif attempt and attempt.get('state') in {'building', 'failed'}:
                rows.append({**budget_info,'table_ref':table.key,'state':'cooldown','error':'上次构建失败或中断，等待手动或到期重试','retry_after':attempt['retry_after'],'started_at':attempt['built_at']})
        with self._lock:
            job = json.loads(json.dumps(self._job))
        known = {row['table_ref']: row for row in rows}
        for name, item in job.get('tables', {}).items():
            if name not in known:
                rows.append({'table_ref': name, **item})
            elif item['state'] in {'checking', 'building', 'failed', 'unverifiable', 'cooldown'}:
                known[name].update(item)
        return {'configured': True, 'backend': backend.driver.name, 'tables': rows, 'job': job,
                'policy': {'marker_check_seconds': 60, 'max_age_seconds': 86400, 'build_budget': {'minimum_seconds':60, 'unknown_rows_seconds':300, 'maximum_seconds':1800, 'scale':'60 + ceil(max(0, estimated_rows-100000)/1000000)*10; at least 1.5 times previous cost'}, 'failed_retry_seconds': 86400,
                           'description': '有索引的创建/修改时间变化会触发重建；每24小时兜底核对时间戳，未变化保留缓存，变化才重建。无时间戳则提示无法判断，不自动全量重建。结果不是实时事务快照。'}}

    def start(self, force=False, table_ref=None):
        if self.path is None:
            raise ValueError('当前实例未配置预处理缓存')
        backend = self.gateway.data_sources.primary()
        if table_ref:
            backend._table(table_ref)
        with self._lock:
            if self._job['state'] == 'running':
                return {'accepted': False, 'state': 'running'}
            self._job = {'state': 'running', 'started_at': now(), 'force': force, 'tables': dict(self._job.get('tables', {}))}
        threading.Thread(target=self._run, args=(backend, force, table_ref), daemon=True, name='aggregate-preprocessing').start()
        return {'accepted': True, 'state': 'running'}

    def _progress(self, table, state, error):
        with self._lock:
            self._job['current_table'] = table
            self._job['phase'] = state
            prior = self._job['tables'].get(table, {})
            changed_at = prior.get('started_at') if prior.get('state') == state else now()
            self._job['tables'][table] = {'state': state, 'error': error, 'started_at': changed_at}

    def _run(self, backend, force, table_ref):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if backend.driver.name == 'dameng':
            backend = copy(backend)
            backend.driver = copy(backend.driver)
            backend.driver.timeout = 1800
        try:
            with self.path.with_suffix('.lock').open('a') as guard:
                try:
                    fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    with self._lock:
                        self._job.update(state='busy', finished_at=now())
                    return
                result = refresh_expired(backend, self.path, force=force, table_ref=table_ref, progress=self._progress)
            with self._lock:
                self._job.update(state='partial' if result.get('failed') else 'succeeded', result=result, finished_at=now())
        except Exception as exc:
            with self._lock:
                self._job.update(state='failed', error=type(exc).__name__, finished_at=now())


def controller(gateway):
    if hasattr(gateway, 'resource'):
        return gateway.resource('aggregate-management', lambda: AggregateManagement(gateway))
    if not hasattr(gateway, '_aggregate_management'):
        gateway._aggregate_management = AggregateManagement(gateway)
    return gateway._aggregate_management
