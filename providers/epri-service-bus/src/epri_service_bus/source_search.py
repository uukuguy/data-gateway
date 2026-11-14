"""Bounded live searches; no persistent directory generation is required."""
import time
from .measurement import SourceError


def literal(value):
    if not isinstance(value, str) or any(ord(c) < 32 for c in value):
        raise ValueError('Search values must be strings without control characters')
    return "'" + value.replace("'", "''") + "'"


def search_source(models, source, query, table, limit, offset, filters, exclude_id, service, attribute_in, states):
    config = models._source(source, online=True)
    selected = [(name, entry) for name, entry in sorted(config['tables'].items())
                if (table is None or name == table) and (service is None or entry['service'] == service)]
    if len(selected) > 32:
        raise SourceError('source_search_budget_exceeded', 'Select a table or service; at most 32 tables per search')
    started = time.monotonic()
    objects, total, calls, read_times = [], 0, 0, []
    for name, entry in selected:
        key, label = entry.get('key_column', 'ID'), entry.get('name_column', 'NAME')
        terms = [f"{item['field']}={literal(item['value'])}" for item in filters]
        if query:
            # Escape LIKE wildcards: user input denotes a literal substring.
            pattern = '%' + query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
            fields = [key, label]
            if hasattr(models, '_source_search_fields'):
                keys, source_label = models._source_search_fields(name)
                fields = [*keys, source_label]
            terms.append('(' + ' OR '.join(f"{field} LIKE {literal(pattern)} ESCAPE '\\'" for field in dict.fromkeys(fields)) + ')')
        if exclude_id is not None:
            terms.append(f'{key}<>{literal(exclude_id)}')
        if attribute_in is not None:
            for field, values in attribute_in.items():
                terms.append(f"{field} IN ({','.join(literal(v) for v in values)})" if values else '1=0')
        predicate = ' AND '.join(terms)
        local_offset = max(0, offset - total)
        page_index, skip = divmod(local_offset, limit)
        page_index += 1
        table_count = None
        while True:
            if calls >= 64 or time.monotonic() - started >= 20:
                raise SourceError('source_search_budget_exceeded', 'Narrow the search; live search budget exhausted')
            page = models.query(source, name, page_index=page_index, page_size=limit, search_predicate=predicate)
            calls += 1
            read_times.append(page['read_at'])
            if table_count is None:
                table_count = page.get('reported_count')
                if table_count is None:
                    raise SourceError('source_search_count_unknown', 'Source did not report filtered count; cannot safely paginate this search')
            elif page.get('reported_count') != table_count:
                raise SourceError('source_changed_during_search', 'Source count changed between pages; retry a narrower search')
            for row, cells in list(zip(page['rows'], page['source_cells'], strict=True))[skip:]:
                if len(objects) >= limit:
                    break
                codes = {k: v.get('code') if isinstance(v, dict) else v for k, v in cells.items()}
                identifier = codes.get(key) or row.get(key)
                if not isinstance(identifier, str) or not identifier:
                    raise SourceError('source_protocol_error', 'Source search row has no object identifier')
                objects.append({'source_id': source, 'table': name, 'object_id': identifier,
                                'name': str(row.get(label) or ''), 'attributes': row, 'source_codes': codes,
                                'missing_translation_fields': [k for k, v in cells.items() if isinstance(v, dict) and 'value' not in v]})
            if len(objects) >= limit or page.get('next_page') is None or local_offset >= table_count:
                break
            page_index = page['next_page']
            skip = 0
        total += table_count
    return {'source_id': source, 'origin': config['origin'], 'data_environment': config.get('data_environment', 'unknown'),
            'source_fingerprint': models.fingerprint(source), 'objects': objects, 'total': total,
            'next_offset': offset + len(objects) if offset + len(objects) < total else None,
            'tables': states, 'read_from': 'source', 'source_accessed': True, 'source_requests': calls,
            'read_at': read_times[-1] if read_times else None, 'transaction_snapshot_verified': False}
