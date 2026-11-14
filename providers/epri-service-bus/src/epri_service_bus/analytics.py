"""Bounded deterministic analytics over timezone-aware samples.

All operations reject unspecified options. Times and event endpoints are UTC;
request windows are [start_time, end_time), event endpoints are inclusive samples.
Operations: summarize, align, compare, quality take no options. detect_events takes
 type (threshold/change/deviation/flatline/missing), min_points and threshold
(except missing); threshold is >=, change and deviation use absolute >=, flatline
uses absolute <=, deviation is relative to the object mean. For change and
flatline min_points counts matching consecutive differences (not sample count).
Runs require adjacent
step-aligned samples; missing requires a bounded known grid. find_similar takes
window_points, mode (absolute/shape, default absolute), top_k (1..100); distance
is RMS, shape uses population z-scores (constant windows normalize to zero).
decompose takes parent, children, additive=True, disjoint=True and nonempty
relationship_evidence; first input is target and second is baseline. select takes
filters [{field,op,value}], sort, descending and top_k. extract_windows takes
before_seconds and after_seconds; object-only selections extract all its samples.
Inputs are bounded to 50,000 rows; similarity and window extraction are bounded
to 2,000,000 work units. Align requires identical windows and step.
"""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import datetime, timezone, timedelta
import math
import operator

MAX_ROWS = 50000

def _time(s):
    t = datetime.fromisoformat(s.replace('Z', '+00:00'))
    if t.tzinfo is None: raise ValueError('timezone required')
    return t.astimezone(timezone.utc)

def _clean(d, gaps=None):
    groups = defaultdict(list)
    for row in d.get('rows', []):
        groups[(row['object_id'], _time(row['time']))].append(row)
    result = []
    for (_, t), rows in groups.items():
        pairs = {(r.get('value'), r.get('valid', False)) for r in rows}
        if len(pairs) != 1:
            if gaps is not None: gaps.append({'type': 'duplicate_conflict', 'object_id': rows[0]['object_id'], 'time': t.isoformat()})
            result.append({'object_id': rows[0]['object_id'], 'time': t.isoformat(), 'value': None, 'valid': False})
            continue
        r = dict(rows[0]); r['time'] = t.isoformat()
        v = r.get('value')
        if r.get('valid') and v is not None and (not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v)): raise ValueError('invalid value')
        result.append(r)
    return sorted(result, key=lambda r: (r['object_id'], r['time']))

def _stats(rows, objects=()):
    by = defaultdict(list)
    for obj in objects: by[obj]
    for r in rows:
        by[r['object_id']]
        if r.get('valid') and r.get('value') is not None: by[r['object_id']].append(r)
    out = []
    for k, rr in sorted(by.items()):
        values = [r['value'] for r in rr]
        lo = min(values) if values else None; hi = max(values) if values else None
        out.append({'object_id': k, 'count': len(values), 'mean': sum(values)/len(values) if values else None, 'min': lo, 'max': hi, 'min_time': next((r['time'] for r in rr if r['value'] == lo), None), 'max_time': next((r['time'] for r in rr if r['value'] == hi), None)})
    return out

def _objects(meta):
    return set(meta.get('requested_objects', [])) | set(meta.get('empty_objects', []))

def _grid(meta):
    step = meta.get('step_seconds'); start = meta.get('start_time'); end = meta.get('end_time')
    if not isinstance(step, (int, float)) or isinstance(step, bool) or not math.isfinite(step) or step <= 0 or not start or not end: return None
    start, end = _time(start), _time(end); span = (end-start).total_seconds()
    if span < 0 or span % step: return None
    count = int(span/step)
    if count > MAX_ROWS: raise ValueError('grid limit exceeded')
    return [(start + timedelta(seconds=i*step)).isoformat() for i in range(count)]

