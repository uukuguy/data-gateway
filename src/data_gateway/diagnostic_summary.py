"""Summarize observed gateway spans; never infer a complete frontend timeline."""
import math


def _milliseconds(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0 else 0


def summarize(rows, *, limit_reached=False):
    spans = {}
    for row in rows:
        if not isinstance(row, dict) or not row.get('request_id'):
            continue
        key = (row['request_id'], row.get('span_id', row['request_id']))
        spans.setdefault(key, {}).update(row)
    requests = {}
    for (request_id, _), row in spans.items():
        requests.setdefault(request_id, []).append(row)
    calls = []
    orphan_requests = 0
    for request_id, items in requests.items():
        roots = [r for r in items if not r.get('stage')]
        root = roots[0] if roots else {}
        if not roots:
            orphan_requests += 1
        budgets = [r for r in items if r.get('stage') == 'execution.budget']
        errors = sorted({r['error_code'] for r in items if isinstance(r.get('error_code'), str)})
        calls.append({
            'request_id': request_id, 'tool': root.get('tool'),
            'run_id': root.get('run_id'), 'root_observed': bool(roots),
            'status': root.get('status') if root.get('event') == 'finished' else 'incomplete',
            'elapsed_ms': _milliseconds(root.get('elapsed_ms')) if root.get('event') == 'finished' else None,
            'queue_wait_ms': round(sum(_milliseconds(r.get('queue_wait_ms')) for r in budgets), 3),
            'budget_observed': bool(budgets),
            'database_read_observed': any(r.get('stage') == 'database.read' for r in items),
            'database_read_ms': round(sum(_milliseconds(r.get('elapsed_ms')) for r in items if r.get('stage') == 'database.read'), 3),
            'error_codes': errors,
            'cancelled': 'request_cancelled' in errors or any(r.get('status') == 'cancelled' for r in items),
            'providers': sorted({r['provider_id'] for r in items if isinstance(r.get('provider_id'), str)}),
            'stages': [{k:r.get(k) for k in ('span_id','parent_span_id','stage','status','elapsed_ms','provider_id','operation','operation_revision','native_tool','schema_fingerprint','error_code','worker_started')}
                       for r in items if r.get('stage')][:50],
            'stage_list_limited': sum(bool(r.get('stage')) for r in items) > 50,
            'unfinished_spans': sum(r.get('event') != 'finished' for r in items),
        })
    return {
        'scope': 'gateway_observed_calls_only',
        'observed_requests': len(calls),
        'tool_calls': sum(c['root_observed'] for c in calls),
        'orphan_requests': orphan_requests,
        'incomplete_calls': sum(c['root_observed'] and c['status'] == 'incomplete' for c in calls),
        'timeout_calls': sum('query_timeout' in c['error_codes'] for c in calls),
        'cancelled_calls': sum(c['cancelled'] for c in calls),
        'observation_incomplete': bool(limit_reached or orphan_requests or any(c['unfinished_spans'] for c in calls)),
        'calls': calls[-200:],
        'call_list_limited': len(calls) > 200,
        'slowest_calls': sorted(calls, key=lambda c: c['elapsed_ms'] if c['elapsed_ms'] is not None else -1, reverse=True)[:10],
        'timing_semantics': 'Tool elapsed includes nested stages; do not add stage durations or concurrent calls to infer task wall time. Missing timing is not evidence of zero cost.',
        'coverage': 'Only retained gateway events are visible; frontend, upstream services and rotated-out events may be absent.',
    }
