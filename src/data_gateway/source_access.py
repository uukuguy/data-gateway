"""Source metadata and explicit-key measurement access, independent of business views."""
from data_gateway.contracts import result, gap
from data_gateway.source_errors import SourceError
from .source_metadata import CSVMetadataProvider, select_table, filter_rows

class SourceAccess:
    def __init__(self, config, root, provider=None):
        self.config = config
        self.provider = provider or (CSVMetadataProvider(config,root) if config else None)

    def snapshot(self, refresh=False):
        if self.provider is None:
            raise SourceError('metadata_not_connected','Source metadata is not configured')
        return self.provider.snapshot(refresh)

    def provenance(self, snapshot):
        return {'metadata_origin':snapshot.origin, 'metadata_snapshot':snapshot.version,
                'measurement_availability_verified':False}

    def tables(self, refresh=False):
        try:
            s=self.snapshot(refresh)
        except SourceError as e:
            return result('unavailable',gaps=[gap(e.reason,str(e))])
        tables=[]
        for table in s.tables.values():
            item={k:v for k,v in table.items() if k!='rows'}
            item['metadata_only']=True
            tables.append(item)
        return result('ok',{'tables':tables},provenance=self.provenance(s))

    def query(self, table, query='', filters=None, limit=20, offset=0):
        if type(limit) is not int or type(offset) is not int or not 1<=limit<=100 or offset<0:
            raise ValueError('limit must be 1..100 and offset must be nonnegative')
        try:
            s=self.snapshot()
        except SourceError as e:
            return result('unavailable',gaps=[gap(e.reason,str(e))])
        source=select_table(s,table);rows=filter_rows(source,query,filters)
        return result('ok',{'table':table,'columns':source['columns'],'primary_key':source['primary_key'],'lookup_key_fields':source['lookup_key_fields'],
                           'rows':rows[offset:offset+limit],'total':len(rows),
                           'next_offset':offset+limit if offset+limit<len(rows) else None},
                      provenance={**self.provenance(s),'source_table':table,'source_revision':source.get('revision') or source.get('sha256')},
                      calculation={'operation':'source_metadata_query','measurement_availability_verified':False})
