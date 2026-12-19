"""Section membership is not interchangeable with the connection-line inventory."""
from collections import Counter, defaultdict
import hashlib
import json

TABLE = 'SG_CON_SECTION_R_CONSTITUTE'
COLUMNS = ['ID', 'OBJ_TYPE', 'DEV_ID', 'END_ID', 'SYMBOL', 'RATIO']
SECTION = 'SG_CON_SECTION_B'
DCLINE = 'SG_DEV_DCLINE_B'


def read_page(bus, page, size):
    from .source import query_sql
    keys = ','.join('M.' + k for k in COLUMNS)
    # Preserve repeated terms via multiplicity, not the section ID as a unique key.
    # Left joins keep the evidence for broken links. Duplicate mappings cannot
    # silently change a term's identity during generation staging.
    sql = (f'SELECT {keys},A.LINE_ID AS AC_LINE_ID,D.LINE_ID AS DC_LINE_ID,COUNT(*) AS N '
           f'FROM SG_DB:{TABLE} M '
           "LEFT JOIN SG_DB:SG_DEV_ACLINEEND_B A ON M.END_ID=A.ID AND M.OBJ_TYPE='1210' "
           "LEFT JOIN SG_DB:SG_DEV_DCLINEEND_B D ON M.END_ID=D.ID AND M.OBJ_TYPE='1211' "
           f'GROUP BY {keys},A.LINE_ID,D.LINE_ID ORDER BY {keys},A.LINE_ID,D.LINE_ID')
    return query_sql(bus.call, TABLE, [*COLUMNS, 'AC_LINE_ID', 'DC_LINE_ID', 'N'], sql, page_index=page,
                     page_size=size, timeout_seconds=20, query_class='model_detail')


def identity(item):
    row, codes = item['attributes'], item['source_codes']
    return json.dumps([codes[k] if codes.get(k) not in (None, '') else row[k]
                       for k in COLUMNS], ensure_ascii=False)


def matches(value, prefix):
    return str(value).isdigit() and str(value).startswith(prefix)


def top_grid(grid, grids):
    """Follow explicit parent links. Never infer a company from a name."""
    seen = set()
    while grid and grid in grids and grid not in seen:
        seen.add(grid)
        level, parent, _ = grids[grid]
        if str(level) in ('1001', '国家级'):
            return grid
        grid = parent
    return None


def grid_relation(grid, pairs, grids):
    owner_root = top_grid(grid, grids)
    roots = {top_grid(endpoint, grids) for pair in pairs for endpoint in pair}
    if not owner_root or None in roots or not roots:
        relation = 'unknown'
    elif roots == {owner_root}:
        relation = 'same_root'
    elif owner_root in roots:
        relation = 'mixed_roots'
    else:
        relation = 'outside_section_root'
    return dict(section_root=owner_root, endpoint_roots=sorted(r for r in roots if r),
                grid_relation=relation)


