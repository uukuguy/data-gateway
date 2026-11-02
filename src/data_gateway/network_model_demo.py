"""Explicit, provenance-bearing demo scenarios; no operating data is inferred."""
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
from importlib.metadata import version
import os

from .network_model_equipment import select_equipment


def load_profile(path):
    profile=json.loads(Path(path).read_text())
    if profile['switch_policy']!='assume_closed_same_voltage' or profile['ground_switch_policy']!='assume_open':
        raise ValueError('Unsupported demonstration switch policy')
    for k,v in profile.items():
        if isinstance(v,(float,int)) and (not math.isfinite(v) or v<0):raise ValueError('Invalid demo profile value: '+k)
    for k in ['base_mva','line_x_pu','transformer_x_pu','branch_rating_mva','load_per_bus_mw','vm_pu']:
        if profile[k]<=0:raise ValueError('Positive demo profile value required: '+k)
    return profile


class Union:
    def __init__(self,ids):self.parent={x:x for x in ids}
    def root(self,x):
        while self.parent[x]!=x:
            self.parent[x]=self.parent[self.parent[x]];x=self.parent[x]
        return x
    def join(self,a,b):
        a,b=self.root(a),self.root(b)
        if a!=b:self.parent[max(a,b)]=min(a,b)


def prepare_demo(source,profile,scenario=None,parameters=None,strict=False):
    from .model_scenario import normalize_scenario,apply_scenario,validate_source_references
    from .network_model_parameters import convert_parameters
    scenario=normalize_scenario(scenario)
    validate_source_references(source,scenario)
    parameters=parameters or convert_parameters(source,scenario,profile["frequency_hz"])
    parameter_issue_ids={g['id'] for g in parameters['issues'] if not (strict and g['code']=='line_rating_missing_or_invalid')}
    states={r["id"]:r["closed"] for r in (scenario or {}).get("switches",[])}
    equipment_states={r["id"]:r["in_service"] for r in (scenario or {}).get("equipment",[])}
    buses={b['id']:b for b in source['buses']};union=Union(buses)
    equipment=source['source_records']['equipment']
    links={r['ID']:r for r in source['source_records']['topology']}
    assumptions=[];omitted=[]
    def assume(kind,identifier,field,value,reason):
        assumptions.append({'object_type':kind,'source_id':identifier,'field':field,'value':value,'reason':reason,'origin':'demo_assumption'})
    for kind in ['breakers','disconnectors','ground_disconnectors']:
        for row in equipment.get(kind,[]):
            identifier=row['ID'];link=links.get(identifier,{})
            ns=sorted({str(link[f]) for f in ['FIRST_NODE_ID','SECOND_NODE_ID'] if link.get(f) and set(str(link[f]))!={'0'}})
            if kind=='ground_disconnectors':
                if states.get(identifier):raise ValueError('Closed grounding switch cannot be energized: '+identifier)
                if identifier in states:continue
                assume(kind,identifier,'ground_switch_state','open','No observed position; never merge a grounding device');continue
            if identifier in states and not states[identifier]:continue
            if len(ns)!=2 or not set(ns)<=buses.keys():
                omitted.append({'id':identifier,'kind':kind,'reason':'switch_connection_incomplete'});continue
            if buses[ns[0]]['vn_kv']!=buses[ns[1]]['vn_kv']:
                omitted.append({'id':identifier,'kind':kind,'reason':'switch_voltage_mismatch'});continue
            union.join(*ns)
            if identifier not in states:assume(kind,identifier,'switch_state','closed','Explicit demo policy, not an observed position')
    node_map={n:union.root(n) for n in sorted(buses)}
    groups=defaultdict(list)
    for n,r in node_map.items():groups[r].append(n)
    out_buses=[{'id':r,'vn_kv':buses[r]['vn_kv'],'source_node_ids':ns} for r,ns in sorted(groups.items())]
    out_lines=[]
    for row in source['lines']:
        if not equipment_states.get(row['id'],True) or str(row.get('source',{}).get('SYS_FLAG',''))=='1':
            omitted.append({'id':row['id'],'kind':'line','reason':'out_of_service'});continue
        if row['id'] not in equipment_states:assume('line',row['id'],'in_service',True,'Demo active branch; no supplied operating state')
        a,b=node_map[row['from_node']],node_map[row['to_node']]
        if a==b:
            omitted.append({'id':row['id'],'kind':'line','reason':'within_assumed_bus'});continue
        if buses[a]['vn_kv']!=buses[b]['vn_kv']:
            omitted.append({'id':row['id'],'kind':'line','reason':'line_voltage_mismatch'});continue
        converted=parameters['lines'].get(row['id'],{})
        if row['id'] not in parameter_issue_ids:
            out_lines.append({**converted,'s_nom_mva':converted.get('s_nom_mva'),'from_node':a,'to_node':b});continue
        zbase=buses[a]['vn_kv']**2/profile['base_mva']
        raw=row.get('electrical_parameters',{})
        length=_positive(row['source'].get('LENGTH'))
        if length is None:
            length=1.;assume('line',row['id'],'length_km',length,'Source length missing/invalid')
        r=converted.get('r_ohm');x=converted.get('x_ohm');c=_positive(raw.get('C_UF'),allow_zero=True)
        # Only C_UF explicitly identifies whole-line capacitance.
        if r is None:r=profile['line_r_pu']*zbase;assume('line',row['id'],'r_ohm',r,'Source total resistance absent/invalid')
        if x is None:x=profile['line_x_pu']*zbase;assume('line',row['id'],'x_ohm',x,'Source total reactance absent/invalid')
        if c is None:
            c_nf=profile['line_c_nf_per_km'];assume('line',row['id'],'c_nf_per_km',c_nf,'Source capacitance missing or unverified')
        else:
            # C_UF is total microfarads; native pandapower expects nF/km.
            c_nf=c*1000/length
        rating=converted.get('s_nom_mva')
        if rating is None:
            rating=profile['branch_rating_mva'];assume('line',row['id'],'s_nom_mva',rating,'Demonstration rating, not a source thermal limit')
        out_lines.append({'id':row['id'],'from_node':a,'to_node':b,'length_km':length,
                          'r_ohm':r,'x_ohm':x,'c_nf_per_km':c_nf,'s_nom_mva':rating})
    selected,_=select_equipment(source);transformers=[]
    disabled_transformers={r['ID'] for r in equipment.get('transformers',[]) if str(r.get('SYS_FLAG',''))=='1'}
    for kind in ['transformers2','transformers3']:
        for row in selected[kind]:
            if not equipment_states.get(row['id'],True) or row['id'] in disabled_transformers:
                omitted.append({'id':row['id'],'kind':kind,'reason':'out_of_service'});continue
            if row['id'] not in equipment_states:assume(kind,row['id'],'in_service',True,'Demo active transformer; no supplied operating state')
            ns=[node_map[n] for n in row['nodes']]
            if len(set(ns))!=len(ns):
                omitted.append({'id':row['id'],'kind':kind,'reason':'transformer_ports_collapsed'});continue
            converted=parameters['transformers'].get(row['id'])
            if converted:
                if len(ns)==3:
                    out_buses.append({'id':'source-star:'+row['id'],'vn_kv':converted[0]['vn_lv_kv'],'source_node_ids':[],
                                      'representation':'derived_three_winding_star'})
                for r in converted:
                    transformers.append({**r,'from_node':node_map.get(r['from_node'],r['from_node']),
                                         'to_node':node_map.get(r['to_node'],r['to_node'])})
                continue
            if len(ns)==2:
                pairs=[(row['id'],ns[0],ns[1])]
            else:
                # Explicit artificial star and arm parameters, never advertised as a derived electrical equivalent.
                star='demo-star:'+row['id'];voltage=buses[ns[0]]['vn_kv']
                out_buses.append({'id':star,'vn_kv':voltage,'source_node_ids':[],'synthetic':True})
                pairs=[(row['id']+':arm:'+str(i),n,star) for i,n in enumerate(ns)]
                assume(kind,row['id'],'representation','assumed_star','Artificial demo star; measured pair impedances unavailable')
            for identifier,a,b in pairs:
                transformers.append({'id':identifier,'source_id':row['id'],'from_node':a,'to_node':b,
                    'r_pu':profile['transformer_r_pu'],'x_pu':profile['transformer_x_pu'],'sn_mva':profile['base_mva']})
                assume(kind,row['id'],'electrical_parameters',{'r_pu':profile['transformer_r_pu'],'x_pu':profile['transformer_x_pu'],
                    'sn_mva':profile['base_mva'],'phase_shift_degree':0,'tap_ratio':1},'Explicit demonstration parameters, not converted source test data')
    if profile.get('isolated_node_policy')=='exclude_with_report':
        connected_ids={r[k] for r in out_lines+transformers for k in ['from_node','to_node']}
        for b in out_buses:
            if b['id'] not in connected_ids:
                omitted.append({'id':b['id'],'kind':'bus','reason':'isolated_source_node','source_node_ids':b['source_node_ids']})
        out_buses=[b for b in out_buses if b['id'] in connected_ids]
    connected=Union([b['id'] for b in out_buses])
    for row in out_lines+transformers:connected.join(row['from_node'],row['to_node'])
    components=defaultdict(list)
    for bus in out_buses:components[connected.root(bus['id'])].append(bus['id'])
    islands=[sorted(ns) for _,ns in sorted(components.items())]
    slacks=[];loads=[]
    for i,ns in enumerate(islands):
        ref=min(ns,key=lambda n:(n.startswith(('demo-star:','source-star:')),n))
        total=len(ns)*profile['load_per_bus_mw']
        slacks.append({'id':'demo-slack:'+str(i),'bus':ref,'p_max_mw':max(1.,total*10),
                       'q_max_mvar':max(1.,total*10),'cost':profile['generator_cost_per_mwh']})
        assume('scenario',ref,'balance_source','synthetic_slack','Each island receives a declared synthetic balancing source')
        for n in ns:
            if n.startswith(('demo-star:','source-star:')):continue
            loads.append({'id':'demo-load:'+n,'bus':n,'p_mw':profile['load_per_bus_mw'],'q_mvar':profile['load_q_per_bus_mvar']})
            assume('scenario',n,'injection',{'p_mw':profile['load_per_bus_mw'],'q_mvar':profile['load_q_per_bus_mvar']},'Synthetic low-load test scenario; not measured demand')
    if not out_buses:raise ValueError('No usable source nodes for numerical demonstration')
    quality={'power_flow_ready':True,'real_power_flow_ready':False,'demo_only':True,'regional_model_complete':False,
             'purpose':'demo_power_flow','representation':'assumed_bus_branch_demo','source_parameters_verified':False,
             'switch_positions_verified':False,'operating_scenario_verified':False,
             'supported_calculations':['ac_power_flow','linear_opf'],
             'ac_opf_verified':False,
             'readiness_scope':'Inputs for the explicitly assumed demo scenario only; no real operating claim',
             'assumption_count':len(assumptions),'omitted_count':len(omitted),
             'source_blocking_reasons':list(source['quality']['blocking_reasons'])}
    result={'scope':source['scope'],'source_snapshot':source['source_snapshot'],'selection':source['selection'],
            'adapter_version':source['adapter_version'],'quality':quality,'profile':profile,
            'profile_sha256':hashlib.sha256(json.dumps(profile,sort_keys=True).encode()).hexdigest(),
            'buses':out_buses,'lines':out_lines,'transformers':transformers,'node_map':node_map,'islands':islands,
            'scenario':{'slacks':slacks,'loads':loads},'assumptions':assumptions,'omitted':omitted,
            'source_gaps':list(source['quality']['blocking_reasons']),
            'source_excluded':source.get('excluded',[]),'parameter_conversion':parameters}
    if scenario is not None:apply_scenario(result,scenario)
    result['quality']['readiness']={
        'topology':{'ready':True,'blocking_checks':[]},
        'ac_power_flow':{'ready':True,'blocking_checks':[]},
        'linear_opf':{'ready':True,'blocking_checks':[]}}
    result['quality']['checks']=[{'check':'explicit_demo_inputs','status':'pass',
        'detail':'Declared assumptions and resolved client/default scenario; not source operating readiness',
        'purposes':['ac_power_flow','linear_opf']}]
    if strict:
        from .network_model_readiness import evaluate_readiness
        result['quality']=evaluate_readiness(source,scenario,parameters,result)
        result['quality']['purpose']='power_flow'
        result['quality']['representation']='source_parameter_bus_branch'
    return result


