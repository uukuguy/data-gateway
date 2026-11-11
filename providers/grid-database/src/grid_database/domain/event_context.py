"""Snapshot directory context, explicitly separate from historical event state."""
from grid_database.domain.business import BusinessObjects
from grid_database.domain.source_semantics import SourceSemantics


class EventContext:
    def __init__(self,backend,schema='SG_DATACENTER'):
        self.backend,self.schema=backend,schema
        self.objects=BusinessObjects(backend,schema)
        self.semantics=SourceSemantics(backend,schema)
        self.cache={}

    def _lookup(self,kind,identifier):
        key=(kind,identifier)
        if key in self.cache:return self.cache[key]
        if identifier is None or str(identifier).strip().lower() in {'','null','none'}:
            return {'object':None,'status':'identifier_missing','attributes':{}}
        available,reason=self.objects._availability(kind)
        if not available:
            value={'object':None,'status':'source_unavailable','reason':reason,'attributes':{}}
        else:
            rows=self.backend.query_records(self.objects._table(kind),filters={'ID':identifier},limit=2)['rows']
            value={'object':self.objects._object(kind,rows[0]) if len(rows)==1 else None,
                   'status':'resolved' if len(rows)==1 else 'not_found' if not rows else 'ambiguous',
                   'attributes':rows[0] if len(rows)==1 else {}}
        self.cache[key]=value
        return value

    def resolve(self,event_type,device_id,feeder_id):
        kind='distribution_transformer' if event_type=='transformer_outage' else 'distribution_breaker'
        device=self._lookup(kind,device_id);feeder=self._lookup('feeder',feeder_id)
        attributes=device['attributes']
        state=self.semantics.dictionary(self.objects._table(kind),'RUNNING_STATE',attributes.get('RUNNING_STATE'))
        declared=attributes.get('FEEDER_ID')
        return {'device':device['object'],'device_status':device['status'],
            'feeder':feeder['object'],'feeder_status':feeder['status'],
            'declared_running_state':state,'declared_feeder_id':declared,
            'feeder_consistent_with_catalog':declared==feeder_id if declared and feeder_id else None,
            'historical_state_verified':False,'historical_relationship_verified':False,
            'evidence_scope':'connected directory snapshot, not the event timestamp',
            'source_instance':self.backend.source_id}
