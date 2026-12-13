"""Evidence-bearing semantic views of the physical catalog, not inferred labels."""
import re
from collections import defaultdict
from fnmatch import fnmatchcase
from .database.drivers import Table
from .business import BusinessObjects, OBJECTS, OBJECT_ID_FIELD


def _index_use(indexes):
    """Tell an agent which connected index prefixes can seek, without inferring a query plan."""
    described = []
    for index in indexes:
        columns = [name for name in index.get('columns') or [] if isinstance(name, str) and name]
        described.append({'name': index.get('name'), 'columns': columns, 'unique': index.get('unique'),
                          'usable_leading_prefixes': [columns[:count] for count in range(1, len(columns) + 1)]})
    return {'connected_indexes': described,
            'seek_rule': '只有从第一列开始的连续前缀能用于等值或范围定位。前面的列没有约束时，后面的列不能单独使用。对索引列使用 CAST、SUBSTR、DATE 或其他函数后，这条索引不能用于定位。',
            'group_order_rule': 'GROUP BY 或 ORDER BY 与索引列顺序不一致时，仍可能扫描索引并建立临时树。对全部键计数必须访问所有匹配行。',
            'agent_action': '另行授权的查询服务可按索引前缀构造受控筛选；目录本身不提供数据查询。'}


class SemanticCatalog:
    def __init__(self, backend, mappings=(), published_tools=None, *, objects=None):
        self.objects = objects if objects is not None else BusinessObjects(backend)
        self.backend, self.mappings = backend, mappings
        self.published_tools=None if published_tools is None else set(published_tools)

    def _metadata(self, schema, name, filters=None, query=''):
        """Return observed declarations and a reason when the scan is incomplete."""
        catalog = self.backend._catalog()
        target = next((t for t in catalog if t.schema == schema and t.name == name and t.available), None)
        if target is None:
            # No visible metadata table means there are no declarations, not a truncated search.
            # A listed but unreadable table stays incomplete.
            present = any(t.schema == schema and t.name == name for t in catalog)
            return [], 'unreadable' if present else None
        allowed = {'ID','CODE','NAME_ENG','NAME_CHN','TABLE_NAME_ENG','TABLE_NAME_CHN','NOTES',
            'OBJECT_CODE','EFFECT_FLAG','PROPERTY_NAME_ENG','PROPERTY_NAME_CHN','PROPERTY_NAME',
            'DIC_TABLE_NAME','DIC_CODE','DIC_NAME','DATA_TYPE','DATA_LENGTH','DATA_PRECISION','DATA_SCALE'}
        columns = [c['name'] for c in self.backend.describe_table(target.key)['columns'] if c['name'] in allowed]
        if not columns:
            return [], 'no_visible_columns'
        rows = []
        for offset in range(0, 20000, self.backend.max_rows):
            page = self.backend.query_records(target.key, columns=columns, filters=filters, query=query,
                                             limit=min(self.backend.max_rows, 20000 - offset), offset=offset)
            rows.extend(page['rows'])
            if page['next_offset'] is None:
                return rows, None
            if not page.get('stable_ordering'):
                return rows, 'unstable_ordering'
        return rows, 'scan_limit'

    @staticmethod
    def _definitions(rows):
        return [{k: v for k, v in r.items() if k not in
                 {'CREATE_USER', 'MODIFY_USER', 'CREATE_TIME', 'MODIFY_TIME'}} for r in rows]

    @staticmethod
    def _semantic_status(active, complete):
        if len(active) > 1:
            return 'ambiguous'
        return 'declared' if active and complete else 'unresolved'

    def _summary(self, table, definitions, complete, bindings):
        active = [r for r in definitions if r.get('EFFECT_FLAG') == 'Y']
        registered = [{'object_type': kind, 'name': label, 'find_tool': 'find_business_objects', 'detail_tool': 'get_business_object'}
                      for kind, (label, _, _) in OBJECTS.items()
                      if bindings.get(kind) == table.key]
        mappings = [m.id for m in self.mappings if
                    m.object_table == table.key or
                    re.fullmatch(re.escape(m.table_pattern).replace(r'\{year\}', r'\d{4}'), table.key)]
        return {'table_ref': table.key, 'readable': table.available,
                'estimated_rows': table.row_count, 'row_count_is_exact': False,
                'physical_registered':table.category!='metadata_declaration',
                'data_availability':'readable' if table.available else 'declared_only' if table.category=='metadata_declaration' else 'not_connected',
                'business_definitions': self._definitions(definitions),
                'definitions_complete': complete,
                'semantic_status': self._semantic_status(active, complete),
                'registered_business_objects': registered, 'series_mappings': mappings,
                'source_evidence': {'table': table.schema + '.SG_META_TABLE',
                                    'key': {'TABLE_NAME_ENG': table.name}},
                'business_semantics_verified': False}

    def search(self, query='', limit=20, offset=0, readable_only=False):
        self.backend._page_limits(limit, offset)
        if not isinstance(query, str) or len(query) > 256 or type(readable_only) is not bool:
            raise ValueError('query must be at most 256 characters; readable_only must be boolean')
        catalog = self.backend._catalog()
        bindings = self.objects.registered_tables(catalog)
        definitions_by_key, properties_by_key = defaultdict(list), defaultdict(list)
        gaps = {}
        for schema in sorted({t.schema for t in catalog}):
            definitions, gap = self._metadata(schema,'SG_META_TABLE')
            if gap:
                gaps[schema + '.SG_META_TABLE'] = gap
            for row in definitions:
                if row.get('TABLE_NAME_ENG'):definitions_by_key[(schema,row['TABLE_NAME_ENG'])].append(row)
            if query:
                properties, gap = self._metadata(schema,'SG_META_PROPERTY',query=query)
                if gap:
                    gaps[schema + '.SG_META_PROPERTY'] = gap
                for row in properties:
                    if row.get('TABLE_NAME_ENG'):properties_by_key[(schema,row['TABLE_NAME_ENG'])].append(row)
        tables={(t.schema,t.name):t for t in catalog}
        # A declaration is discoverable evidence, not permission to query nonexistent data.
        for key in set(definitions_by_key)|set(properties_by_key):
            if key not in tables and any(fnmatchcase((key[0]+"."+key[1]).casefold(), p.casefold()) for p in self.backend.allowed_tables):
                tables[key]=Table(key[0],key[1],'',category='metadata_declaration',available=False)
        entries=[];term=query.casefold()
        for key,t in tables.items():
            if readable_only and not t.available:continue
            definitions=definitions_by_key[key]
            item = self._summary(t, definitions, t.schema + '.SG_META_TABLE' not in gaps, bindings)
            text=' '.join([t.key]+[str(r.get(k) or '') for r in definitions for k in ['TABLE_NAME_CHN','NOTES']]+
                          [r['name'] for r in item['registered_business_objects']])
            props=properties_by_key[key]
            matched=[r for r in props if term in ' '.join(str(r.get(k) or '') for k in
                     ['PROPERTY_NAME_ENG','PROPERTY_NAME_CHN','NOTES']).casefold()]
            if term not in text.casefold() and not matched:continue
            item['matched_columns']=[{'name':r.get('PROPERTY_NAME_ENG'),'label':r.get('PROPERTY_NAME_CHN'),
                'notes':r.get('NOTES'),'active':r.get('EFFECT_FLAG')=='Y'} for r in matched[:10]]
            item['matched_column_count']=len(matched)
            item['matched_column_count_is_exact'] = t.schema + '.SG_META_PROPERTY' not in gaps
            item['match_scope']='table_and_columns' if matched and term in text.casefold() else 'columns' if matched else 'table'
            item['next_actions']=[{'tool':'describe_data_table','arguments':{'table':t.key}}]
            exact=term in {t.name.casefold(),t.key.casefold()} if term else False
            entries.append((not exact,not t.available,t.key,item))
        entries.sort(key=lambda x:x[:3])
        return {'tables':[x[3] for x in entries[offset:offset+limit]],'total':len(entries),
                'next_offset':offset+limit if offset+limit<len(entries) else None,
                'metadata_search_complete': not gaps, 'metadata_gaps': gaps,
                'total_is_exact': not gaps, 'readable_only':readable_only,
                'search_scope':['physical_tables','declared_tables','declared_field_names_and_notes'],
                'limitations': (['Metadata scan incomplete. A missing match does not establish absence. '
                                 'Inspect metadata_gaps and describe known table references directly.'] if gaps else []) +
                               ['Declared-only entries have no connected records; inspect readable/data_availability',
                               'Search is literal substring matching, not semantic synonym or full-text inference',
                               'Declared meaning does not verify units, live data or temporal validity']}

    def _resolve(self, table):
        from .errors import ArgumentRejection, unique_table_ref
        legal = 'search_data_catalog 返回的 table_ref。一次搜索不完整时不是全量名单。'
        if not isinstance(table, str) or not table:
            raise ArgumentRejection('必须给出表名。本调用未执行。', path='/table', executed=False, correctable=False, legal_value_source=legal)
        found = [item for item in self.backend._catalog() if table.casefold() in {item.key.casefold(), item.name.casefold()}]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            keys = sorted(item.key for item in found)
            raise ArgumentRejection(
                '表名有歧义，匹配到 ' + '、'.join(keys) + '。本调用未执行。请改用其中完整的 schema.table。',
                path='/table', value=table, executed=False, correctable=False, example=keys, legal_value_source=legal)
        candidates = []
        for schema in sorted({item.schema for item in self.backend._catalog()}):
            name = table[len(schema) + 1:] if table.casefold().startswith((schema + '.').casefold()) else table
            rows, _ = self._metadata(schema, 'SG_META_TABLE', {'TABLE_NAME_ENG': name})
            if not rows:
                rows, _ = self._metadata(schema, 'SG_META_PROPERTY', {'TABLE_NAME_ENG': name})
            if rows:
                candidates.append(Table(schema, name, '', category='metadata_declaration', available=False))
        candidates = [t for t in candidates if any(fnmatchcase(t.key.casefold(), p.casefold()) for p in self.backend.allowed_tables)]
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            keys = sorted(item.key for item in candidates)
            raise ArgumentRejection(
                '表名有歧义，匹配到 ' + '、'.join(keys) + '。本调用未执行。请改用其中完整的 schema.table。',
                path='/table', value=table, executed=False, correctable=False, example=keys, legal_value_source=legal)
        suggestion = unique_table_ref(table, [(item.key, item.name) for item in self.backend._catalog()])
        message = '未知表。本调用未执行。'
        message += f' 未改写请求。唯一接近的表是 {suggestion}。' if suggestion else ' 没有唯一的表名改法。'
        raise ArgumentRejection(
            message, path='/table', value=table, executed=False, correctable=suggestion is not None,
            suggestion=suggestion, legal_value_source=legal)

    def describe(self, table):
        source = self._resolve(table)
        registered=source.category!='metadata_declaration'
        description=self.backend.describe_table(source.key) if registered else {'primary_key':[],'columns':[]}
        definitions, table_gap = self._metadata(source.schema, 'SG_META_TABLE', {'TABLE_NAME_ENG': source.name})
        properties, prop_gap = self._metadata(source.schema, 'SG_META_PROPERTY', {'TABLE_NAME_ENG': source.name})
        links, link_gap = self._metadata(source.schema, 'SG_META_PROPERTY_DIC', {'TABLE_NAME': source.name})
        bindings = self.objects.registered_tables(self.backend._catalog())
        result = self._summary(source, definitions, table_gap is None, bindings)
        if not registered:
            names=sorted({r['PROPERTY_NAME_ENG'] for r in properties if r.get('PROPERTY_NAME_ENG')})
            description['columns']=[{'name':name,'data_type':None,'nullable':None} for name in names]
        result['physical_schema_verified']=registered
        result['connected_indexes']=description.get('connected_indexes',[])
        result['index_use']=_index_use(result['connected_indexes'])
        result['index_information_available']='connected_indexes' in description
        result['source_declared_indexes']=description.get('source_schema',{}).get('source_indexes',[])
        result['primary_key'] = description['primary_key']
        gaps = {source.schema + '.' + name: gap for name, gap in (
            ('SG_META_TABLE', table_gap), ('SG_META_PROPERTY', prop_gap),
            ('SG_META_PROPERTY_DIC', link_gap)) if gap}
        result['object_definitions'] = []
        for code in sorted({r['OBJECT_CODE'] for r in definitions if r.get('OBJECT_CODE')}):
            rows, gap = self._metadata(source.schema, 'SG_META_OBJECT', {'CODE': code})
            if gap:
                gaps[source.schema + '.SG_META_OBJECT'] = gap
            result['object_definitions'].extend(self._definitions(rows))
        result['metadata_gaps'] = gaps
        result['metadata_complete'] = not gaps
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
                                 'target_label_exists':link['DIC_NAME'] in fields,
                                 'source_evidence': {'table': source.schema + '.SG_META_PROPERTY_DIC', 'record': link},
                                 'cardinality_verified': False, 'historical_validity_verified': False})
            result['columns'].append({**column, 'business_definitions': self._definitions(field_defs),
                'definitions_complete': prop_gap is None,
                'semantic_status': self._semantic_status(active, prop_gap is None),
                'declared_links': declared, 'gateway_relations': [
                    {'relation':relation, 'target_field':OBJECT_ID_FIELD, 'target_object_types':list(targets),
                     'target_tables':[bindings.get(t, self.objects._table(t)) for t in targets],
                     'source_evidence':{'kind':'registered_business_rule','object_type':kind,'field':field},
                     'cardinality_verified':False}
                    for kind, (_, _, relations) in OBJECTS.items()
                    if bindings.get(kind) == source.key
                    for relation,field,targets in relations if field==column['name']], 'unit': None, 'unit_status': 'not_normalized',
                'source_evidence': {'table': source.schema + '.SG_META_PROPERTY',
                                    'key': {'TABLE_NAME_ENG': source.name, 'PROPERTY_NAME_ENG': column['name']}}})
        mapped=[m for m in self.mappings if m.id in result['series_mappings']]
        result['storage_layout']=[{'mapping':m.id,'record_layout':'wide_bucket' if m.value_columns else 'long_sample',
            'object_field':m.object_column,'measurement_field':m.measurement_column,'time_field':m.time_column,
            'source_field':m.source_column,'timezone':m.timezone,'sample_seconds':m.sample_seconds,'bucket_seconds':m.bucket_seconds,
            'value_columns':m.value_columns,'recommended_tool':'query_database_series',
            'warning':'A stored bucket row is not one sample; do not average V columns or treat bucket count as sample count'} for m in mapped]
        result['next_actions'] = []
        result['data_access'] = {'source_instance': self.backend.source_id, 'table_ref': source.key,
            'directory_only': True, 'direct_database_credentials_provided': False}
        result['limitations'] = ['Directory and declared semantics only; no measurement coverage inferred',
            'Declared links do not establish cardinality, historical validity or permission to query another service']
        if gaps:
            result['limitations'].append('Incomplete declarations. Inspect metadata_gaps before relying on field meanings or links.')
        return result