def _positive(raw,allow_zero=False):
    try:value=float(raw)
    except (TypeError,ValueError):return None
    return value if math.isfinite(value) and (value>=0 if allow_zero else value>0) else None


def export_demo(model,target_format,directory):
    if target_format=='pypsa' and os.getenv('DATA_GATEWAY_ENGINE_WORKER')!='1':
        from .model_engines import worker
        result=worker('export_demo_native',model=model,target_format=target_format,directory=directory)
        return result['summary'],Path(result['path'])

    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    is_demo=model['quality'].get('demo_only',False)
    profile=model['profile'];buses=model['buses'];lines=model['lines'];transformers=model['transformers']
    voltage={b['id']:b['vn_kv'] for b in buses};slacks=model['scenario']['slacks'];loads=model['scenario']['loads']
    generators=model['scenario'].get('generators',[])
    label=model['scope']['name']+(' DEMO ONLY' if is_demo else ' CLIENT SCENARIO')
    if target_format=='pandapower':
        import pandapower as pp
        net=pp.create_empty_network(name=label,sn_mva=profile['base_mva'],f_hz=profile['frequency_hz'])
        indices=dict(zip([b['id'] for b in buses],pp.create_buses(net,len(buses),vn_kv=[b['vn_kv'] for b in buses],
            name=[b['id'] for b in buses],min_vm_pu=profile['min_vm_pu'],max_vm_pu=profile['max_vm_pu'])))
        if lines:pp.create_lines_from_parameters(net,from_buses=[indices[r['from_node']] for r in lines],to_buses=[indices[r['to_node']] for r in lines],
            length_km=[r['length_km'] for r in lines],r_ohm_per_km=[r['r_ohm']/r['length_km'] for r in lines],
            x_ohm_per_km=[r['x_ohm']/r['length_km'] for r in lines],c_nf_per_km=[r['c_nf_per_km'] for r in lines],
            max_i_ka=[r['s_nom_mva']/(math.sqrt(3)*voltage[r['from_node']]) if r['s_nom_mva'] is not None else float('nan') for r in lines],name=[r['id'] for r in lines],max_loading_percent=100)
        if transformers:pp.create_transformers_from_parameters(net,hv_buses=[indices[r['from_node']] for r in transformers],
            lv_buses=[indices[r['to_node']] for r in transformers],sn_mva=[r['sn_mva'] for r in transformers],
            vn_hv_kv=[r.get('vn_hv_kv',voltage[r['from_node']])*r.get('tap_ratio',1.) for r in transformers],vn_lv_kv=[r.get('vn_lv_kv',voltage[r['to_node']]) for r in transformers],
            vkr_percent=[100*r['r_pu'] for r in transformers],vk_percent=[100*math.hypot(r['r_pu'],r['x_pu']) for r in transformers],
            pfe_kw=[r.get('pfe_kw',0) for r in transformers],i0_percent=[r.get('i0_percent',0) for r in transformers],
            shift_degree=[r.get('shift_degree',0) for r in transformers],name=[r['id'] for r in transformers],max_loading_percent=100)
        if loads:pp.create_loads(net,buses=[indices[r['bus']] for r in loads],p_mw=[r['p_mw'] for r in loads],q_mvar=[r['q_mvar'] for r in loads],name=[r['id'] for r in loads],controllable=False)
        import pandas as pd
        first=slacks[0]
        pp.create_ext_grid(net,bus=indices[first['bus']],vm_pu=profile['vm_pu'],min_p_mw=0,
            max_p_mw=first['p_max_mw'],min_q_mvar=-first['q_max_mvar'],max_q_mvar=first['q_max_mvar'])
        template=net.ext_grid.iloc[0].to_dict();dtypes=net.ext_grid.dtypes
        net.ext_grid=pd.DataFrame([template.copy() for _ in slacks]).astype(dtypes)
        net.ext_grid['bus']=[indices[r['bus']] for r in slacks]
        net.ext_grid['name']=[r['id'] for r in slacks]
        net.ext_grid['vm_pu']=[r.get('vm_pu',profile['vm_pu']) for r in slacks]
        net.ext_grid['min_p_mw']=[r.get('p_min_mw',0.) for r in slacks]
        net.ext_grid['max_p_mw']=[r['p_max_mw'] for r in slacks]
        net.ext_grid['min_q_mvar']=[r.get('q_min_mvar',-r['q_max_mvar']) for r in slacks]
        net.ext_grid['max_q_mvar']=[r['q_max_mvar'] for r in slacks]
        pp.create_poly_costs(net,elements=list(net.ext_grid.index),et='ext_grid',cp1_eur_per_mw=[r.get('cost',profile['generator_cost_per_mwh']) for r in slacks])
        for control in ['PQ','PV']:
            rows=[r for r in generators if r['control']==control]
            if not rows:continue
            kwargs=dict(buses=[indices[r['bus']] for r in rows],p_mw=[r['p_mw'] for r in rows],
                name=[r['id'] for r in rows],min_p_mw=[r['p_min_mw'] for r in rows],max_p_mw=[r['p_max_mw'] for r in rows],
                min_q_mvar=[r['q_min_mvar'] for r in rows],max_q_mvar=[r['q_max_mvar'] for r in rows],controllable=False)
            if control=='PQ':ids=pp.create_sgens(net,q_mvar=[r['q_mvar'] for r in rows],**kwargs)
            else:ids=pp.create_gens(net,vm_pu=[r['vm_pu'] for r in rows],**kwargs)
            pp.create_poly_costs(net,elements=ids,et='sgen' if control=='PQ' else 'gen',cp1_eur_per_mw=[r['cost'] for r in rows])
        net['gateway_quality']=model['quality'];net['gateway_demo_profile']=profile
        path=directory/'model.pandapower.json';pp.to_json(net,path);loaded=pp.from_json(path)
        counts={'buses':len(loaded.bus),'lines':len(loaded.line),'transformers':len(loaded.trafo),'loads':len(loaded.load),'balance_sources':len(loaded.ext_grid)}
    elif target_format=='pypsa':
        import pypsa
        net=pypsa.Network(name=label)
        net.add('Carrier','AC')
        net.add('Bus',[b['id'] for b in buses],v_nom=[b['vn_kv'] for b in buses],carrier='AC',
                v_mag_pu_min=profile['min_vm_pu'],v_mag_pu_max=profile['max_vm_pu'])
        if lines:net.add('Line',[r['id'] for r in lines],bus0=[r['from_node'] for r in lines],bus1=[r['to_node'] for r in lines],
            r=[r['r_ohm'] for r in lines],x=[r['x_ohm'] for r in lines],
            b=[2*math.pi*profile['frequency_hz']*r['c_nf_per_km']*r['length_km']*1e-9 for r in lines],
            s_nom=[r['s_nom_mva'] if r['s_nom_mva'] is not None else float('inf') for r in lines],length=[r['length_km'] for r in lines],carrier='AC')
        if transformers:net.add('Transformer',[r['id'] for r in transformers],bus0=[r['from_node'] for r in transformers],
            bus1=[r['to_node'] for r in transformers],r=[r['r_pu'] for r in transformers],x=[r['x_pu'] for r in transformers],
            s_nom=[r['sn_mva'] for r in transformers],
            tap_ratio=[r.get('tap_ratio',1.)*(r.get('vn_hv_kv',voltage[r['from_node']])/r.get('vn_lv_kv',voltage[r['to_node']]))/(voltage[r['from_node']]/voltage[r['to_node']]) for r in transformers],
            phase_shift=[r.get('shift_degree',0) for r in transformers],
            g=[r.get('g_pu',0) for r in transformers],b=[r.get('b_pu',0) for r in transformers],model='t')
        if loads:net.add('Load',[r['id'] for r in loads],bus=[r['bus'] for r in loads],p_set=[r['p_mw'] for r in loads],q_set=[r['q_mvar'] for r in loads],carrier='AC')
        for rows,control in [(slacks,'Slack')]+[([r for r in generators if r['control']==c],c) for c in ['PQ','PV']]:
            if not rows:continue
            net.add('Generator',[r['id'] for r in rows],bus=[r['bus'] for r in rows],control=control,
                p_nom=[r['p_max_mw'] for r in rows],p_min_pu=[r.get('p_min_mw',0)/r['p_max_mw'] for r in rows],
                marginal_cost=[r.get('cost',profile['generator_cost_per_mwh']) for r in rows],carrier='AC')
            for r in rows:
                if control!='PQ':net.buses.loc[r['bus'],'v_mag_pu_set']=r.get('vm_pu',profile['vm_pu'])
                net.generators.loc[r['id'],'gateway_p_mw']=r.get('p_mw',0.)
                net.generators.loc[r['id'],'gateway_q_mvar']=r.get('q_mvar',0.)
                net.generators.loc[r['id'],'gateway_q_min_mvar']=r.get('q_min_mvar',-r['q_max_mvar'])
                net.generators.loc[r['id'],'gateway_q_max_mvar']=r['q_max_mvar']
            # PF adds the balancing correction to the Slack initial dispatch.
            # A missing value propagates NaN despite a converged bus solution.
            # In PyPSA 1.3 these setpoints also fix optimization dispatch;
            # optimization callers must clear Slack p_set before redispatch.
            net.generators.loc[[r['id'] for r in rows],'p_set']=[r.get('p_mw',0.) for r in rows]
            net.generators.loc[[r['id'] for r in rows],'q_set']=[r.get('q_mvar',0.) for r in rows]
        net.meta={'gateway_quality':model['quality'],'gateway_demo_profile':profile}
        path=directory/'model.pypsa.nc';net.export_to_netcdf(path);loaded=pypsa.Network(path)
        counts={'buses':len(loaded.buses),'lines':len(loaded.lines),'transformers':len(loaded.transformers),
                'loads':len(loaded.loads),'balance_sources':int((loaded.generators.control=='Slack').sum())}
    else:raise ValueError('Unsupported target format')
    summary={k:model[k] for k in ['scope','source_snapshot','selection','adapter_version','quality','profile_sha256','source_gaps']}
    from .model_element_map import write_element_map
    mapping = write_element_map(model, loaded, target_format, version(target_format), directory)
    summary.update(baseline=model.get('baseline'), element_map=mapping)
    summary.update(target_format=target_format,engine_version=version(target_format),model_file=path.name,
        format_load_verified=True,loaded_counts=counts,usage='DEMO ONLY: declared assumptions; not an operating model.' if is_demo else 'Source parameters and client scenario; inspect readiness. Input validation does not guarantee convergence.')
    return summary,path
