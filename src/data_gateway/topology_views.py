"""Optional display projections. Groups never change the electrical model."""
from collections import defaultdict
import hashlib
import json


def topology_view(model,source_id,level=None,selected_object_id=None,node_offset=0,edge_offset=0,
                  limit=200,expected_view_ref=None):
    if level not in {None,'region','station','equipment'}:raise ValueError('Unknown topology display level')
    if type(limit) is not int or not 1<=limit<=1000 or any(type(x) is not int or x<0 for x in [node_offset,edge_offset]):
        raise ValueError('limit must be 1..1000; offsets must be nonnegative integers')
    raw=model['source_records'];equipment=raw['equipment'];stations={r['ID']:r for r in raw['stations']}
    lines=raw['lines'];links={r['ID']:r for r in raw['topology']};kv={b['id']:b['vn_kv'] for b in model['buses']}
    selected_station=None;selected_device=None
    if selected_object_id:
        if selected_object_id.startswith('station:'):
            selected_station=selected_object_id.split(':',1)[1]
            if selected_station not in stations:raise ValueError('Selected station is not in the resolved source scope')
        else:selected_device=selected_object_id
    if level=='station' and selected_station is None:raise ValueError('Station level requires a station:<source ID> selection')
    nodes={};edges={};boundary=set();gaps=[]
    def node(identifier,kind,label=None,**attributes):
        nodes[identifier]={'id':identifier,'kind':kind,'label':label or identifier,**attributes}
    def edge(identifier,a,b,kind,**attributes):
        edges[identifier]={'id':identifier,'source':a,'target':b,'kind':kind,**attributes}
    def ns(identifier):
        row=links.get(identifier,{})
        return sorted({str(row[k]) for k in ['FIRST_NODE_ID','SECOND_NODE_ID'] if row.get(k) and set(str(row[k]))!={'0'}})
    chosen_lines=[r for r in lines if selected_station is None or selected_station in {r.get('START_ST_ID'),r.get('END_ST_ID')}]
    if selected_device and selected_device.startswith('line:'):
        chosen_lines=[r for r in chosen_lines if 'line:'+r['ID']==selected_device]
    if selected_device and not selected_device.startswith('line:'):chosen_lines=[]
    if level=='station':node('station:'+selected_station,'station',stations[selected_station].get('NAME'),source_id=selected_station)
    terminals_by_line=defaultdict(list)
    for terminal in raw['terminals']:terminals_by_line[terminal.get('LINE_ID')].append(terminal)
    used_stations=set()
    for row in chosen_lines:used_stations.update(x for x in [row.get('START_ST_ID'),row.get('END_ST_ID')] if x)
    for rows in equipment.values():
        used_stations.update(r['ST_ID'] for r in rows if r.get('ST_ID') and (selected_station is None or r.get('ST_ID')==selected_station))
    if selected_station:used_stations.add(selected_station)
    if level=='region':
        for identifier in sorted(used_stations):
            row=stations.get(identifier,{});ref='station:'+identifier;external=identifier not in stations
            node(ref,'station',row.get('NAME'),source_id=identifier,boundary=external,
                 expand={'level':'station','selected_object_id':ref} if not external else None)
            if external:boundary.add(ref)
        for row in chosen_lines:
            a,b=row.get('START_ST_ID'),row.get('END_ST_ID')
            if not a or not b:gaps.append({'id':row['ID'],'reason':'line_station_missing'});continue
            edge('line:'+row['ID'],'station:'+a,'station:'+b,'source_line',source_id=row['ID'],
                 expand={'level':'equipment','selected_object_id':'line:'+row['ID']})
    else:
        def connection(n):
            ref='node:'+n
            if ref not in nodes:node(ref,'connection_node',source_id=n,voltage_kv=kv.get(n),missing_voltage=n not in kv)
            return ref
        selected_seen=False
        for row in chosen_lines:
            ref='line:'+row['ID']
            if selected_device==ref:selected_seen=True
            node(ref,'line',row.get('NAME'),source_id=row['ID'])
            if selected_station and any(row.get(k)!=selected_station for k in ['START_ST_ID','END_ST_ID']):boundary.add(ref)
            for end in terminals_by_line[row['ID']]:
                end_ref='terminal:'+end['ID'];external=selected_station is not None and end.get('ST_ID')!=selected_station
                node(end_ref,'terminal',end.get('NAME'),source_id=end['ID'],station_id=end.get('ST_ID'),boundary=external)
                edge(ref+':'+end_ref,ref,end_ref,'line_terminal')
                for n in ns(end['ID']):edge(end_ref+':node:'+n,end_ref,connection(n),'source_connection')
                if external:boundary.add(end_ref)
        allowed_parents=set()
        if selected_device and selected_device.startswith('transformers:'):allowed_parents.add(selected_device.split(':',1)[1])
        for kind,rows in equipment.items():
            for row in rows:
                ref=kind+':'+row['ID']
                if selected_station and row.get('ST_ID')!=selected_station:continue
                if selected_device and ref!=selected_device and not (kind=='windings' and row.get('TRANSFM_ID') in allowed_parents):continue
                if ref==selected_device:selected_seen=True
                node(ref,kind,row.get('NAME'),source_id=row['ID'],station_id=row.get('ST_ID'),
                     expand={'level':'equipment','selected_object_id':ref})
                connection_nodes=ns(row['ID'])
                if not connection_nodes and kind!='transformers':gaps.append({'id':ref,'reason':'device_topology_missing'})
                for n in connection_nodes:edge(ref+':node:'+n,ref,connection(n),'source_connection')
                if kind=='windings' and row.get('TRANSFM_ID'):
                    parent='transformers:'+row['TRANSFM_ID']
                    if parent not in nodes:node(parent,'transformers',source_id=row['TRANSFM_ID'])
                    edge(parent+':'+ref,parent,ref,'winding_membership')
                if level=='station':
                    values=sorted({kv[n] for n in connection_nodes if n in kv})
                    voltage=values[0] if len(values)==1 else None
                    group='voltage:'+selected_station+':'+str(voltage)
                    if group not in nodes:node(group,'voltage_level',str(voltage)+' kV' if voltage else '未核准电压层',
                        parent_id='station:'+selected_station,voltage_kv=voltage,
                        expand={'level':'equipment','selected_object_id':'station:'+selected_station})
                    nodes[ref]['parent_id']=group
        if selected_device and not selected_seen:raise ValueError('Selected object is not present in this source scope')
        if level=='station':
            # Connections remain available through expansion; station view displays voltage groups and devices.
            hidden={k for k,n in nodes.items() if n['kind']=='connection_node'}
            nodes={k:n for k,n in nodes.items() if k not in hidden}
            edges={k:e for k,e in edges.items() if e['source'] not in hidden and e['target'] not in hidden}
    node_list=sorted(nodes.values(),key=lambda x:x['id']);edge_list=sorted(edges.values(),key=lambda x:x['id'])
    fingerprint={'source':source_id,'revision':model.get('source_identity',model['source_snapshot']),
                 'selection':model['selection'],'scope':model['scope'],'level':level,'selected':selected_object_id,'version':'display-view-v1'}
    ref=hashlib.sha256(json.dumps(fingerprint,sort_keys=True).encode()).hexdigest()
    if expected_view_ref is not None and expected_view_ref!=ref:raise ValueError('Topology source or selection changed; restart paging')
    return {'view_ref':ref,'source_instance':source_id,'scope':model['scope'],'selection':model['selection'],
            'level':level,'selected_object_id':selected_object_id,'display_grouping_only':level is not None,
            'electrical_equivalence_performed':False,'source_snapshot':model['source_snapshot'],
            'nodes':node_list[node_offset:node_offset+limit],'edges':edge_list[edge_offset:edge_offset+limit],
            'total_nodes':len(node_list),'total_edges':len(edge_list),'node_offset':node_offset,'edge_offset':edge_offset,
            'next_node_offset':node_offset+limit if node_offset+limit<len(node_list) else None,
            'next_edge_offset':edge_offset+limit if edge_offset+limit<len(edge_list) else None,
            'boundary_object_ids':sorted(boundary),'gaps':gaps,'source_gaps':model['quality']['blocking_reasons'],
            'paging_note':'Page nodes and edges independently with expected_view_ref. Edge endpoints may be on another page; totals are never truncated.'}
