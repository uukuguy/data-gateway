"""Local read-only multi-series timestamp alignment and composite statistics."""
from datetime import timedelta, timezone
from decimal import Decimal, InvalidOperation, localcontext
import re
from zoneinfo import ZoneInfo

from .planning import aware

CHINA = ZoneInfo('Asia/Shanghai')
MAX_INPUTS = 8
MAX_EXPRESSIONS = 8
MAX_TERMS = 8
MAX_POINTS_PER_SERIES = 100_000
MAX_TOP_EXTREMES = 10
ALIAS_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_]{0,31}$')
VALID_ALIGNMENTS = ('inner', 'outer_zero_missing')
VALID_OPS = ('sum', 'diff', 'linear', 'product', 'ratio')
OP_ALIASES = {
    'add': 'sum',
    'plus': 'sum',
    'sub': 'diff',
    'subtract': 'diff',
    'minus': 'diff',
    'mul': 'product',
    'multiply': 'product',
    'div': 'ratio',
    'divide': 'ratio',
}
ALIGN_EXAMPLE = '{"inputs":[{"alias":"load","job_id":"<job_id>"},{"alias":"wind","job_id":"<job_id>"}],"expressions":[{"name":"re_sum","op":"sum","terms":["wind","pv"]},{"name":"pct","op":"ratio","numerator":["wind","pv"],"denominator":"load","scale":100}]}'


def _finite_decimal(raw, label):
    if isinstance(raw, bool) or raw is None:
        raise ValueError(f'{label} must be a finite number')
    try:
        dec = Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f'{label} must be a finite number') from exc
    if not dec.is_finite():
        raise ValueError(f'{label} must be a finite number')
    return dec


def _normalize_linear_terms(raw, aliases, label, *, allow_single_str=True):
    if allow_single_str and isinstance(raw, str):
        if raw not in aliases:
            raise ValueError(f'Unknown expression alias: {raw}')
        return [{'alias': raw, 'weight': Decimal(1)}]
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_TERMS:
        raise ValueError(f'{label} must list 1–{MAX_TERMS} series terms')
    terms = []
    for item in raw:
        if isinstance(item, str):
            if item not in aliases:
                raise ValueError(f'Unknown expression alias: {item}')
            terms.append({'alias': item, 'weight': Decimal(1)})
        elif isinstance(item, dict):
            if not set(item) <= {'alias', 'weight'} or not isinstance(item.get('alias'), str):
                raise ValueError(f'{label} term requires alias and optional numeric weight')
            alias = item['alias']
            if alias not in aliases:
                raise ValueError(f'Unknown expression alias: {alias}')
            weight = _finite_decimal(item.get('weight', 1), 'term weight')
            terms.append({'alias': alias, 'weight': weight})
        else:
            raise ValueError(f'{label} term must be an alias or {{alias, weight}}')
    return terms


def _used_aliases(spec):
    op = spec['op']
    if op in ('sum', 'product'):
        return list(dict.fromkeys(spec['terms']))
    if op == 'diff':
        return list(dict.fromkeys([spec['left'], spec['right']]))
    if op == 'linear':
        return list(dict.fromkeys(t['alias'] for t in spec['terms']))
    return list(dict.fromkeys(
        [t['alias'] for t in spec['numerator']] + [t['alias'] for t in spec['denominator']]
    ))


