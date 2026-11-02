"""Inactive native equipment structures. No inferred winding impedances or switch positions."""
from collections import Counter, defaultdict
import json


def select_equipment(model):
    raw=model['source_records'];equipment=raw['equipment']
    links={r['ID']:r for r in raw['topology']}
    buses={r['id']:r for r in model['buses']}
    def nodes(identifier):
        row=links.get(identifier,{})
        values={str(row[f]) for f in ['FIRST_NODE_ID','SECOND_NODE_ID'] if row.get(f) and set(str(row[f]))!={'0'}}
        return sorted(values) if values and values<=buses.keys() else []
    selected={k:[] for k in ['transformers2','transformers3','generators','loads','switches','busbars']}
    omitted=Counter()
    by_parent=defaultdict(list)
    for winding in equipment.get('windings',[]):by_parent[winding.get('TRANSFM_ID')].append(winding)
    for parent in equipment.get('transformers',[]):
        windings=by_parent[parent['ID']]
        ns=[nodes(w['ID']) for w in windings]
        if len(windings) not in {2,3} or any(len(n)!=1 for n in ns):
            omitted['transformer_winding_connections_incomplete']+=1;continue
        terminals=[n[0] for n in ns]
        if len(set(terminals))!=len(terminals):
            omitted['transformer_windings_share_node']+=1;continue
        # Voltage ordering identifies structural ports only. Rated values/ratio remain unknown.
        terminals.sort(key=lambda n:(-buses[n]['vn_kv'],n))
        if len({buses[n]['vn_kv'] for n in terminals})!=len(terminals):
            omitted['transformer_winding_voltage_roles_ambiguous']+=1;continue
        selected['transformers'+str(len(windings))].append({'id':parent['ID'],'nodes':terminals})
    for kind in ['generators','loads','busbars','breakers','disconnectors']:
        for row in equipment.get(kind,[]):
            ns=nodes(row['ID']);required=2 if kind in {'breakers','disconnectors'} else 1
            if len(ns)!=required:
                omitted[kind+'_connections_incomplete']+=1;continue
            if kind in {'breakers','disconnectors'} and len({buses[n]['vn_kv'] for n in ns})!=1:
                omitted['switch_voltage_mismatch']+=1;continue
            selected['switches' if kind in {'breakers','disconnectors'} else kind].append({'id':row['ID'],'nodes':ns})
    if equipment.get('ground_disconnectors'):omitted['ground_disconnectors_not_bus_connections']+=len(equipment['ground_disconnectors'])
    return selected,omitted


def add_equipment(net,model,target_format,bus_indices=None):
    selected,omitted=select_equipment(model)
    nan=float('nan');inf=float('inf')
    if target_format=='pandapower':
        import pandapower as pp
        indices=bus_indices
        two=selected['transformers2']
        if two:
            pp.create_transformers_from_parameters(net,
                hv_buses=[indices[r['nodes'][0]] for r in two],lv_buses=[indices[r['nodes'][1]] for r in two],
                sn_mva=nan,vn_hv_kv=nan,vn_lv_kv=nan,vkr_percent=nan,vk_percent=nan,pfe_kw=nan,
                i0_percent=nan,shift_degree=nan,in_service=False,source_id=[r['id'] for r in two],
                gateway_parameter_quality='unverified',gateway_state='unknown')
        for row in selected['transformers3']:
            native_index=pp.create_transformer3w_from_parameters(net,*[indices[n] for n in row['nodes']],
                vn_hv_kv=nan,vn_mv_kv=nan,vn_lv_kv=nan,sn_hv_mva=nan,sn_mv_mva=nan,sn_lv_mva=nan,
                vk_hv_percent=nan,vk_mv_percent=nan,vk_lv_percent=nan,
                vkr_hv_percent=nan,vkr_mv_percent=nan,vkr_lv_percent=nan,pfe_kw=nan,i0_percent=nan,
                shift_mv_degree=nan,shift_lv_degree=nan,in_service=False,source_id=row['id'],
                gateway_parameter_quality='unverified',gateway_state='unknown')
            # pandapower 3.4.0 ignores custom kwargs in the three-winding constructor.
            net.trafo3w.loc[native_index, 'source_id'] = row['id']
            net.trafo3w.loc[native_index, 'gateway_parameter_quality'] = 'unverified'
            net.trafo3w.loc[native_index, 'gateway_state'] = 'unknown'
        for kind,create in [('generators',pp.create_sgens),('loads',pp.create_loads)]:
            rows=selected[kind]
            if rows:create(net,buses=[indices[r['nodes'][0]] for r in rows],p_mw=nan,q_mvar=nan,
                           in_service=False,source_id=[r['id'] for r in rows],gateway_state='unknown')
        rows=selected['switches']
        if rows:pp.create_switches(net,buses=[indices[r['nodes'][0]] for r in rows],
            elements=[indices[r['nodes'][1]] for r in rows],et='b',closed=False,z_ohm=nan,
            source_id=[r['id'] for r in rows],gateway_state='unknown',gateway_note='Open is a protective serialization state, not an observed switch position')
        ids=defaultdict(list)
        for row in selected['busbars']:ids[row['nodes'][0]].append(row['id'])
        net.bus['source_busbar_ids']=[json.dumps(ids.get(r['id'],[])) for r in model['buses']]
        counts={'transformers2':len(net.trafo),'transformers3':len(net.trafo3w),
                'generators':len(net.sgen),'loads':len(net.load),'switches':len(net.switch),
                'busbar_references':len(selected['busbars'])}
    else:
        for kind,component in [('generators','Generator'),('loads','Load')]:
            rows=selected[kind]
            if rows:
                args={'bus':[r['nodes'][0] for r in rows],'p_set':inf,'q_set':inf,'active':False,
                      'source_id':[r['id'] for r in rows],'gateway_state':'unknown'}
                if kind=='generators':args['p_nom']=inf
                net.add(component,[r['id'] for r in rows],**args)
        rows=selected['transformers2']
        if rows:net.add('Transformer',[r['id'] for r in rows],bus0=[r['nodes'][0] for r in rows],
            bus1=[r['nodes'][1] for r in rows],s_nom=inf,r=inf,x=inf,b=inf,g=inf,tap_ratio=inf,
            phase_shift=inf,active=False,source_id=[r['id'] for r in rows],gateway_state='unknown')
        if selected['transformers3']:omitted['three_winding_not_equivalenced']+=len(selected['transformers3'])
        rows=selected['switches']
        if rows:net.add('Link',['switch:'+r['id'] for r in rows],bus0=[r['nodes'][0] for r in rows],
            bus1=[r['nodes'][1] for r in rows],p_nom=inf,efficiency=inf,active=False,
            source_id=[r['id'] for r in rows],gateway_state='unknown',
            gateway_representation='switch_topology_only_not_electrical_equivalent')
        ids=defaultdict(list)
        for row in selected['busbars']:ids[row['nodes'][0]].append(row['id'])
        net.buses['source_busbar_ids']=[json.dumps(ids.get(r['id'],[])) for r in model['buses']]
        counts={'transformers2':len(net.transformers),'transformers3':0,'generators':len(net.generators),
                'loads':len(net.loads),'switches':len(net.links),'busbar_references':len(selected['busbars'])}
    return counts,dict(omitted)
