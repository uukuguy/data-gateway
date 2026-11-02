"""Purpose-specific input checks, not a promise of numerical convergence."""
from .network_model_equipment import select_equipment


def evaluate_readiness(source, scenario, parameters, computational=None):
    checks=[]
    def add(name,status,detail=None,purposes=('ac_power_flow','linear_opf')):
        checks.append({'check':name,'status':status,'detail':detail,'purposes':list(purposes)})
    add('source_topology','pass' if source.get('buses') and source.get('lines') else 'missing',purposes=('topology','ac_power_flow','linear_opf'))
    equipment=source['source_records']['equipment'];_,omissions=select_equipment(source)
    states={r['id']:r['closed'] for r in (scenario or {}).get('switches',[])}
    switch_ids={r['ID'] for k in ['breakers','disconnectors','ground_disconnectors'] for r in equipment.get(k,[])}
    add('switch_positions','not_applicable' if not switch_ids else 'pass' if switch_ids<=states.keys() else 'missing',
        {'count':len(switch_ids-states.keys()),'missing_ids':sorted(switch_ids-states.keys())[:50]})
    ground={r['ID'] for r in equipment.get('ground_disconnectors',[])}
    add('energized_grounding','invalid' if any(states.get(i) for i in ground) else 'pass')
    equipment_states={r['id']:r['in_service'] for r in (scenario or {}).get('equipment',[])}
    branch_ids={r['id'] for r in source['lines']}|{r['ID'] for r in equipment.get('transformers',[])}
    add('equipment_states','pass' if branch_ids<=equipment_states.keys() else 'missing',
        {'count':len(branch_ids-equipment_states.keys()),'missing_ids':sorted(branch_ids-equipment_states.keys())[:50]})
    gaps=[g for g in parameters['issues'] if equipment_states.get(g['id'],True)]
    thermal=[g for g in gaps if g['code']=='line_rating_missing_or_invalid']
    gaps=[g for g in gaps if g['code']!='line_rating_missing_or_invalid']
    add('thermal_limits','invalid' if any(g['status']=='invalid' for g in thermal) else 'missing' if thermal else 'pass',{'count':len(thermal),'issues':thermal[:50]},purposes=('linear_opf',))
    add('electrical_parameters','invalid' if any(g['status']=='invalid' for g in gaps) else 'missing' if gaps else 'pass',
        {'count':len(gaps),'issues':gaps[:50],'details_truncated':len(gaps)>50})
    add('operating_scenario','pass' if scenario else 'missing',{'origin':'client_scenario' if scenario else None})
    # An omitted transformer is not a complete conversion, even when the remaining lines are valid.
    unsupported={k:v for k,v in omissions.items() if k!='ground_disconnectors_not_bus_connections'}
    add('equipment_mapping','not_implemented' if unsupported else 'pass',unsupported)
    add('boundary_conditions','not_implemented' if source.get('counts',{}).get('boundary_lines',0) else 'not_applicable',
        'External boundary equivalents/interchange are not yet implemented')
    add('source_coverage','missing' if source['quality'].get('missing_tables') or source['quality'].get('missing_node_count') else 'pass',
        {'missing_tables':source['quality'].get('missing_tables',[]),'missing_node_count':source['quality'].get('missing_node_count',0)})
    connectivity=[r for r in source.get('excluded',[]) if r['reason'] in {'line_connection_incomplete','line_same_node'}]
    add('source_connections','invalid' if connectivity else 'pass',connectivity)
    add('bus_reduction_and_island_balance','pass' if computational is not None else 'missing',
        'Validated after state-aware construction and scenario node resolution')
    if computational is not None:
        invalid=[r for r in computational.get('omitted',[]) if r['reason'] not in {'isolated_source_node','out_of_service','within_assumed_bus'}]
        add('computational_connections','invalid' if invalid else 'pass',invalid)
        add('undeclared_defaults','invalid' if computational.get('assumptions') else 'pass',len(computational.get('assumptions',[])))
    readiness={}
    for purpose in ['topology','ac_power_flow','linear_opf']:
        blockers=[r['check'] for r in checks if purpose in r['purposes'] and r['status'] not in {'pass','not_applicable'}]
        readiness[purpose]={'ready':not blockers,'blocking_checks':blockers}
    ready=readiness['ac_power_flow']['ready']
    return {'power_flow_ready':ready,'real_power_flow_ready':ready,'demo_only':False,
        'readiness':readiness,'checks':checks,'blocking_reasons':readiness['ac_power_flow']['blocking_checks']+sorted({r['reason'] for r in connectivity}),
        'operating_scenario_verified':False,'scenario_origin':'client_scenario' if scenario else None,
        'readiness_scope':'Engineering inputs for the supplied scenario; not measured-state validation or convergence guarantee',
        'regional_model_complete':False,'historical_state_verified':False}