def validate_alignment_request(
    inputs,
    expressions,
    alignment='inner',
    start_time=None,
    end_time=None,
    include_hourly_summary=False,
    top_n_extremes=1,
):
    if not isinstance(inputs, list) or not 1 <= len(inputs) <= MAX_INPUTS:
        raise ValueError(f'Select 1–{MAX_INPUTS} aligned input series')
    normalized_inputs = []
    aliases = set()
    for item in inputs:
        if not isinstance(item, dict) or not set(item) <= {'alias', 'job_id', 'object_id'}:
            raise ValueError('Each input requires alias, job_id, and optional object_id')
        alias = item.get('alias')
        job_id = item.get('job_id')
        object_id = item.get('object_id')
        if not isinstance(alias, str) or not ALIAS_RE.fullmatch(alias):
            raise ValueError('Invalid series alias identifier')
        if alias in aliases:
            raise ValueError(f'Duplicate series alias: {alias}')
        if not isinstance(job_id, str) or not job_id.strip():
            raise ValueError('Each input requires a valid job_id')
        if object_id is not None and (not isinstance(object_id, str) or not object_id.strip()):
            raise ValueError('Input object_id must be a non-empty string when provided')
        aliases.add(alias)
        normalized_inputs.append({
            'alias': alias,
            'job_id': job_id.strip(),
            'object_id': object_id.strip() if object_id is not None else None,
        })

    if alignment not in VALID_ALIGNMENTS:
        raise ValueError('alignment must be inner or outer_zero_missing')
    if not isinstance(include_hourly_summary, bool):
        raise ValueError('include_hourly_summary must be a boolean')
    if type(top_n_extremes) is not int or not 1 <= top_n_extremes <= MAX_TOP_EXTREMES:
        raise ValueError(f'top_n_extremes must be an integer between 1 and {MAX_TOP_EXTREMES}')

    start_utc = end_utc = None
    if start_time is not None:
        start_utc = aware(start_time).astimezone(timezone.utc)
    if end_time is not None:
        end_utc = aware(end_time).astimezone(timezone.utc)
    if start_utc is not None and end_utc is not None and start_utc >= end_utc:
        raise ValueError('start_time must be earlier than end_time')

    if not isinstance(expressions, list) or not 1 <= len(expressions) <= MAX_EXPRESSIONS:
        raise ValueError(f'Select 1–{MAX_EXPRESSIONS} aligned expressions')
    normalized_expressions = []
    expr_names = set()
    for expr in expressions:
        if not isinstance(expr, dict):
            raise ValueError('Each expression must be an object')
        name = expr.get('name')
        op = expr.get('op')
        if isinstance(op, str):
            op = OP_ALIASES.get(op.strip().lower(), op.strip().lower())
        if not isinstance(name, str) or not name.strip() or len(name) > 64:
            raise ValueError('Each expression requires a non-empty name up to 64 chars')
        name = name.strip()
        if name in expr_names:
            raise ValueError(f'Duplicate expression name: {name}')
        expr_names.add(name)
        if op not in VALID_OPS:
            raise ValueError(f'Unsupported expression op: {op}')

        if op in ('sum', 'product'):
            min_len = 2 if op == 'product' else 1
            terms = expr.get('terms')
            if terms is None:
                terms = expr.get('aliases') if expr.get('aliases') is not None else expr.get('inputs')
            if (not isinstance(terms, list) or not min_len <= len(terms) <= MAX_TERMS
                    or any(not isinstance(t, str) or t not in aliases for t in terms)):
                raise ValueError(f'{op} requires {min_len}–{MAX_TERMS} declared alias terms')
            spec = {'name': name, 'op': op, 'terms': list(terms)}
        elif op == 'diff':
            left = expr.get('left')
            right = expr.get('right')
            if left is None and right is None:
                pair = expr.get('terms') if expr.get('terms') is not None else expr.get('aliases')
                if isinstance(pair, list) and len(pair) == 2:
                    left, right = pair[0], pair[1]
            if not isinstance(left, str) or not isinstance(right, str) or left not in aliases or right not in aliases:
                raise ValueError('diff requires declared left and right aliases')
            spec = {'name': name, 'op': op, 'left': left, 'right': right}
        elif op == 'linear':
            raw_terms = expr.get('terms')
            if raw_terms is None:
                raw_terms = expr.get('aliases') if expr.get('aliases') is not None else expr.get('inputs')
            if not isinstance(raw_terms, list) or any(not isinstance(t, dict) for t in raw_terms):
                raise ValueError('linear requires 1–8 {{alias, weight}} term objects')
            spec = {'name': name, 'op': op, 'terms': _normalize_linear_terms(raw_terms, aliases, 'linear', allow_single_str=False)}
        else:
            numerator = _normalize_linear_terms(expr.get('numerator'), aliases, 'ratio.numerator')
            denominator = _normalize_linear_terms(expr.get('denominator'), aliases, 'ratio.denominator')
            scale = _finite_decimal(expr.get('scale', 1), 'ratio.scale')
            min_denom = _finite_decimal(expr.get('min_denominator_abs', 0), 'ratio.min_denominator_abs')
            if min_denom < 0:
                raise ValueError('ratio.min_denominator_abs must be non-negative')
            spec = {
                'name': name,
                'op': op,
                'numerator': numerator,
                'denominator': denominator,
                'scale': scale,
                'min_denominator_abs': min_denom,
            }
        spec['used_aliases'] = _used_aliases(spec)
        normalized_expressions.append(spec)

    return {
        'inputs': normalized_inputs,
        'expressions': normalized_expressions,
        'alignment': alignment,
        'start_utc': start_utc.isoformat() if start_utc is not None else None,
        'end_utc': end_utc.isoformat() if end_utc is not None else None,
        'include_hourly_summary': include_hourly_summary,
        'top_n_extremes': top_n_extremes,
    }


