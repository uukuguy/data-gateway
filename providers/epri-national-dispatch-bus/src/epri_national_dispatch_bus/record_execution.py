"""Semantic SQL budgets and bounded background execution for persisted record jobs."""
import contextvars
import math
import re
import threading

DEFAULTS = {
    'metadata': (10, 60), 'model_detail': (30, 300),
    'history_detail': (60, 900), 'aggregate': (60, 900),
    'historical_aggregate': (120, 3600),
}
MAX_SOURCE_SECONDS = 120


def execution_policy(config, table, aggregate):
    history = bool(re.search(r'_(?:19|20)\d{2}$', table) or '_MON_' in table)
    if table.startswith('SG_META_') or table == 'SG_SYS_MEAS_B':
        kind = 'metadata'
    elif aggregate:
        kind = 'historical_aggregate' if history else 'aggregate'
    else:
        kind = 'history_detail' if history else 'model_detail'
    seconds, total = DEFAULTS[kind]
    configured = config.get('query_policy', {})
    if not isinstance(configured, dict) or set(configured) - set(DEFAULTS):
        raise ValueError('Unknown query policy class')
    override = configured.get(kind, {})
    if not isinstance(override, dict) or set(override) - {'source_timeout_seconds', 'max_total_source_seconds'}:
        raise ValueError('Invalid query policy fields')
    seconds = override.get('source_timeout_seconds', seconds)
    total = override.get('max_total_source_seconds', total)
    for value, maximum in [(seconds, MAX_SOURCE_SECONDS), (total, 7200)]:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 < value <= maximum:
            raise ValueError('Query budget outside supported bounds')
    if total < seconds:
        raise ValueError('Total source budget must cover one call')
    return {'version': 1, 'query_class': kind, 'source_timeout_seconds': seconds,
            'max_total_source_seconds': total,
            'recommended_execution': 'background' if seconds > 30 else 'foreground',
            'budget_scope': 'source execution for this job; excludes definition lookup and idle time'}


def start_background(bus, job_id, retry_failed):
    state = bus.status(job_id)
    with bus._record_workers_lock:
        existing = bus._record_workers.get(job_id)
        if existing and existing.is_alive():
            return bus.status(job_id)
        if state['state'] in {'succeeded', 'cancelled', 'budget_exhausted'} or (state['state'] == 'failed' and not retry_failed):
            return state
        if sum(thread.is_alive() for thread in bus._record_workers.values()) >= 4:
            raise ValueError('Four structured background jobs already active')
        context = contextvars.copy_context()

        def worker():
            from .operations import SOURCE_CALLS
            token = SOURCE_CALLS.set(None)
            retry = retry_failed
            try:
                while True:
                    policy = bus.status(job_id)['execution_policy']
                    result = bus._advance_records(job_id, max_pages=1, retry_failed=retry,
                                                  slot_seconds=policy['source_timeout_seconds'] + 2)
                    retry = False
                    if result['state'] != 'paused' or result.get('replan_required'):
                        break
            finally:
                SOURCE_CALLS.reset(token)
                with bus._record_workers_lock:
                    bus._record_workers.pop(job_id, None)

        thread = threading.Thread(target=lambda: context.run(worker), name='national-query-' + job_id[:8], daemon=True)
        bus._record_workers[job_id] = thread
        thread.start()
        return bus.status(job_id)


def recover_interrupted(bus):
    """Hold abandoned in-flight calls; a live process owns its per-job lock."""
    import fcntl
    import json
    with bus.db() as db:
        jobs = [row[0] for row in db.execute("SELECT id FROM jobs WHERE state='running'")]
    for job in jobs:
        if not re.fullmatch('[0-9a-f]{32}', job):
            continue
        with (bus.root / (job + '.lock')).open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            error = {'reason': 'process_interrupted_outcome_unknown', 'source_code': None,
                     'explicit_retry_required': True, 'remote_cancellation_confirmed': False}
            with bus.db() as db:
                row=db.execute("SELECT plan FROM jobs WHERE id=? AND state='running'",(job,)).fetchone()
                if row is not None:
                    plan=json.loads(row[0])
                    policy=plan.get('execution_policy') or execution_policy(bus.config,plan['table'],plan['aggregate'])
                    db.execute("UPDATE jobs SET state='failed',error=?,elapsed_source_seconds=elapsed_source_seconds+? WHERE id=? AND state='running'", (json.dumps(error),policy['source_timeout_seconds'],job))


def read_page(bus, plan, row, timeout, policy, job):
    from .operations import DOMAINS
    from .source import ModelReader, query_sql
    from data_gateway.diagnostics import capture_caller, use_trace, span
    trace, sink = capture_caller()
    trace.update(job_id=job, page_index=row['page'], query_class=policy['query_class'])
    with use_trace(trace, sink), span('national.query.page'):
        if plan['mode'] == 'native':
            return ModelReader(bus.call).query(DOMAINS[plan['domain']], plan['table'], plan['columns'],
                filters={f['field']: f['value'] for f in plan['filters']}, page_index=row['page'],
                page_size=plan['page_size'], timeout_seconds=timeout, query_class=policy['query_class'])
        sql, page_index = plan['sql'], row['page']
        if plan.get('partition_sql'):
            sql = plan['partition_sql'][plan['partition_index']]
            page_index -= plan['partition_start_page'] - 1
        return query_sql(bus.call, plan['table'], plan['columns'], sql, page_index=page_index,
                         page_size=plan['page_size'], timeout_seconds=timeout, query_class=policy['query_class'])


def row_identity_strategy(plan):
    if plan['aggregate']:
        return 'aggregate_group'
    if plan.get('domain') and plan['table'].endswith('_B') and 'ID' in plan['columns']:
        return 'object_id'
    return 'page_position'


class QueryPlanError(ValueError):
    def __init__(self,reason,**details):
        super().__init__(reason)
        self.reason=reason
        self.public_details=details


def identity_gaps(plan):
    return [] if row_identity_strategy(plan)!='page_position' else [{
        'reason':'row_identity_unverified',
        'message':'已保留源端每条返回行，不把对象ID当唯一观测键；跨页稳定性和事务快照未确认，不代表源不可用。'}]
