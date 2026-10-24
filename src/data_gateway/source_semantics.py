"""Resolve only declared source dictionary bindings and exact object/metric keys."""
class SourceSemantics:
    def __init__(self, backend, schema='SG_DATACENTER'):
        self.backend, self.schema = backend, schema

    def _rows(self, table, filters):
        key = self.schema+'.'+table
        if not any(t.key.casefold()==key.casefold() and t.available for t in self.backend._catalog()):
            return []
        return self.backend.query_records(key, filters=filters, limit=2)['rows']

    def dictionary(self, table, field, value):
        unknown = {'code': value, 'name': None, 'status': 'unresolved'}
        if value is None:
            return unknown
        links = self._rows('SG_META_PROPERTY_DIC', {'TABLE_NAME': table.rsplit('.',1)[-1], 'PROPERTY_NAME': field})
        if len(links)!=1:
            return unknown
        link = links[0]
        target = link['DIC_TABLE_NAME']
        if not target.startswith('SG_DIC_') or link['DIC_CODE']!='CODE' or link['DIC_NAME']!='NAME':
            return unknown
        rows = self._rows(target, {'CODE': str(value)})
        if len(rows)!=1 or rows[0].get('EFFECT_FLAG')!='Y':
            return unknown
        return {'code': value, 'name': rows[0]['NAME'], 'status': 'resolved',
                'source_evidence': {'binding_table': 'SG_META_PROPERTY_DIC', 'source_table': table,
                                    'source_field': field, 'dictionary': target, 'key': {'CODE': value}}}

    def metric(self, object_code, object_name, measurement_id):
        unknown = {'status': 'unresolved', 'name': None, 'unit': None}
        objects = self._rows('SG_META_OBJECT', {'CODE':object_code})
        if len(objects)!=1 or objects[0].get('NAME_ENG')!=object_name or objects[0].get('EFFECT_FLAG')!='Y':
            return unknown
        metrics = self._rows('SG_SYS_MEAS_B', {'OBJ_ID':object_code, 'MEAS_ID':measurement_id})
        if len(metrics)!=1 or any('作废' in str(metrics[0].get(k) or '') for k in ['NAME_CHN','DESCR']):
            return unknown
        metric = metrics[0]
        units = self._rows('SG_DIC_MEASTYPE', {'CODE':str(metric['MEAS_TYPE'])})
        unit = units[0].get('DIMENSION') if len(units)==1 and units[0].get('EFFECT_FLAG')=='Y' else None
        return {'status':'resolved' if unit else 'unit_unresolved', 'name':metric.get('NAME_CHN'),
                'definition':metric.get('DESCR'), 'unit':unit,
                'source_evidence': {'object_code':object_code, 'metric_table':'SG_SYS_MEAS_B',
                    'metric_key':{'OBJ_ID':object_code,'MEAS_ID':measurement_id},
                    'unit_table':'SG_DIC_MEASTYPE','unit_key':metric['MEAS_TYPE']}}
