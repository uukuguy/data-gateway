"""Frozen display projections; source line declarations are not electrical equivalents."""
from collections import defaultdict
from .electrical_structure import object_ref, digest

SCHEMA_V2 = 'gateway-electrical-view/2'
SUMMARY_STREAMS = ('summary_nodes', 'summary_edges')


def overview(model, source, streams):
    raw = model['source_records']
    grids = {r['ID']: r for r in raw.get('grids', [])}
    stations = {r['ID']: r for r in raw['stations']}
    station_refs = {r['source_ref']['object_id']: r['id'] for r in streams['groups']}
    devices = {r['id']: r for r in streams['devices']}
    active = {s for d in devices.values() for s in d.get('source_station_ids', []) if s in stations}
    grid_ref = {g: object_ref(source, 'SG_CON_PWRGRID_B', g) for g in grids}
    children = defaultdict(list)
    for g, r in grids.items():
        if r.get('PARENT_ID') in grids:
            children[r['PARENT_ID']].append(g)
    # State Grid root is a scope container, not a duplicate overview node.
    scope_root = model['scope'].get('source_root_grid_id')
    root_grids = children[scope_root] if scope_root in grids else [g for g, r in grids.items() if r.get('PARENT_ID') not in grids]
    if len(root_grids) == 1 and model['scope']['scope_id'] not in {'state_grid','north_three','south_three','three_hua'}:
        root_grids = children[root_grids[0]] or root_grids
    chains = {}
    for s in active:
        row = stations[s]
        g = row.get('PG_ID') if row.get('source_table', 'SG_CON_SUBSTATION_B') == 'SG_CON_SUBSTATION_B' else row.get('CONNECTIVE_PG_ID')
        chain = []; seen = set()
        while g in grids and g not in seen:
            seen.add(g); chain.append(g); g = grids[g].get('PARENT_ID')
        chains[s] = chain
    by_grid = defaultdict(set)
    for s, chain in chains.items():
        for g in chain:
            by_grid[g].add(s)
    nodes = {}; edges = {}; targets = {}; contexts = {}
    for g, row in grids.items():
        ref = grid_ref[g]
        nodes[ref] = {'id':ref, 'name':row.get('NAME'), 'group_kind':'grid', 'expand_target':ref,
                      'source_ref':{'source_instance':source,'table':'SG_CON_PWRGRID_B','object_id':g},
                      'active_station_count':len(by_grid[g]), 'electrical_equivalent':False}
    for s in active:
        ref = station_refs[s]; row = stations[s]
        nodes[ref] = {'id':ref, 'name':row.get('NAME'), 'group_kind':'station','expand_target':ref,
                      'source_ref':{'source_instance':source,'table':row.get('source_table','SG_CON_SUBSTATION_B'),'object_id':s},
                      'ownership_status':'directory_verified' if chains.get(s) else 'unresolved',
                      'electrical_equivalent':False}
    # Each context only scans the lines touching its stations, not all model lines.
    lines_by_station = defaultdict(set)
    lines = {r['ID']:r for r in raw['lines']}
    for key, row in lines.items():
        for field in ('START_ST_ID','END_ST_ID'):
            lines_by_station[row.get(field)].add(key)
    unresolved_devices = [d['id'] for d in devices.values() if not d.get('station_refs')]

    def context(target, selected, child_grids):
        partition = {}
        node_ids = {grid_ref[g] for g in child_grids}
        for s in selected:
            owners = [g for g in chains.get(s, []) if g in child_grids]
            ref = grid_ref[owners[0]] if len(owners) == 1 else station_refs[s]
            partition[s] = ref; node_ids.add(ref)
        grouped = defaultdict(list)
        candidates = set().union(*(lines_by_station[s] for s in selected)) if selected else set()
        if not target:
            candidates = set(lines)
        def endpoint(s):
            if s in partition:
                return partition[s]
            # The exact external station identity is preserved without guessing its source table or grid.
            ref = 'summary-boundary:' + digest([target, s])
            nodes[ref] = {'id':ref, 'name':stations.get(s, {}).get('NAME') or '外部或归属未核实厂站',
                          'group_kind':'external_or_unresolved', 'source_station_id':s,
                          'expand_target':None, 'electrical_equivalent':False}
            node_ids.add(ref)
            return ref
        for key in sorted(candidates):
            row = lines[key]; a = endpoint(row.get('START_ST_ID')); b = endpoint(row.get('END_ST_ID'))
            if a != b:
                grouped[tuple(sorted((a,b)))].append(key)
        edge_ids = []
        for (a,b), members in grouped.items():
            ref = 'summary-edge:' + digest([target,a,b])
            member_ids = [object_ref(source,'SG_DEV_ACLINE_B',k) for k in members]
            edges[ref] = {'id':ref,'source_id':a,'target_id':b,'relation_kind':'source_ac_line_station_endpoints',
                          'member_count':len(members),'expand_target':ref,'direction':'undirected_display; consult member source endpoints',
                          'electrical_connectivity_verified':False,'electrical_equivalent':False,
                          'source_evidence':{'table':'SG_DEV_ACLINE_B','fields':['START_ST_ID','END_ST_ID']}}
            targets[ref] = {'kind':'summary_edge','device_ids':member_ids,'station_refs':[], 'summary_nodes':[], 'summary_edges':[]}
            edge_ids.append(ref)
        if not target and unresolved_devices:
            ref = 'summary-unresolved:' + digest(model['scope'])
            nodes[ref] = {'id':ref,'name':'归属未核实设备','group_kind':'unresolved','expand_target':ref,
                          'member_count':len(unresolved_devices),'electrical_equivalent':False}
            targets[ref] = {'kind':'unresolved','device_ids':unresolved_devices,'station_refs':[], 'summary_nodes':[], 'summary_edges':[]}
            node_ids.add(ref)
        contexts[target] = {'kind':'grid' if target else 'model','station_refs':sorted(station_refs[s] for s in selected),
                            'device_ids':[], 'summary_nodes':sorted(node_ids),'summary_edges':edge_ids}
    context('', active, set(root_grids))
    for g in grids:
        context(grid_ref[g], by_grid[g], set(children[g]))
    targets.update({k:v for k,v in contexts.items() if k})
    return {'summary_nodes':list(nodes.values()), 'summary_edges':list(edges.values()),
            'targets':targets, 'root':contexts[''],
            'coverage':{'active_stations':len(active),'source_station_groups':len(stations),
                        'omitted_empty_station_groups':len(stations)-len(active),
                        'line_endpoint_semantics':'source_declarations; not verified electrical connectivity',
                        'dc_supported':False,'source_selection':model['selection']}}
