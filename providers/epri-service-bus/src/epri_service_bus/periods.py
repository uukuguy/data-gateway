"""Explicit fixed-offset period comparison; no implicit calendar mapping."""
from datetime import timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import math
from .computation_inputs import validate, options
from .analytics import _time


def run(datasets, spec):
    options(spec, {'baseline_offset_seconds','timezone'}, {'baseline_offset_seconds','timezone'})
    if len(datasets)!=2:raise ValueError('Target and baseline required')
    offset=spec['baseline_offset_seconds']
    if type(offset) is not int or abs(offset)>366*86400:raise ValueError('Bounded integer offset required')
    try:zone=ZoneInfo(spec['timezone'])
    except (ZoneInfoNotFoundError,TypeError,ValueError):raise ValueError('Valid IANA timezone required') from None
    inputs,meta=validate(datasets)
    target,base=[d['metadata'] for d in datasets]
    for edge in ('start_time','end_time'):
        if _time(target[edge]) != _time(base[edge])+timedelta(seconds=offset):
            raise ValueError('Period windows must match the explicit fixed offset')
    indexes=[{(r['object_id'],_time(r['time'])):r for r in rows} for rows in inputs]
    keys=set(indexes[0]) | {(obj,at+timedelta(seconds=offset)) for obj,at in indexes[1]}
    if len(keys)>50000:raise ValueError('Comparison output budget exceeded')
    output=[]
    for oid,at in sorted(keys):
        bt=at-timedelta(seconds=offset);a=indexes[0].get((oid,at));b=indexes[1].get((oid,bt))
        valid=all(r is not None and r['valid'] and r.get('value') is not None for r in (a,b))
        delta=a['value']-b['value'] if valid else None
        percent=delta/b['value']*100 if valid and b['value'] != 0 else None
        if delta is not None and (not math.isfinite(delta) or (percent is not None and not math.isfinite(percent))):
            valid,delta,percent=False,None,None
        if not valid:meta['gaps'].append({'reason':'unmatched_or_invalid_period_sample','object_id':oid,'time':at.isoformat()})
        elif b['value']==0:meta['gaps'].append({'reason':'zero_baseline_percent_undefined','object_id':oid,'time':at.isoformat()})
        output.append({'object_id':oid,'time':at.isoformat(),'baseline_time':bt.isoformat(),
                       'local_time':at.astimezone(zone).isoformat(),'target':a.get('value') if a else None,
                       'baseline':b.get('value') if b else None,'delta':delta,'percent_delta':percent,'valid':valid})
    meta.update(series_kind='period_comparison',algorithm='fixed_offset_periods/v1',parameters=spec,
                mapping_semantics='fixed elapsed seconds; no implicit calendar or holiday equivalence')
    return {'kind':'analysis','rows':output,'metadata':meta}
