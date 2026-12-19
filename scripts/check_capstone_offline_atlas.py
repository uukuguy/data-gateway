"""Exercise fixed read-only Capstone plans against the local national snapshot."""
import asyncio
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from capstone_agent import gateway_connections
from capstone_agent.gateway_connections import GatewayConnectionRegistry
from capstone_agent.gateway_discovery_map import directory_facts
from capstone_agent.gateway_retrieval_plan import run_readonly_retrieval_plan

ROOT = Path(__file__).resolve().parents[1]
BUS = 'discover_national_bus'
DIRECTORY = 'search_national_directory'
MEASUREMENTS = 'discover_national_measurements'
GRID = 'SG_CON_PWRGRID_B'


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def step(name, tool, **args):
    return dict(step_id=name, connection_id='local', tool_name=tool, args_template=args)


def metrics(result):
    return [n for n in directory_facts(result)['nodes'] if n['kind'] == 'metric']


def preview(result):
    module = Path(gateway_connections.__file__).parent / 'resources/tool-result-context.mjs'
    with TemporaryDirectory() as tmp:
        receipt = subprocess.run(
            ['node', str(ROOT / 'scripts/check_capstone_atlas_preview.mjs'), str(module), tmp],
            input=json.dumps(result), text=True, stdout=subprocess.PIPE, check=True, timeout=20,
        )
    return json.loads(receipt.stdout)


