"""Bounded, payload-free views of local gateway diagnostic events."""
from collections import deque
import json
from pathlib import Path
from .diagnostic_summary import summarize

_FIELDS = {'client_call_id','task_id','run_id','request_id','span_id','parent_span_id','trace_id','chain_scope',
           'tool','stage','event','at','status','error_code','elapsed_ms','queue_wait_ms',
           'native_tool','schema_fingerprint','operation_revision','worker_started','budget_ms','remaining_budget_ms','cancellation_requested','provider_id','operation','channel'}


def read_diagnostics(path, task_id=None, run_id=None, *, max_events=10000, max_file_bytes=4_000_000):
    path = Path(path)
    files = [path.with_name(path.name+'.'+str(n)) for n in range(5,0,-1)] + [path]
    events = deque(maxlen=max_events)
    limited = False
    found = False
    malformed = 0
    for file in files:
        if file.is_symlink() or not file.is_file():
            continue
        found = True
        with file.open('rb') as handle:
            size = file.stat().st_size
            if size > max_file_bytes:
                limited = True
                handle.seek(size-max_file_bytes)
            data = handle.read(min(size, max_file_bytes))
            if size > max_file_bytes:
                data = data.partition(b'\n')[2]  # discard a possibly partial first record
            for line in data.splitlines():
                try:
                    row = json.loads(line)
                except (ValueError, UnicodeError):
                    malformed += 1
                    continue
                if not isinstance(row,dict) or not isinstance(row.get('request_id'),str):
                    malformed += 1
                    continue
                for key in ('task_id','run_id','at'):
                    if key in row and not isinstance(row[key], str):
                        row.pop(key)
                if len(events) == max_events:
                    limited = True
                events.append({k:v for k,v in row.items() if k in _FIELDS and isinstance(v,(str,int,float,bool,type(None)))})
    recent = {}
    uncorrelated = set()
    for row in events:
        if not row.get('task_id'):
            uncorrelated.add(row['request_id'])
            continue
        key = (row['task_id'],row.get('run_id'))
        entry = recent.setdefault(key, {'task_id':key[0], 'run_id':key[1], 'last_observed_at':None, 'requests':set()})
        entry['requests'].add(row['request_id'])
        entry['last_observed_at'] = row.get('at') or entry['last_observed_at']
    tasks = [{**{k:v for k,v in r.items() if k != 'requests'}, 'observed_requests':len(r['requests'])} for r in recent.values()]
    tasks.sort(key=lambda r:r['last_observed_at'] or '', reverse=True)
    selected = [r for r in events if r.get('task_id')==task_id and (run_id is None or r.get('run_id')==run_id)] if task_id else []
    return {'status':'available' if found else 'not_observed', 'scope':'local_gateway_retained_events_only',
            'recent_tasks':tasks[:50], 'task_list_limited':len(tasks)>50,
            'uncorrelated_requests':len(uncorrelated), 'retention_limited':limited,
            'malformed_events':malformed, 'task_id':task_id, 'run_id':run_id,
            'summary':summarize(selected,limit_reached=limited or bool(malformed)) if task_id else None}


def read_request_stages(path, request_id):
    """Project only phases belonging to an authorized, gateway-generated request ID."""
    import math
    from .diagnostics import identifier

    path = Path(path)
    files = [path.with_name(path.name + "." + str(n)) for n in range(5, 0, -1)] + [path]
    stages, truncated, seen = {}, False, False
    try:
        for file in files:
            if file.is_symlink() or not file.is_file():
                continue
            with file.open("rb") as handle:
                size = file.stat().st_size
                if size > 4_000_000:
                    truncated = True
                    handle.seek(size - 4_000_000)
                content = handle.read(4_000_000)
                if size > 4_000_000:
                    content = content.partition(b"\n")[2]
            for line in content.splitlines():
                try:
                    row = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(row, dict) or row.get("request_id") != request_id:
                    continue
                seen = True
                span = row.get("span_id")
                if not identifier(span) or not identifier(row.get("stage")):
                    continue
                if span not in stages and len(stages) >= 50:
                    truncated = True
                    continue
                phase = stages.setdefault(span, {"stage": row["stage"], "status": "unknown", "elapsed_ms": None})
                if row.get("event") == "finished":
                    status, elapsed = row.get("status"), row.get("elapsed_ms")
                    phase.update(status=status if status in ("ok", "partial", "unavailable", "error", "failed", "cancelled") else "unknown",
                                 elapsed_ms=elapsed if type(elapsed) in (int, float) and 0 <= elapsed < math.inf else None)
    except OSError:
        return {"phases": [], "phase_read_status": "unavailable", "truncated": True}
    return {"phases": list(stages.values()), "phase_read_status": "retained" if seen else "not_observed",
            "truncated": truncated}
