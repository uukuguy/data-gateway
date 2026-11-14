"""Bounded cross-metric operations; no arbitrary expressions or unit guessing."""
import hashlib
import json
import math
from .computation_inputs import validate, options, evidence


def run(datasets, spec):
    options(spec, {'operation','object_map','mapping_evidence'}, {'operation','object_map','mapping_evidence'})
    if not 2 <= len(datasets) <= 8:
        raise ValueError('2..8 inputs required')
    op = spec['operation']
    if op not in ('difference','sum','ratio') or (op != 'sum' and len(datasets) != 2):
        raise ValueError('Unsupported operation or input count')
    evidence(spec['mapping_evidence'])
    inputs, meta = validate(datasets, same_metric=False, same_window=True)
    mappings = spec['object_map']
    if not isinstance(mappings,list) or not 1 <= len(mappings) <= 500:
        raise ValueError('1..500 explicit object mappings required')
    indexes = [{(r['object_id'],r['time']):r for r in rows} for rows in inputs]
    known = [set(d['metadata'].get('requested_objects',[])) | {r['object_id'] for r in rows} for d,rows in zip(datasets,inputs)]
    output, used = [], set()
    for mapping in mappings:
        if not isinstance(mapping,dict) or set(mapping) != {'object_id','inputs'}:
            raise ValueError('Mapping requires object_id and ordered inputs')
        oid, ids = mapping['object_id'], mapping['inputs']
        if not isinstance(oid,str) or not oid or oid in used or not isinstance(ids,list) or len(ids) != len(inputs):
            raise ValueError('Unique output object and one identity per input required')
        if any(not isinstance(obj,str) or obj not in available for obj,available in zip(ids,known)):
            raise ValueError('Unknown mapped object')
        used.add(oid)
        times = sorted({time for idx,obj in zip(indexes,ids) for key,time in idx if key == obj})
        if len(output)+len(times) > 50000:
            raise ValueError('Derived row budget exceeded')
        for at in times:
            samples = [index.get((obj,at)) for index,obj in zip(indexes,ids)]
            valid = all(r is not None and r['valid'] and r.get('value') is not None for r in samples)
            value, reason = None, None
            if valid:
                values = [r['value'] for r in samples]
                if op == 'ratio' and values[1] == 0:
                    valid, reason = False, 'zero_denominator'
                else:
                    value = sum(values) if op == 'sum' else values[0]-values[1] if op == 'difference' else values[0]/values[1]
                    if not math.isfinite(value):valid,value,reason=False,None,'nonfinite_derived_value'
            else:reason='missing_or_invalid_input'
            if reason:meta['gaps'].append({'reason':reason,'object_id':oid,'time':at})
            output.append({'object_id':oid,'time':at,'value':value,'valid':valid})
    identity = {'operation':op,'inputs':[d['metadata']['measurement_id'] for d in datasets],'mapping':mappings}
    meta.update(measurement_id='derived:'+hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()[:24],
                input_measurements=identity['inputs'], unit='1' if op == 'ratio' else meta['unit'],
                unit_evidence='Derived '+op+' over explicitly equal input units; see parent evidence',
                input_unit_evidence=[d['metadata'].get('unit_evidence') for d in datasets],
                requested_objects=sorted(used), algorithm='explicit_cross_metric/v1', parameters=spec)
    return {'kind':'dataset','rows':output,'metadata':meta}