def exercise(registry, revision):
    registry.select('local')
    _, access = registry.access_for('local')
    catalog = access.publication()['catalog']
    names = ['data_gateway_' + name for name in (BUS, DIRECTORY, MEASUREMENTS)]
    check(names[0] in catalog['entry_tools'], 'Missing discovery entry')
    contracts = asyncio.run(access.client.exact_contracts(names, catalog))
    check(set(contracts) == set(names), 'Missing discovery contracts')

    def plan(*steps):
        output = run_readonly_retrieval_plan(registry, dict(steps=list(steps)))
        for record in output['steps']:
            result = record['result']
            provenance = result['provenance']
            check(provenance['source_requests'] == 0 and provenance['data_environment'] == 'offline_snapshot',
                  'Unexpected provider access')
            snapshot = result['data']['snapshot']
            check(snapshot['revision'] == revision and not snapshot['live_data_verified'], 'Wrong snapshot')
        return output

    stops = []

    def stopped(output, gap, completed=(), *, terminal=False):
        stops.append(gap)
        records = output['steps']
        check(output['status'] == 'failed' and list(output['data_handles']) == list(completed)
              and len(records) == len(completed) + 1, 'Plan continued beyond missing evidence')
        last = records[-1]
        result = last['result']
        check(last['status'] == 'unverified' and last['coverage'] == 'partial'
              and gap in {g['reason'] for g in result['gaps']}, 'Unexpected gap handling')
        actions = result['provenance']['next_actions']
        if terminal or gap == 'offline_binding_unavailable':
            check(not actions, 'Missing binding must stop execution')
        else:
            check(len(actions) == 1 and actions[0]['tool'] == DIRECTORY
                  and actions[0]['arguments']['access_mode'] == 'cache', 'Expected one offline directory check')
        return result

    lookup = step('metric', DIRECTORY, kind='metrics', table=GRID, query='51032001')
    binding = step('binding', MEASUREMENTS, method='PwrgridConMeasure',
                   object_ids=['0101340000'], metric_id='51032001')
    goals = dict(business_goals=['负荷', '风电', '光伏', '新能源渗透率'], object_name='安徽电网',
                 start_time='2026-06-01T00:00:00+08:00', end_time='2026-06-02T00:00:00+08:00')
    missing = 'offline_object_directory_unavailable'
    unresolved = 'metric_definition_unresolved'
    snapshot = 'needs_object_snapshot'
    for scope, expected, states in [
        ('含低压分布式口径', ['51032001'], [snapshot] + ['needs_metric_disambiguation'] * 2),
        ('全社会口径', [], [unresolved] * 3),
        ('全口径优先', ['21032001', '23052001', '23062001'], [snapshot] * 3),
        ('直调口径', ['44032001'], [snapshot, unresolved, unresolved]),
    ]:
        result = stopped(plan(lookup, step('goals', BUS, business_scope=scope, **goals), binding),
                         missing, ('metric',))
        resolutions = result['data']['business_resolutions']
        check([r['state'] for r in resolutions] == states + ['needs_component_selection'],
              'Unexpected resolution states for ' + scope)
        check([n['identity'][-1] for n in metrics(result)] == expected, 'Wrong batch metric projection for ' + scope)
    for term, expected in [('全社会负荷', []), ('全口径光伏', ['23062001']), ('全口径负荷', ['21032001'])]:
        result = stopped(plan(step('named', BUS, business_goal=term, object_name='安徽电网'), binding), missing)
        check([n['identity'][-1] for n in metrics(result)] == expected, 'Wrong scope in ' + term)
    for args, reason in [
        (dict(object_type='发电机', plant_name='示例电厂', business_goal='有功功率'), missing),
        (dict(object_type='直流系统', object_names=['甲直流','乙直流'], business_goal='输电功率'), missing),
        (dict(business_goal='省间通道'), 'offline_topology_unavailable'),
    ]:
        stopped(plan(step('group', BUS, **args), binding), reason, terminal=True)
    solar = step('solar', BUS, business_goal='含低压分布式口径光伏有功功率', object_name='安徽电网')
    check([n['identity'][-1] for n in metrics(stopped(plan(solar, lookup), missing))] == ['51112001'],
          'Wrong explicit solar metric')
    stopped(plan(binding, lookup), 'offline_binding_unavailable')

    # Reproduce the original client wording. A partial plan cannot advance to a binding.
    manual = step('components', BUS, object_name='安徽电网', object_type='电网', sample_minutes=1,
                  business_goals=['调度口径风电有功功率', '含低压分布式口径光伏有功功率', '含低压分布发受电电力'],
                  start_time='2026-12-01T00:00:00+08:00', end_time='2026-12-02T00:00:00+08:00')
    discovery = stopped(plan(manual, binding), missing)
    action = discovery['provenance']['next_actions'][0]
    ids = ['16012001', '51112001', '51032001']
    check(action['arguments']['queries'] == ids and action['arguments']['table'] == GRID,
          'Wrong component declarations')
    # Only the suggested metadata operation is run as a separate read-only plan.
    lookup_result = plan(step('declarations', DIRECTORY, **action['arguments']))
    directory = lookup_result['steps'][0]['result']
    check(lookup_result['status'] == 'ok' and not directory['provenance']['next_actions']
          and {node['identity'][-1] for node in metrics(directory)} == set(ids), 'Directory follow-up failed')

    second = step('components', BUS, object_name='安徽电网',
                  business_goals=['调度口径风电有功功率', '含低压分布式口径光伏有功功率', '电网含低压分布式发受电电力'],
                  start_time='2026-12-01T00:00:00+08:00', end_time='2026-12-02T00:00:00+08:00')
    replay = stopped(plan(second, binding), missing)
    for result in (discovery, replay):
        data = result['data']
        items = data['business_resolution_summary']['items']
        check([i['measurement_id'] for i in items] == ids and all(
            i['state'] == 'needs_object_snapshot' and 'object_directory' in i['missing_inputs']
            and i['name'] == r['metric']['NAME_CHN'] and i['business_goal'] == r['business_goal']
            for i, r in zip(items, data['business_resolutions'], strict=True)), 'Lost goal evidence')
        for resolution in data['business_resolutions']:
            path = resolution['atlas_metric_candidates_ref']
            index = int(path.split('/')[3])
            check(path == f'/data/choice_points/{index}/candidates' and any(
                c['MEAS_ID'] == resolution['metric']['MEAS_ID']
                for c in data['choice_points'][index]['candidates']), 'Invalid candidate reference')
    projection = preview(replay)

    seen = set()
    page = 1
    while page:
        output = plan(step('page', DIRECTORY, kind='metrics', table=GRID, page_index=page, limit=200))
        check(output['status'] == 'ok', 'Directory page unavailable')
        result = output['steps'][0]['result']
        data = result['data']
        nodes = metrics(result)
        check(len(nodes) == len(data['rows']) and all(
            n['identity'][:2] == ['snapshot:' + revision, '0101'] and n['type_label'] == '电网'
            for n in nodes), 'Incorrect grid metric labels')
        seen.update(n['identity'][-1] for n in nodes)
        next_page = data.get('next_page')
        check(next_page is None or (next_page == page + 1 and page * 200 < data['reported_count']),
              'Invalid directory pagination')
        page = next_page
    check(len(seen) == data['reported_count'] and '51032001' in seen, 'Incomplete grid directory')
    return dict(revision=revision[:12], grid_metrics=len(seen), plans_stopped=len(stops), component_ids=ids,
                preview=projection, source_requests=0)


