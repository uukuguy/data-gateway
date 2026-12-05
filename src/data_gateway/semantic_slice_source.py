"""Bounded, registered substation jurisdiction projection."""
import hashlib
import json
import re

from .instance_data_sources import captured_backends
from grid_database.database.drivers import quote

_REQUIRED = {'SG_CON_SUBSTATION_B': ('ID', 'NAME', 'PG_ID', 'REGION'),
             'SG_CON_PWRGRID_B': ('ID', 'NAME', 'PARENT_ID'),
             'SG_DIC_REGION': ('CODE', 'NAME')}


def _normal(value):
    return re.sub(r'^\s*\d+(?:\.\d+)?\s*k\s*v\s*', '', value.strip(), flags=re.I)


def _validate_substation_inputs(table, parameters):
    if not isinstance(parameters, dict) or set(parameters) - {'substation_id', 'substation_name'}:
        raise ValueError('Only substation_id or substation_name is accepted')
    if table.split('.')[-1].upper() != 'SG_CON_SUBSTATION_B':
        raise ValueError('Only the registered substation table is supported')
    identifier = parameters.get('substation_id')
    name = parameters.get('substation_name')
    if bool(identifier) == bool(name) or not isinstance(identifier or name, str) or not (identifier or name).strip():
        raise ValueError('Provide exactly one substation_id or substation_name')
    return identifier, name


def _extract_province_from_path(path, allow_full=False):
    text = str(path).strip()
    match = re.match(r'^([^/／>＞,，;；]{2,12}?(?:特别行政区|自治区|省|市))(?=.+)', text)
    if match:
        return match.group(1)
    if allow_full:
        full = re.fullmatch(r'[^/／>＞,，;；]{2,12}?(?:特别行政区|自治区|省|市)', text)
        if full:
            return full.group(0)
    return None


def _check_binding_drift(schemas, binding, previous_binding, required_fields):
    if previous_binding and previous_binding.get('fingerprint') != binding['fingerprint']:
        old = previous_binding.get('schemas', {})
        changes = []
        for name in schemas:
            before, after = old.get(name, {}).get('columns', {}), schemas[name]['columns']
            changes.extend(name + '.' + field for field in sorted(set(before) | set(after)) if before.get(field) != after.get(field))
            for key in ('table', 'source_id'):
                if old.get(name, {}).get(key) != schemas[name][key]:
                    changes.append(name + '.' + key)
            if old.get(name, {}).get('primary_key') != schemas[name]['primary_key']:
                changes.append(name + '.primary_key')
        return {'status': 'revalidation_required', 'changed_fields': changes}
    for name, fields in required_fields.items():
        missing = set(fields) - set(schemas[name]['columns'])
        if missing:
            return {'status': 'revalidation_required', 'changed_fields': [name + '.' + x for x in sorted(missing)]}
    return None


