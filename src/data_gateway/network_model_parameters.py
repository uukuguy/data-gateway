"""SI/unit conversions with source fields and unresolved semantics kept explicit."""
import math
import re


def number(value, positive=False):
    if isinstance(value,bool):return None
    try:result=float(value)
    except (TypeError,ValueError):return None
    return result if math.isfinite(result) and (result>0 if positive else result>=0) else None


def issue(identifier, code, field, status='missing'):
    return {'id':identifier,'code':code,'field':field,'status':status}


def convert_line(row, voltage_kv, frequency_hz):
    raw=row.get('electrical_parameters',{});identifier=row['id'];issues=[]
    values={'id':identifier,'r_ohm':number(raw.get('R')),'x_ohm':number(raw.get('X'),True),
            'length_km':number(row['source'].get('LENGTH'),True)}
    for field in ['r_ohm','x_ohm','length_km']:
        if values[field] is None:
            raw_value=row['source'].get('LENGTH') if field=='length_km' else raw.get('R' if field=='r_ohm' else 'X')
            issues.append(issue(identifier,'line_parameter_missing_or_invalid',field,'missing' if raw_value in (None,'') else 'invalid'))
    # C_UF explicitly says whole-line microfarads. B only says microfarads: never guess extent.
    c=number(raw.get('C_UF'))
    if c is None:
        issues.append(issue(identifier,'capacitance_semantics_unverified' if raw.get('B') is not None else 'line_parameter_missing_or_invalid','C_UF',
                            'missing' if raw.get('C_UF') in (None,'') else 'invalid'))
    elif values['length_km']:
        values['c_nf_per_km']=c*1000/values['length_km']
        values['b_siemens']=2*math.pi*frequency_hz*c*1e-6
    amp=number(raw.get('IMAXLONG'),True)
    if amp is None:issues.append(issue(identifier,'line_rating_missing_or_invalid','IMAXLONG','missing' if raw.get('IMAXLONG') in (None,'') else 'invalid'))
    else:values['s_nom_mva']=math.sqrt(3)*voltage_kv*amp/1000
    values['provenance']={'table':'SG_DEV_ACLINE_P','id':identifier,'fields':raw,
        'conversion':'R/X ohm total; C_UF whole-line microfarads; IMAXLONG A; LENGTH km',
        'frequency_hz':frequency_hz,'voltage_kv':voltage_kv}
    return values,issues


def loss_kw(raw, stem, identifier, issues):
    kw=number(raw.get(stem+'_KW'));mw=number(raw.get(stem))
    if kw is not None and mw is not None and not math.isclose(kw,mw*1000,rel_tol=1e-6,abs_tol=1e-8):
        issues.append(issue(identifier,'conflicting_loss_units',stem,'invalid'));return None
    value=kw if kw is not None else mw*1000 if mw is not None else None
    if value is None:issues.append(issue(identifier,'transformer_parameter_missing_or_invalid',stem))
    return value