def exercise_replay(registry):
    from types import SimpleNamespace
    from scripts.ask_private_national_grid import answer
    from scripts.replay_national_grid_day import replay_grid

    registry.select('local')
    _, access = registry.access_for('local')
    catalog = access.publication()['catalog']
    check('data_gateway_discover_national_bus' in catalog['entry_tools'], 'Missing national entry')

    class Session:
        async def call_tool(self, name, args):
            value = await access.client.call('data_gateway_' + name, args, catalog)
            check(not value.get('isError'), name)
            packet = value['structuredContent']
            check(packet['provenance']['data_environment'] == 'private_offline_replay', 'Wrong source')
            return SimpleNamespace(structuredContent=packet)

    question = (ROOT / 'runtime/atlas-replay/question.txt').read_text().strip()
    import httpx
    entries = {k: catalog['tools'][k]['description'][:320] for k in catalog['entry_tools']}
    with httpx.Client(base_url='http://127.0.0.1:11434', trust_env=False, timeout=60) as client:
        reply = client.post('/api/chat', json=dict(
            model='Qwen3-4B-Instruct-2507:Q8_0',
            messages=[dict(role='system', content='根据工具用途选择第一步工具，只返回工具名称。'
                           + json.dumps(entries, ensure_ascii=False)), dict(role='user', content=question)],
            stream=False, format=dict(type='string', enum=list(entries)),
            options=dict(temperature=0, seed=42, num_predict=80)))
        reply.raise_for_status()
        entry = json.loads(reply.json()['message']['content'])
    check(entry in entries, 'Model selected an unpublished entry')
    actual = asyncio.run(answer(Session(), question, entry=entry.removeprefix('data_gateway_')))
    reference = replay_grid('安徽电网', '2026-12-01')
    check(actual['peak_time'] == reference['peak_times'][0], 'Peak timestamp mismatch')
    for key in ('aligned', 'peak_percent', 'renewable', 'received'):
        check(actual[key] == reference[key], 'Mismatch in ' + key)
    return dict(environment='private_offline_replay', entry=entry, aligned=actual['aligned'], peak_verified=True)


def main():
    connection = json.loads((ROOT / 'runtime/connections/local-integration.json').read_text())
    applied = json.loads((ROOT / 'runtime/integration/service/.gateway.applied.json').read_text())
    provider = applied['tool_connections']['epri-national-dispatch-bus']
    replay = bool(provider.get('private_replay_path'))
    snapshot = provider.get('metadata_only') is True and provider.get('offline_catalog_path')
    check(connection['url'] == 'http://127.0.0.1:18001/mcp' and (snapshot or replay)
          and not provider.get('url'), 'Local snapshot or replay required')
    manifest = dict(schema='capstone-data-gateway/2', resource_id='data-gateway',
                    namespace='data_gateway_', admission='trusted-service-safe-effects')
    with TemporaryDirectory() as tmp:
        registry = GatewayConnectionRegistry(Path(tmp), manifest, seeds=[
            dict(id='local', label='Local', connection=connection)])
        try:
            print(json.dumps(exercise_replay(registry) if replay else exercise(registry, provider['offline_catalog_revision'])))
        finally:
            registry.close()


if __name__ == '__main__':
    main()