def evaluate(gateway, table, parameters, previous_binding=None):
    identifier, substation_name = _validate_substation_inputs(table, parameters)
    from .default_toolsets.facade import provider_context
    gateway = provider_context(gateway)
    with captured_backends(gateway) as captured:
        if isinstance(captured, BaseException):
            raise captured
        primary = captured.database
        metadata = captured.metadata
        if primary is None:
            raise ValueError('Database unavailable')
        base = primary.require_physical_table(table)
        sources = {}
        for name in _REQUIRED:
            backend = primary
            ref = base.key if name == 'SG_CON_SUBSTATION_B' else base.schema + '.' + name
            try:
                try:
                    source = backend.require_physical_table(ref)
                except Exception:
                    if name != 'SG_DIC_REGION' or metadata is None or metadata is primary:
                        raise
                    backend = metadata
                    source = backend.require_physical_table(name)
                if not source.available:
                    raise ValueError('Registered physical table unavailable: ' + ref)
                desc = backend.driver.describe(source)
            except Exception:
                if previous_binding:
                    return previous_binding, {'status': 'revalidation_required', 'changed_fields': [name]}
                raise
            sources[name] = (backend, source, desc)
        schemas = {name: {'table': source.key, 'source_id': backend.source_id, 'columns': {c['name']: c.get('data_type') for c in desc['columns']},
                          'primary_key': desc.get('primary_key', [])}
                   for name, (backend, source, desc) in sources.items()}
        binding = {'version': 'substation-jurisdiction-binding/1', 'schemas': schemas,
                   'fingerprint': hashlib.sha256(json.dumps(schemas, sort_keys=True, ensure_ascii=False).encode()).hexdigest()}
        drift = _check_binding_drift(schemas, binding, previous_binding, _REQUIRED)
        if drift is not None:
            return binding, drift
        def select(name, field, value, contains=False, limit=10):
            backend, source, _ = sources[name]
            columns = list(_REQUIRED[name])
            if name == 'SG_CON_PWRGRID_B' and 'LEVEL' in schemas[name]['columns']:
                columns.append('LEVEL')
            if contains:
                escaped = value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
                condition = "LOWER(" + quote(field) + ") LIKE LOWER(?) ESCAPE '\\'"
                value = '%' + escaped + '%'
            else:
                condition = quote(field) + ' = ?'
            sql = 'SELECT ' + ','.join(quote(c) for c in columns) + ' FROM ' + source.physical + ' WHERE ' + condition
            sql, args = backend.driver.page(sql, [value], limit + 1, 0)
            with backend.driver.session() as session:
                return session.read(sql, args, limit + 1)
        rows = select('SG_CON_SUBSTATION_B', 'ID' if identifier else 'NAME', identifier or substation_name)
        matched = 'exact'
        if not rows and substation_name:
            normalized = _normal(substation_name)
            if not normalized:
                raise ValueError('Name has no searchable content')
            rows = select('SG_CON_SUBSTATION_B', 'NAME', normalized, contains=True)
            matched = 'normalized_contains'
        if len(rows) > 1:
            return binding, {'status': 'ambiguous', 'ambiguous_candidates': rows[:10], 'truncated': len(rows) > 10}
        if not rows:
            return binding, {'status': 'not_found', 'matched_by': matched, 'source_refs': []}
        row = rows[0]
        refs = [{'table': sources['SG_CON_SUBSTATION_B'][1].key, 'primary_key': {'ID': row['ID']}}]
        diagnostics = []
        def chain(kind, key, id_field, parent_field):
            seen, result = set(), []
            while key is not None and key != '':
                if key in seen:
                    diagnostics.append({'kind': kind, 'reason': 'cycle', 'key': key}); break
                if len(result) >= 6:
                    diagnostics.append({'kind': kind, 'reason': 'max_hops', 'key': key}); break
                seen.add(key)
                found = select(kind, id_field, key, limit=1)
                if len(found) != 1:
                    diagnostics.append({'kind': kind, 'reason': 'missing_or_ambiguous', 'key': key}); break
                item = found[0]; result.append(item)
                refs.append({'table': sources[kind][1].key, 'primary_key': {id_field: item[id_field]}})
                key = item[parent_field]
            return result
        region = []
        region_code = row['REGION']
        if region_code:
            found = select('SG_DIC_REGION', 'CODE', region_code, limit=1)
            if len(found) == 1:
                region.append(found[0])
                refs.append({'table': sources['SG_DIC_REGION'][1].key, 'primary_key': {'CODE': found[0]['CODE']}})
            else:
                diagnostics.append({'kind': 'SG_DIC_REGION', 'reason': 'missing_or_ambiguous', 'key': region_code})
            code = str(region_code)
            province_code = code[:2] + '0000' if len(code) == 6 and code.isdigit() else None
            if province_code and province_code != code:
                found = select('SG_DIC_REGION', 'CODE', province_code, limit=1)
                if len(found) == 1:
                    region.append(found[0])
                    refs.append({'table': sources['SG_DIC_REGION'][1].key, 'primary_key': {'CODE': found[0]['CODE']}})
                else:
                    diagnostics.append({'kind': 'SG_DIC_REGION', 'reason': 'province_missing_or_ambiguous', 'key': province_code})
        grid = chain('SG_CON_PWRGRID_B', row['PG_ID'], 'ID', 'PARENT_ID')
        province = next((r for r in region if str(r['CODE']).endswith('0000')), None)
        provincial_grid = next((g for g in grid if str(g.get('LEVEL')) == '1003'), None)
        if province is None and region:
            # Only use a full-path value explicitly present in the dictionary row.
            extracted = _extract_province_from_path(region[0]['NAME'])
            if extracted:
                province = {'NAME': extracted}
                diagnostics.append({'kind': 'SG_DIC_REGION', 'reason': 'province_from_source_path', 'source_code': region[0]['CODE']})
        if 'LEVEL' not in schemas['SG_CON_PWRGRID_B']['columns']:
            diagnostics.append({'kind': 'SG_CON_PWRGRID_B', 'reason': 'level_unavailable'})
        elif grid and provincial_grid is None:
            diagnostics.append({'kind': 'SG_CON_PWRGRID_B', 'reason': 'province_level_not_found'})
        return binding, {'status': 'ok', 'matched_by': matched, 'substation': row,
                         'admin_province': province['NAME'] if province else None,
                         'dispatch_provincial_grid': provincial_grid['NAME'] if provincial_grid else None,
                         'region_chain': region, 'grid_chain': grid, 'source_refs': refs, 'diagnostics': diagnostics}