def run(operation, datasets, options):
    if sum(len(d.get('rows', [])) for d in datasets) > MAX_ROWS: raise ValueError('row limit exceeded')
    if not datasets: raise ValueError('dataset required')
    allowed = {'overview': {'bucket_seconds'}, 'profile_patterns': {'window_points','stride','mode','max_candidates','max_work','radius','max_representatives'}, 'summarize': set(), 'align': set(), 'compare': set(), 'quality': set(), 'detect_events': {'type','threshold','min_points'}, 'find_similar': {'window_points','mode','top_k'}, 'decompose': {'parent','children','additive','disjoint','relationship_evidence'}, 'select': {'filters','sort','descending','top_k'}, 'extract_windows': {'before_seconds','after_seconds'}}
    if operation not in allowed or set(options) - allowed[operation]: raise ValueError('unsupported operation or options')
    meta = dict(datasets[0].get('metadata', {})); meta['gaps'] = [g for d in datasets for g in d.get('metadata', {}).get('gaps', [])]
    if operation not in ('select', 'quality') and any(d.get('metadata', {}).get('series_kind') == 'source_features' for d in (datasets[:1] if operation == 'extract_windows' else datasets)): raise ValueError('series required')
    if len(datasets) > 1 and operation not in ('select', 'extract_windows'):
        for d in datasets[1:]:
            m = d.get('metadata', {})
            for k in ('source_fingerprint','measurement_id','unit','data_type','source_id','step_seconds'):
                if meta.get(k) != m.get(k): raise ValueError('incomparable datasets')
            if not meta.get('source_fingerprint') or not meta.get('measurement_id'): raise ValueError('identity required')
    if operation == 'select' or (operation == 'quality' and meta.get('series_kind') == 'source_features'):
        rows = [d.get('rows', []) for d in datasets]
    elif operation == 'extract_windows' and len(datasets) == 2:
        rows = [_clean(datasets[0], meta['gaps']), datasets[1].get('rows', [])]
    else:
        rows = [_clean(d, meta['gaps']) for d in datasets]
    meta['complete'] = all(d.get('metadata', {}).get('complete') is True for d in datasets)
    if len(datasets) > 1:
        meta['input_windows'] = [{'start_time': d.get('metadata', {}).get('start_time'), 'end_time': d.get('metadata', {}).get('end_time'), 'complete': d.get('metadata', {}).get('complete')} for d in datasets]
    meta['conflict_count'] = sum(1 for g in meta['gaps'] if isinstance(g, dict) and g.get('type') == 'duplicate_conflict')
    out = []
    kind = 'analysis'
    if operation == 'overview':
        bucket = options.get('bucket_seconds'); start = meta.get('start_time'); end = meta.get('end_time')
        if type(bucket) is not int or bucket < 1 or not start or not end: raise ValueError('positive integer bucket and bounded window required')
        start, end = _time(start), _time(end); span = (end-start).total_seconds()
        if span <= 0: raise ValueError('invalid window')
        objects = _objects(meta) | {r['object_id'] for r in rows[0]}; count = math.ceil(span/bucket)
        if count * len(objects) > MAX_ROWS or count * len(objects) + len(rows[0]) > 2000000: raise ValueError('overview budget exceeded')
        groups = defaultdict(list)
        for r in rows[0]:
            offset = (_time(r['time'])-start).total_seconds()
            if 0 <= offset < span: groups[(r['object_id'],int(offset//bucket))].append(r)
            else: meta['gaps'].append({'type':'outside_window','object_id':r['object_id'],'time':r['time']})
        grid = _grid(meta); step = meta.get('step_seconds')
        for obj in sorted(objects):
            for i in range(count):
                lo = i*bucket; hi = min((i+1)*bucket,span); points = groups[(obj,i)]; valid = [r for r in points if r.get('valid') and r.get('value') is not None]; vals = [r['value'] for r in valid]
                expected = max(0, min(len(grid), math.ceil(hi/step))-math.ceil(lo/step)) if grid is not None else None
                peak = max(vals) if vals else None
                on_grid = sum(1 for r in valid if grid is not None and (_time(r['time'])-start).total_seconds() % step == 0)
                offgrid = sum(1 for r in points if grid is not None and (_time(r['time'])-start).total_seconds() % step != 0)
                if offgrid: meta['gaps'].append({'type':'offgrid_samples','object_id':obj,'bucket_start':(start+timedelta(seconds=lo)).isoformat(),'count':offgrid})
                out.append({'object_id':obj,'start_time':(start+timedelta(seconds=lo)).isoformat(),'end_time':(start+timedelta(seconds=hi)).isoformat(),'count':len(vals),'sum':sum(vals) if vals else None,'mean':sum(vals)/len(vals) if vals else None,'min':min(vals) if vals else None,'max':peak,'peak_time':next((r['time'] for r in valid if r['value']==peak),None),'expected':expected,'on_grid_valid':on_grid if grid is not None else None,'offgrid_count':offgrid if grid is not None else None})
        meta['algorithm'] = 'fixed_half_open_buckets'; meta['budget'] = {'bucket_seconds':bucket,'max_output':MAX_ROWS}
    elif operation == 'profile_patterns':
        n=options.get('window_points'); stride=options.get('stride'); mode=options.get('mode'); limit=options.get('max_candidates'); work_limit=options.get('max_work'); radius=options.get('radius'); representatives=options.get('max_representatives')
        if type(n) is not int or n < 2 or type(stride) is not int or stride < 1 or mode not in ('absolute','shape') or type(limit) is not int or not 1 <= limit <= 256 or type(work_limit) is not int or not 1 <= work_limit <= 2000000 or type(representatives) is not int or not 1 <= representatives <= 20 or isinstance(radius,bool) or not isinstance(radius,(int,float)) or not math.isfinite(radius) or radius < 0: raise ValueError('invalid profile options')
        step=meta.get('step_seconds')
        if not isinstance(step,(int,float)) or isinstance(step,bool) or not math.isfinite(step) or step <= 0: raise ValueError('known step required')
        groups=defaultdict(list)
        for r in rows[0]: groups[r['object_id']].append(r)
        total=sum(max(0,(len(rr)-n)//stride+1) for rr in groups.values()); evaluated=0; work=0; candidates=[]; stop=None
        for obj,rr in sorted(groups.items()):
            for i in range(0,max(0,len(rr)-n+1),stride):
                if evaluated >= limit or work+n > work_limit: stop='candidate_limit' if evaluated >= limit else 'work_limit'; break
                evaluated += 1; work += n; w=rr[i:i+n]
                if any(not r.get('valid') or r.get('value') is None for r in w) or any((_time(w[j]['time'])-_time(w[j-1]['time'])).total_seconds()!=step for j in range(1,n)): continue
                values=[r['value'] for r in w]
                if mode=='shape':
                    avg=sum(values)/n; scale=math.sqrt(sum((v-avg)**2 for v in values)/n); values=[(v-avg)/scale if scale else 0 for v in values]
                candidates.append((obj,w[0]['time'],w[-1]['time'],values))
            if stop: break
        assigned=set()
        for i, candidate in enumerate(candidates):
            if i in assigned: continue
            if len(out)>=representatives: stop=stop or 'representative_limit'; break
            members=[]; comparison_complete=True
            for j in range(i+1,len(candidates)):
                if j in assigned: continue
                if work+n > work_limit: stop='work_limit'; comparison_complete=False; break
                work+=n; other=candidates[j]
                if candidate[0]==other[0] and candidate[1]<=other[2] and other[1]<=candidate[2]: continue
                distance=math.sqrt(sum((x-y)**2 for x,y in zip(candidate[3],other[3]))/n)
                if distance <= radius:
                    overlap = False
                    for member in members:
                        if work + 1 > work_limit: stop='work_limit'; comparison_complete=False; break
                        work += 1
                        if member['object_id'] == other[0] and member['start_time'] <= other[2] and other[1] <= member['end_time']:
                            overlap = True; break
                    if not comparison_complete: break
                    if not overlap: assigned.add(j); members.append({'object_id':other[0],'start_time':other[1],'end_time':other[2],'distance':distance})
            out.append({'object_id':candidate[0],'start_time':candidate[1],'end_time':candidate[2],'support_count':1+len(members),'support_status':'exhaustive_evaluated_scope' if comparison_complete and evaluated == total else 'lower_bound','rare':(not members if comparison_complete and evaluated == total else None),'neighbors':members})
            if stop=='work_limit': break
        meta.update(support_semantics='Greedy unassigned nonoverlapping matches within evaluated candidate scope; not overall frequency or population prevalence',algorithm='deterministic_greedy_rms_profile',budget={'max_candidates':limit,'max_work':work_limit,'max_representatives':representatives},total_candidates=total,evaluated_candidates=evaluated,work_used=work,truncated=bool(stop) or evaluated<total,stop_reason=stop,uncovered={'candidate_positions':total-evaluated,'unassigned_evaluated':max(0,len(candidates)-len(assigned)-len(out))})
    elif operation == 'summarize':
        out = _stats(rows[0], _objects(meta))
        grid = _grid(meta); gridset = set(grid or []); valid_by_object = defaultdict(set)
        for p in rows[0]:
            if p.get('valid') and p.get('value') is not None and p['time'] in gridset: valid_by_object[p['object_id']].add(p['time'])
        for r in out:
            valid_times = valid_by_object[r['object_id']]
            r['complete'] = None if grid is None else len(valid_times) == len(grid)
            if grid is not None and len(valid_times) < len(grid): meta['gaps'].append({'type':'sampling_gap', 'object_id':r['object_id'], 'expected':len(grid), 'valid':len(valid_times)})
    elif operation == 'compare':
        if len(rows) != 2: raise ValueError('two datasets required')
        g0, g1 = _grid(datasets[0].get('metadata', {})), _grid(datasets[1].get('metadata', {}))
        if g0 is None or g1 is None or len(g0) != len(g1): meta['comparison_warning'] = 'Sample means may not represent comparable windows; durations or grids differ or are unknown.'
        a = {r['object_id']: r for r in _stats(rows[0], _objects(datasets[0].get('metadata', {})))}; b = {r['object_id']: r for r in _stats(rows[1], _objects(datasets[1].get('metadata', {})))}
        for key in sorted(a.keys() | b.keys()):
            if key not in a or key not in b:
                meta['gaps'].append({'type': 'unmatched_object', 'object_id': key}); out.append({'object_id': key, 'target': a.get(key), 'baseline': b.get(key), 'delta': None, 'percent_delta': None}); continue
            x,y = a[key],b[key]; delta = x['mean']-y['mean'] if x['mean'] is not None and y['mean'] is not None else None
            out.append({'object_id': key, 'target': x, 'baseline': y, 'delta': delta, 'mean_delta': delta, 'min_delta': x['min']-y['min'] if x['min'] is not None and y['min'] is not None else None, 'max_delta': x['max']-y['max'] if x['max'] is not None and y['max'] is not None else None, 'count_delta': x['count']-y['count'], 'percent_delta': delta/y['mean']*100 if delta is not None and y['mean'] else None})
    elif operation == 'align':
        for d in datasets[1:]:
            m = d.get('metadata', {})
            if not all(meta.get(k) and m.get(k) and _time(meta[k]) == _time(m[k]) for k in ('start_time','end_time')) or meta.get('step_seconds') != m.get('step_seconds'): raise ValueError('alignment requires identical windows and step')
        meta['requested_objects'] = sorted(set().union(*(_objects(d.get('metadata', {})) for d in datasets)))
        kind = 'dataset'; merged = defaultdict(list)
        for rr in rows:
            for r in rr: merged[(r['object_id'], r['time'])].append(r)
        grid = _grid(meta)
        if grid is not None:
            objects = set(r['object_id'] for rr in rows for r in rr) | _objects(meta)
            if len(objects)*len(grid) > MAX_ROWS: raise ValueError('grid limit exceeded')
            for obj in objects:
                for t in grid: merged[(obj,t)]
        for (obj,t), rr in sorted(merged.items()):
            vals = {(r.get('value'), r.get('valid', False)) for r in rr}
            if len(vals) > 1:
                meta['gaps'].append({'type':'alignment_conflict','object_id':obj,'time':t}); out.append({'object_id':obj,'time':t,'value':None,'valid':False})
            elif rr: out.append(dict(rr[0]))
            else: out.append({'object_id':obj,'time':t,'value':None,'valid':False})
    elif operation == 'quality':
        if meta.get('series_kind') == 'source_features':
            out = [{'row_count': len(rows[0]), 'coverage': None}]
        else:
            grid = _grid(meta); gridset = set(grid or []); groups = defaultdict(list); raw_groups = defaultdict(list); conflicts = defaultdict(int)
            for r in rows[0]: groups[r['object_id']].append(r)
            for r in datasets[0].get('rows', []): raw_groups[r['object_id']].append(r)
            for g in meta['gaps']:
                if isinstance(g, dict) and g.get('type') == 'duplicate_conflict': conflicts[g.get('object_id')] += 1
            for stat in _stats(rows[0], _objects(meta)):
                obj = stat['object_id']; points = groups[obj]; raw_obj = raw_groups[obj]
                covered = sum(1 for r in points if r.get('valid') and r.get('value') is not None and r['time'] in gridset)
                times = [_time(r['time']).isoformat() for r in raw_obj]
                offgrid = sum(1 for t in times if t not in gridset) if grid is not None else None
                out.append({**stat, 'expected': len(grid) if grid is not None else None, 'coverage': covered/len(grid) if grid else None, 'duplicate_count':len(times)-len(set(times)), 'invalid_count':sum(1 for r in raw_obj if not r.get('valid') or r.get('value') is None), 'conflict_count': conflicts[obj], 'offgrid_count': offgrid})
                if grid is not None and covered < len(grid): meta['gaps'].append({'type':'sampling_gap','object_id':obj,'expected':len(grid),'valid':covered})
                if offgrid: meta['gaps'].append({'type':'offgrid_samples','object_id':obj,'count':offgrid})
    elif operation == 'detect_events':
        kind = 'events'; typ = options.get('type'); threshold = options.get('threshold'); minimum = options.get('min_points'); step = meta.get('step_seconds')
        if typ not in ('threshold','change','deviation','flatline','missing') or type(minimum) is not int or minimum < 1 or (typ != 'missing' and (not isinstance(threshold, (int,float)) or isinstance(threshold, bool) or not math.isfinite(threshold) or (typ != 'threshold' and threshold < 0))): raise ValueError('invalid event definition')
        grid = _grid(meta)
        if typ == 'missing' and grid is None: raise ValueError('missing events require bounded grid')
        if not isinstance(step, (int,float)) or step <= 0: raise ValueError('events require step')
        groups = defaultdict(list)
        for obj in _objects(meta): groups[obj]
        for r in rows[0]: groups[r['object_id']].append(r)
        if grid is not None and len(grid)*len(groups) > MAX_ROWS: raise ValueError('grid limit exceeded')
        for obj, rr in sorted(groups.items()):
            if typ == 'missing':
                bytime = {r['time']:r for r in rr}; rr = [bytime.get(t, {'object_id':obj,'time':t,'value':None,'valid':False}) for t in grid]
            valid = [r['value'] for r in rr if r.get('valid') and r.get('value') is not None]
            mean = sum(valid)/len(valid) if valid else None; active = []
            def emit():
                if len(active) >= minimum: out.append({'object_id':obj,'start_time':active[0]['time'],'end_time':active[-1]['time'],'type':typ,'count':len(active)})
            for i,r in enumerate(rr):
                contiguous = i > 0 and (_time(r['time'])-_time(rr[i-1]['time'])).total_seconds() == step
                if i and not contiguous: emit(); active = []
                value = r.get('value') if r.get('valid') else None; prev = rr[i-1].get('value') if contiguous and rr[i-1].get('valid') else None
                hit = (value is None) if typ == 'missing' else (value is not None and ((typ == 'threshold' and value >= threshold) or (typ == 'deviation' and mean is not None and abs(value-mean) >= threshold) or (typ == 'change' and prev is not None and abs(value-prev) >= threshold) or (typ == 'flatline' and prev is not None and abs(value-prev) <= threshold)))
                if hit: active.append(r)
                else: emit(); active = []
            emit()
        meta['event_rule'] = {'type':typ,'threshold':threshold,'min_points':minimum,'interval':'inclusive sample timestamps'}
    elif operation == 'decompose':
        parent = options.get('parent'); children = options.get('children'); evidence = options.get('relationship_evidence')
        if len(rows) != 2 or options.get('additive') is not True or options.get('disjoint') is not True or not isinstance(evidence,str) or not evidence.strip() or not parent or not isinstance(children,list) or not children or len(set(children)) != len(children) or parent in children: raise ValueError('declared additive disjoint relationship required')
        for d in datasets:
            m = d.get('metadata', {}); unit_evidence = m.get('unit_evidence')
            if not m.get('unit') or not unit_evidence or str(unit_evidence).lower() in ('unknown','unconfirmed'): raise ValueError('confirmed units required')
            if not m.get('complete') or m.get('gaps'): raise ValueError('complete datasets required')
        members = [parent] + children; means = []
        if meta['conflict_count']: raise ValueError('conflicting samples')
        grid_lengths = []
        for d, rr in zip(datasets,rows):
            grid = _grid(d.get('metadata', {}))
            if not grid or len(grid)*len(members) > MAX_ROWS: raise ValueError('bounded complete grids required')
            grid_lengths.append(len(grid))
            index = {(r['object_id'],r['time']):r for r in rr}; values = {}
            for obj in members:
                points = [index.get((obj,t)) for t in grid]
                if any(not r or not r.get('valid') or r.get('value') is None for r in points): raise ValueError('incomplete member grid')
                values[obj] = sum(r['value'] for r in points)/len(points)
            means.append(values)
        if grid_lengths[0] != grid_lengths[1]: raise ValueError('incomparable windows')
        deltas = {obj:means[0][obj]-means[1][obj] for obj in members}; out = [{'parent':parent,'parent_delta':deltas[parent],'child_deltas':{obj:deltas[obj] for obj in children},'residual':deltas[parent]-sum(deltas[obj] for obj in children)}]
        meta['relationship_evidence'] = evidence
    elif operation == 'extract_windows':
        if len(datasets) != 2: raise ValueError('dataset and events required')
        before = options.get('before_seconds', 0); after = options.get('after_seconds', 0)
        if any(isinstance(v, bool) or not isinstance(v, (int,float)) or not math.isfinite(v) or v < 0 for v in (before,after)): raise ValueError('window offsets must be finite nonnegative numbers')
        selected = {}; groups = defaultdict(list)
        for r in rows[0]: groups[r['object_id']].append((_time(r['time']),r))
        indexes = {obj:([t for t, _ in entries], [r for _, r in entries]) for obj, entries in groups.items()}
        work = 0
        for event in datasets[1].get('rows', []):
            st = event.get('start_time', event.get('time')); en = event.get('end_time', event.get('time'))
            if bool(st) != bool(en): raise ValueError('incomplete event window')
            start, end = (_time(st), _time(en)) if st else (None,None)
            if start is not None and end < start: raise ValueError('invalid event window')
            times, points = indexes.get(event['object_id'], ([], []))
            lo = bisect_left(times, start - timedelta(seconds=before)) if start else 0
            hi = bisect_right(times, end + timedelta(seconds=after)) if end else len(points)
            work += hi-lo
            if work > 2000000: raise ValueError('window extraction work limit exceeded')
            for i in range(lo, hi):
                r = points[i]; selected[(r['object_id'],r['time'])] = dict(r)
        out = [selected[k] for k in sorted(selected)]; kind = 'dataset'
        found = {r['object_id'] for r in out}
        for obj in sorted({e['object_id'] for e in datasets[1].get('rows', [])} - found): meta['gaps'].append({'type':'unmatched_selection','object_id':obj})
        meta['requested_objects'] = sorted({e['object_id'] for e in datasets[1].get('rows', [])}); meta['complete'] = False; meta['start_time'] = None; meta['end_time'] = None; meta['scope'] = 'extracted_windows'
    elif operation == 'find_similar':
        if len(rows) != 2: raise ValueError('query and candidates required')
        n = options.get('window_points'); mode = options.get('mode', 'absolute'); top = options.get('top_k', 10)
        if not isinstance(n, int) or n < 2 or mode not in ('shape','absolute') or not isinstance(top, int) or not 1 <= top <= 100: raise ValueError('invalid similarity options')
        if len(rows[0]) != n or any(not r.get('valid') or r.get('value') is None for r in rows[0]): raise ValueError('query must be a complete window')
        step = meta.get('step_seconds')
        if len({r['object_id'] for r in rows[0]}) != 1 or not isinstance(step, (int,float)) or step <= 0 or any((_time(rows[0][j]['time'])-_time(rows[0][j-1]['time'])).total_seconds() != step for j in range(1,n)): raise ValueError('query must be one contiguous series')
        query = [r['value'] for r in rows[0]]; groups = defaultdict(list)
        for r in rows[1]: groups[r['object_id']].append(r)
        if sum(max(0,len(v)-n+1)*n for v in groups.values()) > 2000000: raise ValueError('similarity work limit exceeded')
        def normalize(v):
            if mode == 'absolute': return v
            avg = sum(v)/len(v); scale = math.sqrt(sum((x-avg)**2 for x in v)/len(v)); return [(x-avg)/scale if scale else 0 for x in v]
        q = normalize(query); step = meta.get('step_seconds')
        for obj, rr in groups.items():
            for i in range(len(rr)-n+1):
                w = rr[i:i+n]
                if any(not r.get('valid') or r.get('value') is None for r in w): continue
                if not step or any((_time(w[j]['time'])-_time(w[j-1]['time'])).total_seconds() != step for j in range(1,n)): continue
                if obj == rows[0][0]['object_id'] and _time(w[0]['time']) <= _time(rows[0][-1]['time']) and _time(w[-1]['time']) >= _time(rows[0][0]['time']): continue
                v = normalize([r['value'] for r in w]); out.append({'object_id': obj, 'start_time': w[0]['time'], 'end_time': w[-1]['time'], 'distance': math.sqrt(sum((a-b)**2 for a,b in zip(q,v))/n)})
        out.sort(key=lambda r: (r['distance'],r['object_id'],r['start_time'])); out = out[:top]; kind = 'matches'
    elif operation == 'select':
        out = list(rows[0]); allowed = {'object_id','time','value','valid','count','mean','min','max','delta','percent_delta','start_time','end_time','type','distance','coverage','expected','residual'}; ops = {'eq': operator.eq, 'ne': operator.ne, 'lt': operator.lt, 'le': operator.le, 'gt': operator.gt, 'ge': operator.ge, 'in': lambda a,b: a in b}
        for f in options.get('filters', []):
            if f['op'] not in ops or f['field'] not in allowed: raise ValueError('invalid filter')
            out = [r for r in out if f['field'] in r and ops[f['op']](r[f['field']], f['value'])]
        if options.get('sort') and options['sort'] not in allowed: raise ValueError('invalid sort field')
        if options.get('sort'): out.sort(key=lambda r: (r.get(options['sort']) is None, r.get(options['sort'])), reverse=bool(options.get('descending')))
        out = out[:max(0, int(options.get('top_k', len(out))))]; kind = 'selection'
    else: raise ValueError('unsupported operation: '+operation)
    return {'kind': kind, 'rows': out, 'metadata': meta}
