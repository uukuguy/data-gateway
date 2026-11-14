"""Pure, bounded query planning and coverage accounting; never contacts a source."""
from copy import deepcopy
from datetime import datetime


def plan(queries, budget):
    if not isinstance(queries, list) or not queries or not isinstance(budget, dict):
        raise ValueError('nonempty queries and budget required')
    limits = {'max_queries': 128, 'max_requests': 128, 'max_estimated_samples': 50000}
    for key in limits:
        value = budget.get(key, limits[key])
        if type(value) is not int or value < 1 or value > limits[key]:
            raise ValueError('invalid budget: ' + key)
        limits[key] = value
    if len(queries) > limits['max_queries']:
        raise ValueError('query budget exceeded')
    seen, plan_ids, fingerprints, requests, known, unknown = set(), set(), set(), 0, 0, False
    if not isinstance(budget.get('unrequested', []), list): raise ValueError('unrequested must be a list')
    for q in queries:
        ref = q.get('query_ref'); fingerprint = q.get('metadata', {}).get('source_fingerprint')
        if not isinstance(ref, str) or not ref or ref in seen or not fingerprint:
            raise ValueError('unique query_ref and source fingerprint required')
        identity = q.get('plan_id')
        if not isinstance(identity, str) or not identity or identity in plan_ids:
            raise ValueError('unique plan_id required')
        plan_ids.add(identity); seen.add(ref); fingerprints.add(fingerprint)
        chunks = q.get('total_chunks'); estimate = q.get('estimated_source_samples')
        if type(chunks) is not int or chunks < 1:
            raise ValueError('invalid chunk count')
        requests += chunks
        if estimate is None: unknown = True
        elif type(estimate) is not int or estimate < 0: raise ValueError('invalid sample estimate')
        else: known += estimate
    if len(fingerprints) != 1: raise ValueError('source fingerprint mismatch')
    if requests > limits['max_requests'] or known > limits['max_estimated_samples']:
        raise ValueError('exploration budget exceeded')
    return {'queries':deepcopy(queries), 'budget':limits, 'max_requests_planned':requests,
            'estimated_samples':None if unknown else known, 'known_estimated_samples':known,
            'estimate_complete':not unknown, 'request_budget_scope':'measurement_chunk_calls_only',
            'discovery_requests':'additional per fetch page; not included', 'total_http_requests':None,
            'source_scan_work':None, 'source_fingerprint':next(iter(fingerprints)),
            'unrequested':deepcopy(budget.get('unrequested', []))}


def _expected(query):
    req=query.get('request', {})
    if 'Calculate' in query.get('service', '') or req.get('interval') in (None, 101): return None
    try:
        start=datetime.fromisoformat(req['startTime'].replace('Z','+00:00'))
        end=datetime.fromisoformat(req['endTime'].replace('Z','+00:00'))
        step=req['timeSpace']*60; span=(end-start).total_seconds()
        if start.tzinfo is None or end.tzinfo is None or step <= 0 or span < 0 or span % step: return None
        return int(span/step)*len(req['ids'])
    except (KeyError, TypeError, ValueError, OverflowError): return None


def coverage(plan_data, datasets):
    queries=plan_data['queries']; fingerprint=plan_data['source_fingerprint']
    refs={q['query_ref'] for q in queries}; grouped={ref:[] for ref in refs}
    for d in datasets:
        m=d.get('metadata', {}); ref=m.get('query_ref')
        if ref not in refs or m.get('source_fingerprint') != fingerprint:
            raise ValueError('dataset query or source mismatch')
        grouped[ref].append(d)
    results=[]
    for q in queries:
        candidates=grouped[q['query_ref']]
        item={'query_ref':q['query_ref'], 'requested':len(q.get('request', {}).get('ids', [])),
              'observed':0,'valid':None,'expected':_expected(q),'freshness':'unknown',
              'status':'unrequested','complete':False,'failed_chunks':[], 'next_offset':None,
              'selection_policy':'caller supplies exactly one cumulative branch per query',
              'snapshot_consistency':'separate source requests; no transaction snapshot guarantee',
              'candidate_count':len(candidates)}
        if candidates:
            if len(candidates) != 1: raise ValueError('Select one cumulative dataset branch per query')
            d=candidates[0]
            m=d['metadata']; rows=d.get('rows', [])
            item.update(observed=len(rows),valid=None,
                        failed_chunks=deepcopy(m.get('failed_chunks', [])),next_offset=m.get('next_offset'),
                        complete=bool(m.get('complete')),dataset_ref=d.get('dataset_ref'))
            if m.get('series_kind') != 'source_features':
                from .analytics import _clean, _time
                # Same conflict resolution as analysis; canonical timestamps deduplicate zones.
                clean = _clean(d)
                valid = [r for r in clean if r.get('valid') is True and r.get('value') is not None]
                item.update(valid=len(valid), distinct_samples=len(clean), observed=len(rows),
                            valid_scope='distinct conflict-free observed samples')
                if item['expected'] is not None:
                    req=q['request']; start=_time(req['startTime']); end=_time(req['endTime'])
                    step=req['timeSpace']*60; objects={o['sgDevId'] for o in req['ids']}
                    covered=sum(r['object_id'] in objects and start <= _time(r['time']) < end
                                and (_time(r['time'])-start).total_seconds() % step == 0 for r in valid)
                    item.update(on_grid_valid=covered, coverage=covered/item['expected'] if item['expected'] else None)
            item['status']='failed' if item['failed_chunks'] else 'completed' if item['complete'] else 'partial'
        results.append(item)
    return {'queries':results,'unrequested':deepcopy(plan_data.get('unrequested', [])),
            'source_fingerprint':fingerprint,'freshness':'unknown'}