_NATIONAL_REQUIRED = {
    'SG_CON_SUBSTATION_B': ('ID', 'NAME', 'PG_ID', 'REGION'),
    'SG_CON_PWRGRID_B': ('ID', 'NAME', 'PARENT_ID'),
}


async def evaluate_national(read, table, parameters, previous_binding=None):
    """Evaluate bounded substation jurisdiction projection over national dispatch bus."""
    identifier, name = _validate_substation_inputs(table, parameters)
    schemas = {}
    for model_table in _NATIONAL_REQUIRED:
        packet = await read('search_national_directory', {'kind': 'fields', 'table': model_table, 'limit': 200})
        rows = ((packet or {}).get('data') or {}).get('rows') or [] if (packet or {}).get('status') in {'ok', 'partial'} else []
        if not rows:
            if previous_binding:
                return previous_binding, {'status': 'revalidation_required', 'changed_fields': [model_table]}
            raise ValueError('Registered national table unavailable: ' + model_table)
        cols = {item['PROPERTY_NAME_ENG']: item.get('DATA_TYPE') for item in rows if item.get('PROPERTY_NAME_ENG')}
        schemas[model_table] = {
            'table': model_table,
            'source_id': 'epri-national-dispatch-bus',
            'columns': cols,
            'primary_key': ['ID'] if 'ID' in cols else [],
        }
    binding = {
        'version': 'substation-jurisdiction-binding/1',
        'schemas': schemas,
        'fingerprint': hashlib.sha256(json.dumps(schemas, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
    }
    drift = _check_binding_drift(schemas, binding, previous_binding, _NATIONAL_REQUIRED)
    if drift is not None:
        return binding, drift

    station_cols = list(_NATIONAL_REQUIRED['SG_CON_SUBSTATION_B'])
    exact = await read('query_national_model_records', {
        'domain': 'container', 'table': 'SG_CON_SUBSTATION_B',
        'columns': station_cols,
        'filters': {'ID': identifier} if identifier else {'NAME': name},
        'page_index': 1, 'page_size': 20,
    })
    if exact.get('status') not in {'ok', 'partial', 'no_data'}:
        raise ValueError((exact.get('gaps') or [{}])[0].get('message') or '国调变电站查询失败')
    exact_data = exact.get('data') or {}
    rows = exact_data.get('rows') or []
    codes = exact_data.get('codes') or []
    matched = 'exact'

    if not rows and name:
        normalized = _normal(name)
        if not normalized:
            raise ValueError('Name has no searchable content')
        prep = await read('prepare_national_query', {
            'domain': 'container', 'table': 'SG_CON_SUBSTATION_B',
            'columns': station_cols,
            'filters': [{'field': 'NAME', 'op': 'like', 'value': '%' + normalized + '%'}],
            'page_size': 20,
        })
        job_id = (prep.get('data') or {}).get('job_id') if prep.get('status') in {'ok', 'partial'} else None
        if not job_id:
            raise ValueError('国调变电站模糊检索任务创建失败')
        adv = await read('advance_national_query', {'job_id': job_id, 'max_pages': 1})
        if adv.get('status') not in {'ok', 'partial'}:
            raise ValueError('国调变电站模糊检索任务推进失败')
        res = await read('read_national_result', {'job_id': job_id, 'limit': 11})
        res_data = res.get('data') or {}
        rows = res_data.get('rows') or []
        codes = res_data.get('source_codes') or []
        matched = 'normalized_contains'
        if len(rows) == 1:
            raw0 = codes[0] if codes else {}
            single_id = raw0.get('ID') if raw0.get('ID') not in (None, '') else rows[0].get('ID')
            if single_id not in (None, ''):
                refetched = await read('query_national_model_records', {
                    'domain': 'container', 'table': 'SG_CON_SUBSTATION_B',
                    'columns': station_cols, 'filters': {'ID': str(single_id)},
                    'page_index': 1, 'page_size': 1,
                })
                if refetched.get('status') in {'ok', 'partial'}:
                    ref_data = refetched.get('data') or {}
                    if ref_data.get('rows'):
                        rows = ref_data['rows']
                        codes = ref_data.get('codes') or []

    if len(rows) > 1:
        return binding, {'status': 'ambiguous', 'ambiguous_candidates': rows[:10], 'truncated': len(rows) > 10}
    if not rows:
        return binding, {'status': 'not_found', 'matched_by': matched, 'source_refs': []}

    row = rows[0]
    raw = codes[0] if codes else {}
    sub_id = str(raw['ID'] if raw.get('ID') not in (None, '') else row['ID'])
    pg_id = raw['PG_ID'] if raw.get('PG_ID') not in (None, '') else row.get('PG_ID')
    region_code = raw['REGION'] if raw.get('REGION') not in (None, '') else row.get('REGION')
    substation = {
        'ID': sub_id, 'NAME': row.get('NAME'),
        'PG_ID': str(pg_id) if pg_id not in (None, '') else None,
        'REGION': row.get('REGION'),
    }
    refs = [{'table': 'SG_CON_SUBSTATION_B', 'primary_key': {'ID': sub_id}}]
    diagnostics = []
    region = []
    province_name = None
    if region_code not in (None, ''):
        code_str = str(region_code)
        region_label = str(row.get('REGION') if row.get('REGION') not in (None, '') else code_str)
        region.append({'CODE': code_str, 'NAME': region_label})
        province_name = _extract_province_from_path(region_label, allow_full=True)
        if province_name:
            diagnostics.append({'kind': 'SG_DIC_REGION', 'reason': 'province_from_source_path', 'source_code': code_str})
        else:
            diagnostics.append({'kind': 'SG_DIC_REGION', 'reason': 'province_missing_or_ambiguous', 'key': code_str})

    grid_cols = list(_NATIONAL_REQUIRED['SG_CON_PWRGRID_B'])
    has_level = 'LEVEL' in schemas['SG_CON_PWRGRID_B']['columns']
    if has_level:
        grid_cols.append('LEVEL')
    seen, grid = set(), []
    key = str(pg_id) if pg_id not in (None, '') else None
    while key:
        if key in seen:
            diagnostics.append({'kind': 'SG_CON_PWRGRID_B', 'reason': 'cycle', 'key': key}); break
        if len(grid) >= 6:
            diagnostics.append({'kind': 'SG_CON_PWRGRID_B', 'reason': 'max_hops', 'key': key}); break
        seen.add(key)
        found_pkt = await read('query_national_model_records', {
            'domain': 'container', 'table': 'SG_CON_PWRGRID_B',
            'columns': grid_cols, 'filters': {'ID': key},
            'page_index': 1, 'page_size': 1,
        })
        found_data = found_pkt.get('data') or {}
        found_rows = found_data.get('rows') or []
        found_codes = found_data.get('codes') or []
        if len(found_rows) != 1:
            diagnostics.append({'kind': 'SG_CON_PWRGRID_B', 'reason': 'missing_or_ambiguous', 'key': key}); break
        f_row = found_rows[0]
        f_raw = found_codes[0] if found_codes else {}
        item_id = str(f_raw['ID'] if f_raw.get('ID') not in (None, '') else f_row['ID'])
        parent_val = f_raw['PARENT_ID'] if f_raw.get('PARENT_ID') not in (None, '') else f_row.get('PARENT_ID')
        item = {'ID': item_id, 'NAME': f_row.get('NAME'), 'PARENT_ID': str(parent_val) if parent_val not in (None, '') else None}
        if has_level:
            lvl = f_raw['LEVEL'] if f_raw.get('LEVEL') not in (None, '') else f_row.get('LEVEL')
            item['LEVEL'] = str(lvl) if lvl not in (None, '') else None
        grid.append(item)
        refs.append({'table': 'SG_CON_PWRGRID_B', 'primary_key': {'ID': item_id}})
        key = item['PARENT_ID']

    provincial_grid = next((g for g in grid if str(g.get('LEVEL')) in {'1003', '省级'}), None)
    if not has_level:
        diagnostics.append({'kind': 'SG_CON_PWRGRID_B', 'reason': 'level_unavailable'})
    elif grid and provincial_grid is None:
        diagnostics.append({'kind': 'SG_CON_PWRGRID_B', 'reason': 'province_level_not_found'})
    return binding, {
        'status': 'ok', 'matched_by': matched, 'substation': substation,
        'admin_province': province_name,
        'dispatch_provincial_grid': provincial_grid['NAME'] if provincial_grid else None,
        'region_chain': region, 'grid_chain': grid, 'source_refs': refs, 'diagnostics': diagnostics,
    }
