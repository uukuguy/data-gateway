"""Versioned national-dispatch scope definitions confirmed by the domain owner."""
VERSION = 'national-dispatch-2026-10-24'
REGIONS = {
    'north': ('华北', '0101990101', '990101'),
    'east': ('华东', '0101990102', '990102'),
    'central': ('华中', '0101990103', '990103'),
    'northeast': ('东北', '0101990104', '990104'),
    'northwest': ('西北', '0101990105', '990105'),
    'southwest': ('西南', '0101990106', '990106'),
}
GROUPS = {
    'north_three': ('北三区', ['northeast', 'north', 'northwest']),
    'south_three': ('南三区', ['east', 'central', 'southwest']),
    'three_hua': ('三华', ['north', 'central', 'east']),
    'state_grid': ('国网范围', list(REGIONS)),
}
ALIASES = {'全网': 'state_grid', '经营区': 'state_grid', '国网': 'state_grid',
           '国家电网': 'state_grid', '国网范围': 'state_grid'}
for key, (name, _, _) in REGIONS.items():
    ALIASES[name] = key
    ALIASES[name + '电网'] = key
for key, (name, _) in GROUPS.items():
    ALIASES[name] = key


def accepted_scope_values():
    """Scope ids and aliases this resolver accepts. Grid object names are not included."""
    return tuple(sorted(set(REGIONS) | set(GROUPS) | set(ALIASES)))


def resolve_region_scope(scope):
    if not isinstance(scope, str):
        raise ValueError('scope must be a registered business name or scope_id')
    key = ALIASES.get(scope.strip(), scope.strip())
    if key in REGIONS:
        name, _, _ = REGIONS[key]
        members = [key]
    elif key in GROUPS:
        name, members = GROUPS[key]
    else:
        raise ValueError('Unknown business scope; use discover_region_scopes; names are not guessed')
    return {'scope_id': key, 'name': name, 'definition_version': VERSION,
            'definition_authority': 'user_confirmed_national_dispatch_scope',
            'members': [{'region_id': member, 'name': REGIONS[member][0],
                         'source_grid_id': REGIONS[member][1],
                         'source_special_region_code': REGIONS[member][2]} for member in members],
            'source_root_grid_id': '0101990100' if key == 'state_grid' else None,
            'membership_rule': ('source_root_grid_descendants' if key == 'state_grid' else 'source_grid_descendants_union_deduplicated'),
            'statistical_basis': None, 'statistical_basis_required_separately': True,
            'data_coverage_verified': False, 'electrical_model_complete': False,
            'limitations': ['Source regional ownership and effective dates must be checked before aggregating',
                           '经营区 as a scope alias does not select source DATARANGE or obsolete measurement definitions',
                           'Regional peaks must not be summed to produce a combined peak']}


def discover_region_scopes():
    return {'definition_version': VERSION, 'scope': 'national_dispatch_state_grid',
            'regions': [resolve_region_scope(key) for key in REGIONS],
            'groups': [resolve_region_scope(key) for key in GROUPS],
            'aliases': dict(ALIASES),
            'not_aliases': ['全国电网', '华北经营区电网'],
            'statistical_basis_values': [{'code': '1001', 'name': '经营区'},
                                         {'code': '1002', 'name': '电网总加'},
                                         {'code': '1003', 'name': '直调'}],
            'statistical_basis_evidence': 'SG_META_PROPERTY.DATARANGE annotations on designated statistical tables; not a universal field mapping',
            'historical_adjustments': 'Preserve source RUNINDEXRANGE and effective versions; do not infer historical comparability from current membership'}


MODEL_SCOPES = ('state_grid', *REGIONS, 'north_three', 'south_three', 'three_hua')


def default_selection_profile(scope_id):
    return 'regional' if scope_id in REGIONS else 'national'