def _evaluate_terms(terms, values_at_ts):
    return sum((term['weight'] * values_at_ts[term['alias']] for term in terms), Decimal(0))


def _serialize_spec(spec):
    out = {'name': spec['name'], 'op': spec['op']}
    if spec['op'] in ('sum', 'product'):
        out['terms'] = spec['terms']
    elif spec['op'] == 'diff':
        out['left'] = spec['left']
        out['right'] = spec['right']
    elif spec['op'] == 'linear':
        out['terms'] = [{'alias': t['alias'], 'weight': str(t['weight'])} for t in spec['terms']]
    else:
        out['numerator'] = [{'alias': t['alias'], 'weight': str(t['weight'])} for t in spec['numerator']]
        out['denominator'] = [{'alias': t['alias'], 'weight': str(t['weight'])} for t in spec['denominator']]
        out['scale'] = str(spec['scale'])
        out['min_denominator_abs'] = str(spec['min_denominator_abs'])
    return out


def analyze_aligned_series(
    loaded_series,
    expressions,
    *,
    alignment='inner',
    start_utc=None,
    end_utc=None,
    include_hourly_summary=False,
    top_n_extremes=1,
):
    series_maps = {}
    input_summaries = []
    sample_minutes_set = set()
    unverified_inputs = []

    for meta in loaded_series:
        alias = meta['alias']
        series_map = {}
        observed = valid = invalid = unknown = 0
        for row in meta['rows']:
            observed += 1
            quality = row['quality']
            raw_val = row['value']
            dec = None
            if quality == 'valid' and raw_val is not None:
                try:
                    cand = Decimal(str(raw_val))
                    if cand.is_finite():
                        dec = cand
                except (InvalidOperation, ValueError):
                    dec = None
            if dec is not None:
                valid += 1
                utc_stamp = aware(row['time']).astimezone(timezone.utc).isoformat()
                series_map[utc_stamp] = dec
            elif quality == 'unknown':
                unknown += 1
            else:
                invalid += 1
        series_maps[alias] = series_map
        sample_minutes_set.add(meta['sample_minutes'])
        if meta.get('data_coverage') != 'verified':
            unverified_inputs.append(alias)
        from .unit_conventions import resolve_metric_unit
        resolved_unit = meta.get('unit') or resolve_metric_unit(metric_id=meta['metric_id'])['unit']
        unit_basis = meta.get('unit_basis') or 'grid_industry_default'
        input_summaries.append({
            'alias': alias,
            'job_id': meta['job_id'],
            'method': meta['method'],
            'object_id': meta['object_id'],
            'metric_id': meta['metric_id'],
            'data_source_id': meta['data_source_id'],
            'sample_minutes': meta['sample_minutes'],
            'unit': resolved_unit,
            'unit_basis': unit_basis,
            'data_coverage': meta.get('data_coverage'),
            'observed_count': observed,
            'valid_count': valid,
            'invalid_count': invalid,
            'unknown_count': unknown,
        })

    results = []
    any_partial_alignment = False
    any_zero_filled = False
    any_zero_denom = False
    any_empty_expr = False
    hourly_truncated = False

    with localcontext() as ctx:
        ctx.prec = 50
        for spec in expressions:
            used = spec['used_aliases']
            union_ts = sorted({ts for alias in used for ts in series_maps[alias]})
            denom_aliases = (
                {t['alias'] for t in spec['denominator']} if spec['op'] == 'ratio' else set()
            )
            evaluated = []
            missing_aligned = 0
            zero_filled = 0
            zero_denom = 0

            for ts in union_ts:
                present = {a: series_maps[a].get(ts) for a in used}
                missing_aliases = [a for a, v in present.items() if v is None]
                if alignment == 'inner':
                    if missing_aliases:
                        missing_aligned += 1
                        continue
                    values_at_ts = present
                else:
                    if spec['op'] == 'ratio' and all(present[a] is None for a in denom_aliases):
                        zero_denom += 1
                        continue
                    if missing_aliases:
                        zero_filled += 1
                    values_at_ts = {a: (v if v is not None else Decimal(0)) for a, v in present.items()}

                op = spec['op']
                if op == 'sum':
                    val = sum((values_at_ts[a] for a in spec['terms']), Decimal(0))
                elif op == 'diff':
                    val = values_at_ts[spec['left']] - values_at_ts[spec['right']]
                elif op == 'product':
                    val = Decimal(1)
                    for a in spec['terms']:
                        val *= values_at_ts[a]
                elif op == 'linear':
                    val = _evaluate_terms(spec['terms'], values_at_ts)
                else:
                    denom = _evaluate_terms(spec['denominator'], values_at_ts)
                    if abs(denom) <= spec['min_denominator_abs']:
                        zero_denom += 1
                        continue
                    num = _evaluate_terms(spec['numerator'], values_at_ts)
                    val = (num / denom) * spec['scale']

                utc_dt = aware(ts)
                china_iso = utc_dt.astimezone(CHINA).isoformat()
                utc_iso = utc_dt.isoformat()
                components = {
                    a: (str(series_maps[a][ts]) if ts in series_maps[a] else None)
                    for a in used
                }
                evaluated.append((val, utc_iso, china_iso, components))

            if missing_aligned > 0:
                any_partial_alignment = True
            if zero_filled > 0:
                any_zero_filled = True
            if zero_denom > 0:
                any_zero_denom = True
            if not evaluated:
                any_empty_expr = True

            count = len(evaluated)
            entry = {
                'name': spec['name'],
                'expression': _serialize_spec(spec),
                'aligned_valid_count': count,
                'candidate_timestamps': len(union_ts),
                'missing_aligned_count': missing_aligned,
                'zero_filled_count': zero_filled,
                'zero_or_small_denominator_count': zero_denom,
                'sum': None,
                'mean': None,
                'min': None,
                'min_time': None,
                'min_time_utc': None,
                'min_components': None,
                'max': None,
                'max_time': None,
                'max_time_utc': None,
                'max_components': None,
            }

            if count > 0:
                total = sum((item[0] for item in evaluated), Decimal(0))
                mean = total / count
                by_asc = sorted(evaluated, key=lambda item: (item[0], item[1]))
                by_desc = sorted(evaluated, key=lambda item: (-item[0], item[1]))
                min_item = by_asc[0]
                max_item = by_desc[0]
                entry.update({
                    'sum': str(total),
                    'mean': str(mean),
                    'min': str(min_item[0]),
                    'min_time': min_item[2],
                    'min_time_utc': min_item[1],
                    'min_components': min_item[3],
                    'max': str(max_item[0]),
                    'max_time': max_item[2],
                    'max_time_utc': max_item[1],
                    'max_components': max_item[3],
                })
                if top_n_extremes > 1:
                    entry['top_max'] = [
                        {'value': str(v), 'time': c_t, 'time_utc': u_t, 'components': comp}
                        for v, u_t, c_t, comp in by_desc[:top_n_extremes]
                    ]
                    entry['top_min'] = [
                        {'value': str(v), 'time': c_t, 'time_utc': u_t, 'components': comp}
                        for v, u_t, c_t, comp in by_asc[:top_n_extremes]
                    ]

                if include_hourly_summary:
                    span_hours = aware(evaluated[-1][1]) - aware(evaluated[0][1])
                    if count <= 20_000 and span_hours <= timedelta(hours=72):
                        buckets = {}
                        for val, utc_iso, china_iso, _ in evaluated:
                            h_start = aware(china_iso).replace(minute=0, second=0, microsecond=0).isoformat()
                            b = buckets.get(h_start)
                            if b is None:
                                b = {
                                    'hour_start': h_start,
                                    'hour_end_exclusive': (aware(h_start) + timedelta(hours=1)).isoformat(),
                                    'vals': [],
                                    'min_pair': (val, china_iso),
                                    'max_pair': (val, china_iso),
                                }
                                buckets[h_start] = b
                            b['vals'].append(val)
                            if val < b['min_pair'][0]:
                                b['min_pair'] = (val, china_iso)
                            if val > b['max_pair'][0]:
                                b['max_pair'] = (val, china_iso)
                        entry['hourly_summary'] = [
                            {
                                'hour_start': b['hour_start'],
                                'hour_end_exclusive': b['hour_end_exclusive'],
                                'aligned_valid_count': len(b['vals']),
                                'mean': str(sum(b['vals'], Decimal(0)) / len(b['vals'])),
                                'min': str(b['min_pair'][0]),
                                'min_time': b['min_pair'][1],
                                'max': str(b['max_pair'][0]),
                                'max_time': b['max_pair'][1],
                            }
                            for _, b in sorted(buckets.items())
                        ]
                    else:
                        hourly_truncated = True
                        entry['hourly_summary_omitted'] = 'exceeds_72h_or_20000_points_bound'

            results.append(entry)

    gaps = []
    if unverified_inputs:
        gaps.append({
            'reason': 'input_coverage_unverified',
            'message': '部分输入量测任务未确认完整源采样覆盖；对齐统计仅反映已入库有效样本。',
            'scope': {'aliases': unverified_inputs},
        })
    if len(sample_minutes_set) > 1:
        gaps.append({
            'reason': 'mixed_sample_cadence',
            'message': '输入序列采样步长不一致；仅在相同时间戳处对齐计算，未做插值或重采样。',
            'scope': {'sample_minutes': sorted(sample_minutes_set)},
        })
    if any_empty_expr:
        gaps.append({
            'reason': 'no_aligned_valid_samples',
            'message': '至少一个表达式在当前对齐规则与时间窗内没有可计算的有效样本。',
            'scope': {'alignment': alignment},
        })
    if any_partial_alignment:
        gaps.append({
            'reason': 'partial_timestamp_alignment',
            'message': 'inner 对齐跳过部分仅单侧有有效值的时刻（详见 missing_aligned_count）。',
            'scope': {'alignment': alignment},
        })
    if any_zero_filled:
        gaps.append({
            'reason': 'missing_samples_zero_filled',
            'message': 'outer_zero_missing 将部分时刻缺测或非有效输入按 0 参与计算（详见 zero_filled_count）。',
            'scope': {'alignment': alignment},
        })
    if any_zero_denom:
        gaps.append({
            'reason': 'zero_or_small_denominator_skipped',
            'message': '比值计算跳过分母为零、缺失或绝对值不超过 min_denominator_abs 的时刻。',
            'scope': {'alignment': alignment},
        })
    if hourly_truncated:
        gaps.append({
            'reason': 'hourly_summary_omitted_over_bound',
            'message': '对齐结果超过 72 小时或 20000 点上限，已省略 hourly_summary。',
            'scope': {'max_hours': 72, 'max_points': 20_000},
        })

    bases = sorted({s.get('unit_basis') or 'grid_industry_default' for s in input_summaries})
    unit_note = bases[0] if len(bases) == 1 else ','.join(bases)
    return {
        'analysis_scope': f'local_sqlite_aligned_valid_samples; zero_source_calls; no_interpolation; unit_basis={unit_note}',
        'alignment': alignment,
        'window': {'start_time_utc': start_utc, 'end_time_utc': end_utc},
        'inputs': input_summaries,
        'results': results,
        'gaps': gaps,
    }
