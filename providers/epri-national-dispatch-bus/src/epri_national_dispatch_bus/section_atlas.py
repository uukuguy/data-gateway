"""Section membership is not interchangeable with the connection-line inventory."""
from collections import Counter, defaultdict
import json

TABLE = 'SG_CON_SECTION_R_CONSTITUTE'
COLUMNS = ['ID', 'OBJ_TYPE', 'DEV_ID', 'END_ID', 'SYMBOL', 'RATIO']
SECTION = 'SG_CON_SECTION_B'
DCLINE = 'SG_DEV_DCLINE_B'


def read_page(bus, page, size):
    from .source import query_sql
    keys = ','.join(COLUMNS)
    # Preserve repeated terms via multiplicity, not the section ID as a unique key.
    sql = f'SELECT {keys},COUNT(*) AS N FROM SG_DB:{TABLE} GROUP BY {keys} ORDER BY {keys}'
    return query_sql(bus.call, TABLE, [*COLUMNS, 'N'], sql, page_index=page,
                     page_size=size, timeout_seconds=20, query_class='model_detail')


def identity(item):
    row, codes = item['attributes'], item['source_codes']
    return json.dumps([codes[k] if codes.get(k) not in (None, '') else row[k]
                       for k in COLUMNS], ensure_ascii=False)


def classify(sections, members, crossings, dc_system):
    counts, unresolved = Counter(), Counter()
    evidence = defaultdict(set)
    for r in members:
        sid, kind, dev, end = r['ID'], r['OBJ_TYPE'], r['DEV_ID'], r['END_ID']
        counts[sid] += int(r['N'])
        if sid not in sections:
            continue
        def matches(value, prefix):
            return str(value).isdigit() and str(value).startswith(prefix)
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
        candidates.append(dict(section_id=sid, name=row['NAME'], running_state=row.get('RUNNING_STATE'),
            modes=sorted({t[0] for t in terms}), cross_grid_pairs=sorted({t[2:] for t in terms}),
            cross_device_count=len(terms), member_rows=counts[sid], declared_members=row.get('MEMBER_COUNT'),
            member_count_matches=str(row.get('MEMBER_COUNT')) == str(counts[sid]),
            unclassified_rows=unresolved[sid]))
    return dict(sections=len(sections), member_rows=sum(counts.values()),
                sections_with_rows=len(counts.keys() & sections.keys()),
                orphan_section_ids=len(counts.keys()-sections.keys()),
                total_candidates=len(candidates), candidates=candidates,
                basis='仅列出成员中匹配跨省交流线路或直流系统的断面。线端看END_ID，线路看DEV_ID，直流线路经DCSYSTEM_ID核实。',
                constraint='非经营区或在运完整清单。未归类成员、嵌套断面、计数不符及缺失关系不能用于排除断面。未计算潮流或限额。')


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
    paging = dict(total_candidates=len(rows), total_pages=pages, choice_page=page,
                  choice_page_size=size, returned=len(result['candidates']),
                  next_choice_page=result['next_choice_page'], stop=page >= pages,
                  instruction='仅核对候选。最多读到 total_pages，stop 为真立即停止，不再遍历明细。',
                  constraint=result.get('constraint'))
    return dict(batch_summary=paging, section_summary=result, next_actions=actions)
