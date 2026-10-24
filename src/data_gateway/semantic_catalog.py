"""Evidence-bearing semantic views of the physical catalog, not inferred labels."""
import re
from .business import OBJECTS


class SemanticCatalog:
    def __init__(self, backend, mappings=()):
        self.backend, self.mappings = backend, mappings

    def _metadata(self, schema, name, filters=None):
        target = next((t for t in self.backend._catalog()
                       if t.schema == schema and t.name == name and t.available), None)
        if target is None:
            return [], False
        rows = []
        for offset in range(0, 20000, self.backend.max_rows):
            page = self.backend.query_records(target.key, filters=filters,
                                             limit=self.backend.max_rows, offset=offset)
            rows.extend(page['rows'])
            if page['next_offset'] is None:
                return rows, True
        return rows, False

    @staticmethod
    def _definitions(rows):
        return [{k: v for k, v in r.items() if k not in
                 {'CREATE_USER', 'MODIFY_USER', 'CREATE_TIME', 'MODIFY_TIME'}} for r in rows]

    def _summary(self, table, definitions):
        active = [r for r in definitions if r.get('EFFECT_FLAG') == 'Y']
        registered = [{'object_type': kind, 'name': label, 'find_tool': 'find_business_objects', 'detail_tool': 'get_business_object'}
                      for kind, (label, name, _) in OBJECTS.items()
                      if table.schema == 'SG_DATACENTER' and table.name == name]
        mappings = [m.id for m in self.mappings if
                    m.object_table == table.key or
                    re.fullmatch(re.escape(m.table_pattern).replace(r'\{year\}', r'\d{4}'), table.key)]
        return {'table_ref': table.key, 'readable': table.available,
                'estimated_rows': table.row_count, 'row_count_is_exact': False,
                'business_definitions': self._definitions(definitions),
                'semantic_status': 'declared' if len(active) == 1 else 'ambiguous' if len(active) > 1 else 'unresolved',
                'registered_business_objects': registered, 'series_mappings': mappings,
                'source_evidence': {'table': table.schema + '.SG_META_TABLE',
                                    'key': {'TABLE_NAME_ENG': table.name}},
                'business_semantics_verified': False}

    def search(self, query='', limit=20, offset=0):
        self.backend._page_limits(limit, offset)
        if not isinstance(query, str) or len(query) > 256:
            raise ValueError('query must be at most 256 characters')
        catalog = self.backend._catalog()
        by_schema, complete = {}, True
        for schema in {t.schema for t in catalog}:
            definitions, finished = self._metadata(schema, 'SG_META_TABLE')
            by_schema[schema] = definitions
            complete &= finished
        entries = []
        for t in catalog:
            definitions = [r for r in by_schema[t.schema] if r['TABLE_NAME_ENG'] == t.name]
            item = self._summary(t, definitions)
            text = ' '.join([t.key] + [str(r.get(k) or '') for r in definitions for k in ['TABLE_NAME_CHN', 'NOTES']] +
                            [r['name'] for r in item['registered_business_objects']])
            if query.casefold() in text.casefold():
                entries.append(item)
        entries.sort(key=lambda x: x['table_ref'])
        return {'tables': entries[offset:offset+limit], 'total': len(entries),
                'next_offset': offset+limit if offset+limit < len(entries) else None,
                'metadata_search_complete': complete,
                'limitations': ['Search covers physical readable/cataloged tables, not every metadata-only declaration',
                               'Declared meaning is evidence; it does not verify units, live data or temporal validity']}

    def describe(self, table):
        source = self.backend._table(table)
        description = self.backend.describe_table(source.key)
        definitions, table_complete = self._metadata(source.schema, 'SG_META_TABLE', {'TABLE_NAME_ENG': source.name})
        properties, prop_complete = self._metadata(source.schema, 'SG_META_PROPERTY', {'TABLE_NAME_ENG': source.name})
        links, link_complete = self._metadata(source.schema, 'SG_META_PROPERTY_DIC', {'TABLE_NAME': source.name})
        result = self._summary(source, definitions)
        result['primary_key'] = description['primary_key']
        result['metadata_complete'] = table_complete and prop_complete and link_complete
        result['object_definitions'] = []
        for code in sorted({r['OBJECT_CODE'] for r in definitions if r.get('OBJECT_CODE')}):
            rows, _ = self._metadata(source.schema, 'SG_META_OBJECT', {'CODE': code})
            result['object_definitions'].extend(self._definitions(rows))
        result['columns'] = []
        for column in description['columns']:
            field_defs = [r for r in properties if r['PROPERTY_NAME_ENG'] == column['name']]
            active = [r for r in field_defs if r.get('EFFECT_FLAG') == 'Y']
            declared = []
            for link in links:
                if link['PROPERTY_NAME'] != column['name']:
                    continue
                ref = source.schema + '.' + str(link['DIC_TABLE_NAME'])
                target = next((t for t in self.backend._catalog() if t.key == ref), None)
                fields = {c['name'] for c in self.backend.describe_table(ref)['columns']} if target else set()
                declared.append({'target_table': ref, 'target_key': link['DIC_CODE'], 'target_label': link['DIC_NAME'],
                                 'target_readable': bool(target and target.available),
                                 'target_key_exists': link['DIC_CODE'] in fields,
                                 'source_evidence': {'table': source.schema + '.SG_META_PROPERTY_DIC', 'record': link},
                                 'cardinality_verified': False, 'historical_validity_verified': False})
            result['columns'].append({**column, 'business_definitions': self._definitions(field_defs),
                'semantic_status': 'declared' if len(active) == 1 else 'ambiguous' if len(active) > 1 else 'unresolved',
                'declared_links': declared, 'gateway_relations': [
                    {'relation':relation, 'target_object_types':list(targets),
                     'target_tables':[source.schema+'.'+OBJECTS[t][1] for t in targets],
                     'source_evidence':{'kind':'registered_business_rule','object_type':kind,'field':field},
                     'cardinality_verified':False}
                    for kind, (_, table_name, relations) in OBJECTS.items()
                    if source.schema=='SG_DATACENTER' and source.name==table_name
                    for relation,field,targets in relations if field==column['name']], 'unit': None, 'unit_status': 'not_normalized',
                'source_evidence': {'table': source.schema + '.SG_META_PROPERTY',
                                    'key': {'TABLE_NAME_ENG': source.name, 'PROPERTY_NAME_ENG': column['name']}}})
        result['limitations'] = ['Exact table/field bindings only; no cross-year or name-based semantic inheritance',
                                'Unit notes are retained as evidence, not automatically parsed or converted',
                                'Declared links may be ambiguous; validate cardinality before joining']
        return result