def candidate_digest(rows):
    canonical = json.dumps(rows, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def root_groups(rows, names):
    """Group once by the section's ancestor, never by the device endpoints."""
    groups = {}
    for row in rows:
        code = row['section_root']
        group = groups.setdefault(code, dict(section_root=code, root_name=names.get(code),
            total=0, direct=0, descendant=0, unresolved=0, ac_only=0, dc_only=0, mixed=0,
            grid_relations={}, operating_area_verified=False))
        group['total'] += 1
        link = 'unresolved' if not code else 'direct' if code == row['grid_id'] else 'descendant'
        group[link] += 1
        mode = {('ac',): 'ac_only', ('dc',): 'dc_only', ('ac', 'dc'): 'mixed'}[tuple(row['modes'])]
        group[mode] += 1
        counts = group['grid_relations']
        kind = row['grid_relation']
        counts[kind] = counts.get(kind, 0) + 1
    return list(groups.values())


def classify(sections, members, crossings, dc_system, managers=None, grids=None):
    managers = managers or {}
    grids = grids or {}
    relations = Counter()
    root_names = {}
    checks = {'1210': Counter(), '1211': Counter()}
    issues = defaultdict(Counter)
    quality = Counter(missing=0, matched=0, different=0, with_unclassified_rows=0)

    counts, unresolved = Counter(), Counter()
    evidence = defaultdict(set)
    for r in members:
        sid, kind, dev, end = r['ID'], r['OBJ_TYPE'], r['DEV_ID'], r['END_ID']
        counts[sid] += int(r['N'])
        if sid not in sections:
            continue
        if kind in checks:
            field = 'AC_LINE_ID' if kind == '1210' else 'DC_LINE_ID'
            link = r.get(field)
            status = ('not_checked' if field not in r else 'missing' if not link else
                      'conflict' if link != dev else 'matched')
            checks[kind][status] += int(r['N'])
            if status != 'matched':
                issues[sid][status] += int(r['N'])
                unresolved[sid] += int(r['N'])
                continue
        if matches(dev, '1201') and (kind == '1201' or (kind == '1210' and matches(end, '1210'))):
            target, mode = dev, 'ac'
        elif kind == '0150' and matches(dev, '0150'):
            target, mode = dev, 'dc'
        elif matches(dev, '1206') and (kind == '1206' or (kind == '1211' and matches(end, '1211'))):
            target, mode = dc_system.get(dev), 'dc'
        else:
            unresolved[sid] += int(r['N'])
            continue
        if not target or (mode == 'dc' and not matches(target, '0150')) or target not in crossings or crossings[target][0] != mode:
            unresolved[sid] += int(r['N'])
            continue
        _, a, b = crossings[target]
        if a and b and a != b:
            if mode == "ac":
                a, b = sorted((a, b))
            evidence[sid].add((mode, target, a, b))
        elif not a or not b:
            unresolved[sid] += int(r['N'])
    candidates = []
    for sid in sorted(evidence):
        row, terms = sections[sid], sorted(evidence[sid])
        declared = row.get('MEMBER_COUNT')
        status = ('missing' if declared in ('', None) else
                  'matched' if str(declared) == str(counts[sid]) else 'different')
        quality[status] += 1
        quality['with_unclassified_rows'] += int(unresolved[sid] > 0)
        grid = row.get('GRID_ID')
        pairs = sorted({t[2:] for t in terms})
        relation = grid_relation(grid, pairs, grids)
        relations[relation['grid_relation']] += 1
        for code in [relation['section_root'], *relation['endpoint_roots']]:
            if code:
                root_names[code] = grids[code][2]
        candidates.append(dict(**relation, section_id=sid, grid_id=grid, operating_area_verified=False,
            manager_status=managers.get(grid, 'grid_unresolved'), endpoint_issues=dict(issues[sid]),
            member_count_status=status, name=row['NAME'], running_state=row.get('RUNNING_STATE'),
            modes=sorted({t[0] for t in terms}), cross_grid_pairs=pairs,
            cross_device_count=len(terms), member_rows=counts[sid], declared_members=row.get('MEMBER_COUNT'),
            member_count_matches=status == 'matched',
            unclassified_rows=unresolved[sid]))
    return dict(sections=len(sections), member_rows=sum(counts.values()),
                sections_with_rows=len(counts.keys() & sections.keys()),
                orphan_section_ids=len(counts.keys()-sections.keys()),
                root_groups=root_groups(candidates, root_names), candidates_sha256=candidate_digest(candidates),
                grid_relations=dict(relations), top_grids=root_names,
                relation_basis='按断面 GRID_ID 和跨省设备两侧省网分别追溯 PARENT_ID。same_root 同一顶层，mixed_roots 部分跨顶层，outside_section_root 两侧均属其他顶层，unknown 链路不全。只指已核实的跨省设备。',
                member_quality=dict(quality), endpoint_checks={k:dict(v) for k,v in checks.items()},
                grid_manager_coverage=dict(Counter(managers.values())),
                operating_area_verified=False, complete_inventory=False,
                total_candidates=len(candidates), candidates=candidates,
                basis='仅列出成员中匹配跨省交流线路或直流系统的断面。线端按END_ID回查线端表，所属LINE_ID须与DEV_ID一致，直流线路经DCSYSTEM_ID核实。',
                constraint='经营区和在运范围未核实。GRID_ID仅表示所属电网，拥有者不能替代经营者。未归类成员、嵌套断面、计数不符及缺失关系不能用于排除断面。未计算潮流或限额。')


def discover(catalog, page, size):
    from .topology import local_topology
    result = local_topology(catalog, sections=True) if hasattr(catalog, 'db') else None
    if not result:
        return dict(gaps=[dict(reason='section_index_unavailable',
                               message='缺少完整且新鲜的断面成员或线路模型，不能用联络线数量代替。')],
                    next_actions=[])
    start = (page-1)*size
    rows = result.pop('candidates')
    result.update(candidates=rows[start:start+size], choice_page=page, choice_page_size=size,
                  next_choice_page=page+1 if start+size<len(rows) else None)
    actions = []
    if result['next_choice_page']:
        from .business_navigation import action
        actions.append(action('discover_national_bus', dict(business_goal='省间断面',
            choice_page=page+1, choice_page_size=size), '继续核对断面候选', ['section_candidates']))
    pages = (len(rows) + size - 1) // size
    paging = dict(state='candidates_only', total_candidates=len(rows), total_pages=pages,
                  choice_page=page, next_choice_page=result['next_choice_page'],
                  rows_after_page=max(0, len(rows)-start-size),
                  page_contains_all=(page == 1 and size >= len(rows)),
                  delivery_rule=f'全量候选共 {len(rows)} 行，分 {pages} 页。本次仅返回第 {page} 页。交付前须校验从第 1 页到末页的唯一断面数等于 {len(rows)}。不足时只能标注部分样本，不能把已读取行数报为总数。',
                  root_groups=result.get('root_groups'),
                  grouping_rule='按 section_root 汇总，含顶层直挂 direct 和全部下级 descendant。直接筛 GRID_ID 会漏掉下级，还会引入未核实跨省的断面。仅用 candidates 作为清单行。',
                  operating_area_verified=False,
                  complete_inventory=False, member_quality=result.get('member_quality'),
                  grid_manager_coverage=result.get('grid_manager_coverage'),
                  grid_relations=result.get('grid_relations'), top_grids=result.get('top_grids'),
                  choice_page_size=size, returned=len(result['candidates']), stop=page >= pages,
                  instruction='先报 root_groups 的 total、direct、descendant，交流独有、直流独有和混合互斥。按 grid_relations 分列同顶层和跨顶层候选，电网层级不证明经营权，禁止声称已取得经营区完整清单。按 member_quality 分列未声明、明确不符和一致数，未归类可重叠。最多读到 total_pages，stop 为真立即停止，不再遍历明细。',
                  constraint=result.get('constraint'))
    return dict(batch_summary=paging, section_summary=result, next_actions=actions)
