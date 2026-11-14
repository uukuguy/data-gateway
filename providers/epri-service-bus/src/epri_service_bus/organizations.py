"""Organization navigation backed by OrgModel and the bus-only directory index."""
from data_gateway.contracts import gap
from .measurement import SourceError

TABLES = {'dispatch': ('SG_ORG_DCC_B','调度机构'), 'grid_company': ('SG_ORG_GRIDCOM_B','电网公司')}


class Organizations:
    def __init__(self, models):
        self.models=models

    def _table(self, source, kind):
        if kind not in TABLES:raise ValueError('organization_type must be dispatch or grid_company')
        table,label=TABLES[kind]
        config=self.models._source(source)
        definition=config['tables'].get(table)
        if not definition or not definition['service'].endswith('.OrgModel'):
            raise ValueError('Organization table is not configured for OrgModel in this source')
        return table,label,definition

    def find(self, source, query='', organization_type='dispatch', parent_id=None, limit=20, offset=0, source_lookup=False):
        table,label,definition=self._table(source,organization_type)
        filters=[]
        if parent_id is not None:
            if 'PARENT_ID' not in definition['columns']:raise ValueError('Parent relationship is not configured for this organization type')
            filters=[{'field':'PARENT_ID','op':'eq','value':parent_id}]
        data=self.models.search(source,query=query,table=table,filters=filters,limit=limit,offset=offset,exclude_id=parent_id,source_lookup=source_lookup)
        data['organizations']=data.pop('objects')
        data.update(organization_type=organization_type,organization_type_label=label,
                    hierarchy_available='PARENT_ID' in definition['columns'],
                    refresh_tool='refresh_bus_catalog',detail_tool='get_bus_organization')
        return data

    def _read(self, source, table, identifier):
        page=self.models.query(source,table,filters=[{'field':'ID','op':'eq','value':identifier}],page_size=1)
        if len(page['rows'])>1:raise SourceError('source_protocol_error','Organization ID returned multiple rows')
        if page['rows']:
            row=page['rows'][0];cells=page['source_cells'][0]
            codes={k:(v.get('code') if isinstance(v,dict) else v) for k,v in cells.items()}
            if str(codes.get('ID',row.get('ID')))!=identifier:
                raise SourceError('source_protocol_error','Organization source returned a different ID')
            return row,codes,page
        return None,{},page

    def get(self, source, organization_id, organization_type='dispatch', include_parent=True):
        table,label,definition=self._table(source,organization_type)
        if not isinstance(organization_id,str) or not 1<=len(organization_id)<=256:raise ValueError('A sourced organization ID is required')
        if type(include_parent) is not bool:raise ValueError('include_parent must be boolean')
        organization,codes,page=self._read(source,table,organization_id)
        data={k:page[k] for k in ('source_id','origin','source_fingerprint','service','table','read_at','transaction_snapshot_verified')}
        data.update(found=organization is not None,organization_type=organization_type,organization_type_label=label,
                    organization=organization,source_codes=codes,parent=None,parent_source_codes={},
                    hierarchy_available='PARENT_ID' in definition['columns'],parent_state='not_requested',
                    read_from='service_bus',source_accessed=True,source_requests=1,_gaps=[])
        if organization is None:return data
        if data['hierarchy_available']:
            data['children_lookup']={'tool':'find_bus_organizations','arguments':{'source':source,'organization_type':organization_type,'parent_id':organization_id}}
        if not include_parent:return data
        if not data['hierarchy_available']:
            data['parent_state']='not_configured'
            return data
        parent=codes.get('PARENT_ID')
        if not isinstance(parent,str) or not parent:
            data['parent_state']='not_provided_by_source'
        elif parent==organization_id:
            data['parent_state']='self_reference'
            # Some source trees use a self-parent root convention; preserve it without inferring a business root.
        else:
            data['source_requests']+=1
            try:
                found,parent_codes,_=self._read(source,table,parent)
                data.update(parent=found,parent_source_codes=parent_codes,parent_state='found' if found else 'not_found')
                if found is None:data['_gaps'].append(gap('organization_parent_not_found','Source parent code has no matching organization'))
            except SourceError as error:
                data['parent_state']='unavailable'
                data['_gaps'].append(gap('organization_parent_unavailable','Organization loaded, but the source parent lookup failed',source_reason=error.reason))
        return data