def convert_transformer(identifier,nodes,windings,raw,state):
    """Pair tests are usable only on an unambiguous common winding MVA base."""
    issues=[];capacities=[number(w.get('MVA_RATE'),True) for w in windings]
    voltages=[number(w.get('V_RATE'),True) for w in windings]
    if None in capacities or None in voltages:
        issues.append(issue(identifier,'winding_rating_missing_or_invalid','MVA_RATE/V_RATE'))
    elif len(set(capacities))!=1:
        issues.append(issue(identifier,'short_circuit_test_base_unverified','MVA_RATE'))
    tap=number(state.get('tap_ratio'),True)
    if tap is None:issues.append(issue(identifier,'tap_position_missing','tap_ratio'))
    group=str(raw.get('CONNECTION_GROUP','')).replace(' ','')
    # Only fully recognized positive-sequence vector groups; tertiary clocks handled separately.
    match=re.fullmatch(r'(?:YN|Y|D|ZN|Z)(?:yn|y|d|zn|z)(\d{1,2})(?:(?:yn|y|d|zn|z)(\d{1,2}))?',group)
    clocks=[int(c) for c in match.groups() if c is not None] if match else []
    if len(clocks)!=len(nodes)-1 or any(c>11 for c in clocks):
        issues.append(issue(identifier,'connection_group_unverified','CONNECTION_GROUP'))
    pfe=loss_kw(raw,'NOLOAD_LOSS',identifier,issues);i0=number(raw.get('NOLOAD_CURRENT'))
    if i0 is None:issues.append(issue(identifier,'transformer_parameter_missing_or_invalid','NOLOAD_CURRENT'))
    pairs=[]
    for suffix in (['A'] if len(nodes)==2 else ['B','C','D']):
        vk=number(raw.get('SHORT_CIR_IMPED_'+suffix),True)
        loss=loss_kw(raw,'SHORT_CIR_LOSS_'+suffix,identifier,issues)
        if vk is None:issues.append(issue(identifier,'transformer_parameter_missing_or_invalid','SHORT_CIR_IMPED_'+suffix))
        if vk is not None and loss is not None and capacities and capacities[0]:
            r=loss/(1000*capacities[0]);z=vk/100
            if r>=z:issues.append(issue(identifier,'loss_exceeds_short_circuit_impedance',suffix,'invalid'))
            else:pairs.append(complex(r,math.sqrt(z*z-r*r)))
    if issues:return [],issues
    sn=capacities[0];g=pfe/(1000*sn);ym=i0/100
    if g>ym:
        return [],[issue(identifier,'no_load_loss_exceeds_excitation','NOLOAD_CURRENT','invalid')]
    b=-math.sqrt(max(0,ym*ym-g*g))
    if len(nodes)==2:
        arms=pairs;connections=[(identifier,nodes[0],nodes[1],voltages[0],voltages[1],clocks[0]*30,tap)]
    else:
        zhm,zhl,zml=pairs
        arms=[(zhm+zhl-zml)/2,(zhm+zml-zhl)/2,(zhl+zml-zhm)/2]
        if any(z.real<0 or z.imag<=0 for z in arms):
            return [],[issue(identifier,'three_winding_star_nonpassive','pair_impedances','invalid')]
        star='source-star:'+identifier
        connections=[(identifier+':arm:'+str(i),n,star,voltages[i],voltages[0],
                      0 if i==0 else -clocks[i-1]*30,tap if i==0 else 1.) for i,n in enumerate(nodes)]
    rows=[]
    for i,(z,connection) in enumerate(zip(arms,connections)):
        id_,a,c,vh,vl,shift,ratio=connection
        rows.append({'id':id_,'source_id':identifier,'from_node':a,'to_node':c,'r_pu':z.real,'x_pu':z.imag,
            'sn_mva':sn,'vn_hv_kv':vh,'vn_lv_kv':vl,'shift_degree':shift,'tap_ratio':ratio,
            'pfe_kw':pfe if i==0 else 0.,'i0_percent':i0 if i==0 else 0.,
            'g_pu':g if i==0 else 0.,'b_pu':b if i==0 else 0.,
            'provenance':{'parameters':raw,'windings':windings,'tap_origin':'client_scenario',
                'conversion':'short circuit % and loss kW on common winding MVA; three winding pair-to-star if applicable'}})
    return rows,[]


def convert_parameters(source,scenario=None,frequency_hz=50.):
    from .network_model_equipment import select_equipment
    buses={b['id']:b for b in source['buses']};lines={};transformers={};issues=[]
    for row in source['lines']:
        converted,gaps=convert_line(row,buses[row['from_node']]['vn_kv'],frequency_hz)
        lines[row['id']]=converted;issues.extend(gaps)
    raw=source['source_records'];equipment=raw['equipment'];params=raw.get('parameters',{})
    states={r['id']:r for r in (scenario or {}).get('transformers',[])}
    links={r['ID']:r for r in raw['topology']}
    selected,_=select_equipment(source)
    # Index winding connectivity once; large synthetic and source grids otherwise
    # rescan every winding for every transformer terminal.
    from collections import defaultdict
    winding_by_parent_node=defaultdict(list)
    for winding in equipment.get('windings',[]):
        link=links.get(winding['ID'],{})
        for node in {link.get('FIRST_NODE_ID'),link.get('SECOND_NODE_ID')} - {None}:
            winding_by_parent_node[(winding.get('TRANSFM_ID'),node)].append(winding)
    for kind in ['transformers2','transformers3']:
        table='SG_DEV_PWRTRANSFM_P_EXTEND' if kind=='transformers2' else 'SG_DEV_PWRTRANSFM_P_THRWINDING'
        rows={r['ID']:r for r in params.get(table) or []}
        for item in selected[kind]:
            identifier=item['id'];windings=[]
            for n in item['nodes']:
                candidates=winding_by_parent_node.get((identifier,n),[])
                windings.append(candidates[0] if len(candidates)==1 else {})
            converted,gaps=convert_transformer(identifier,item['nodes'],windings,rows.get(identifier,{}),states.get(identifier,{}))
            transformers[identifier]=converted;issues.extend(gaps)
    return {'version':'electrical-conversion-v1','lines':lines,'transformers':transformers,'issues':issues}
