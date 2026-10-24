#!/usr/bin/env python3
"""Validate business-only discovery and a real line/station chain over local HTTP MCP."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


async def probe(url, token):
    async with streamablehttp_client(url, headers={'Authorization': 'Bearer ' + token}) as (reader, writer, _):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            names = [t.name for t in (await session.list_tools()).tools]
            async def call(name, arguments):
                result = await session.call_tool(name, arguments)
                if result.isError or result.structuredContent is None:
                    raise RuntimeError('Business MCP call failed: ' + name)
                return result.structuredContent
            scopes = await call('discover_region_scopes', {})
            south = await call('resolve_region_scope', {'scope': '南三区'})
            assert [x['name'] for x in south['data']['members']] == ['华东', '华中', '西南']
            whole = await call('resolve_region_scope', {'scope': '全网'})
            assert whole['data']['source_root_grid_id'] == '0101990100'
            assert whole['data']['statistical_basis'] is None
            north_members = await call('get_region_members', {'scope': '华北', 'limit': 20})
            assert north_members['data']['total_members'] == 482
            page2 = await call('get_region_members', {'scope': '华北', 'limit': 20,
                         'offset': north_members['data']['next_offset'], 'expected_scope_ref': north_members['data']['scope_ref']})
            assert page2['data']['scope_ref'] == north_members['data']['scope_ref']
            assert {x['object_ref']['object_id'] for x in page2['data']['members']}.isdisjoint(
                         x['object_ref']['object_id'] for x in north_members['data']['members'])
            all_members = await call('get_region_members', {'scope': '全网', 'limit': 500})
            assert all_members['data']['root_grid_ids'] == ['0101990100']
            grids = await call('find_business_objects', {'object_type': 'grid', 'name': '北京电网'})
            grid_ref = grids['data']['objects'][0]['object_ref']
            province_members = await call('get_region_members', {'scope':grid_ref,'limit':50})
            assert province_members['data']['total_members'] == 17
            region_objects = {}
            for kind, total in [('substation',751),('generator',158),('line',1659)]:
                inventory = await call('list_region_objects', {'scope':grid_ref,'object_type':kind,'limit':5})
                assert inventory['data']['total_objects'] == total
                region_objects[kind] = inventory
            primary_resources = await call('summarize_region_resources', {'scope':grid_ref})
            assert primary_resources['data']['total_plants'] == 105
            assert sum(g['plant_count'] for g in primary_resources['data']['groups']) == 105
            assert primary_resources['data']['groups_mutually_exclusive']
            metrics = await call('list_object_metrics', {'object_ref': grid_ref})
            power = next(m for m in metrics['data']['metrics'] if m['measurement_id'] == '11012001')
            assert power['unit'] == 'MW'
            metric_ref = next(o['metric_ref'] for o in power['query_options'] if o['sample_seconds'] == 60)
            availability = await call('get_metric_availability', {'metric_ref':metric_ref,'start_year':2024,'end_year':2026,'source_id':'0021110000'})
            assert availability['data']['years'][0]['sources'][0]['record_count'] == 8784
            assert availability['data']['years'][1]['sources'][0]['record_count'] == 4656
            assert availability['data']['years'][2]['status'] == 'partition_missing'
            assert not availability['data']['continuous_coverage_verified']
            sources = await call('discover_metric_sources', {'metric_ref': metric_ref,
                'start_time':'2025-06-01T00:00:00+08:00','end_time':'2025-06-01T00:05:00+08:00'})
            assert sources['data']['scan_complete']
            selected = next(s for s in sources['data']['sources'] if s['source_id'] == '0021110000')
            assert selected['non_null_records'] == 5
            assert selected['coverage']['valid_ratio'] == 1
            assert selected['coverage']['complete']
            operation = await call('query_object_series', {'metric_ref': metric_ref, 'source_id':selected['source_id'],
                                  'start_time':'2025-06-01T00:00:00+08:00','end_time':'2025-06-01T00:05:00+08:00'})
            assert len(operation['data']['points']) == 5
            assert operation['data']['points'][0]['value'] == 6061.34
            resource_list = await call('list_power_resources', {'resource_type': 'storage', 'limit': 5})
            resource_ref = next(r['object']['object_ref'] for r in resource_list['data']['resources'] if r['object'])
            resource = await call('get_power_resource', {'object_ref': resource_ref})
            storage = next(p for p in resource['data']['profiles'] if p['resource_type'] == 'storage')
            assert storage['parameters'][0]['unit'] == 'MW'
            assert storage['parameters'][1]['unit'] == 'MWh'
            resource_types = await call('discover_power_resource_types', {})
            assert len(resource_types['data']['resource_types']) == 11
            regional_resources = await call('list_power_resources', {'resource_type':'storage','scope':'华北','limit':5})
            assert regional_resources['data']['total_resources'] == 128
            regional_page2 = await call('list_power_resources', {'resource_type':'storage','scope':'华北','limit':5,
                'offset':regional_resources['data']['next_offset'],'expected_scope_ref':regional_resources['data']['scope_ref']})
            assert {r['source_id'] for r in regional_resources['data']['resources']}.isdisjoint(r['source_id'] for r in regional_page2['data']['resources'])
            nuclear_resources = await call('list_power_resources', {'resource_type':'nuclear','scope':'华北','limit':5})
            assert nuclear_resources['data']['total_resources'] == 3
            sections = await call('find_business_objects', {'object_type': 'section', 'name': '锦府送出通道'})
            section = await call('get_section_definition', {'object_ref': sections['data']['objects'][0]['object_ref']})
            assert section['status'] == 'partial'
            assert section['data']['definition']['declared_member_count']['source_value'] == 10
            assert section['data']['members'] is None
            extra_operations = []
            for kind, identifier, metric_id, start, end, expected in [
                ('plant', '01111300001315', '30022001', '2025-05-12T22:00:00+08:00', '2025-05-12T22:01:00+08:00', -0.145),
                ('winding', '131213000000032342', '00002002', '2025-02-05T03:00:00+08:00', '2025-02-05T03:01:00+08:00', 0.0),
                ('storage_unit','016051000000000066','00006016','2024-03-04T09:00:00+08:00','2024-03-04T09:01:00+08:00',0.25),
                ('line_end','121014000000141558','00002001','2026-02-04T06:00:00+08:00','2026-02-04T06:01:00+08:00',340.6084)]:
                objects_page = await call('find_business_objects', {'object_type': kind, 'object_id': identifier})
                found_metrics = await call('list_object_metrics', {'object_ref': objects_page['data']['objects'][0]['object_ref']})
                while not any(m['measurement_id'] == metric_id for m in found_metrics['data']['metrics']):
                    next_offset = found_metrics['data']['next_offset']
                    assert next_offset is not None, 'Required source metric definition was not found'
                    found_metrics = await call('list_object_metrics', {'object_ref': objects_page['data']['objects'][0]['object_ref'], 'offset': next_offset})
                metric = next(m for m in found_metrics['data']['metrics'] if m['measurement_id'] == metric_id)
                ref = metric['query_options'][0]['metric_ref']
                found_sources = await call('discover_metric_sources', {'metric_ref': ref, 'start_time': start, 'end_time': end})
                expected_source={'storage_unit':'0021510000','line_end':'0021990101'}.get(kind,'0021130000')
                selected_source = next(r for r in found_sources['data']['sources'] if r['source_id'] == expected_source)
                values = await call('query_object_series', {'metric_ref': ref, 'source_id': selected_source['source_id'],
                    'start_time': start, 'end_time': end})
                assert values['data']['points'][0]['value'] == expected
                if kind=='storage_unit':
                    assert values['status']=='partial' and not metric['unit']
                if kind=='line_end':
                    assert len(found_sources['data']['sources']) == 3
                extra_operations.append({'object_type': kind, 'metric': metric, 'sources': found_sources, 'series': values})
            weather_objects = await call('find_business_objects', {'object_type': 'grid', 'object_id': '0101420502'})
            weather = await call('query_grid_weather', {'object_ref': weather_objects['data']['objects'][0]['object_ref'],
                'start_time': '2025-06-12T10:00:00+08:00', 'end_time': '2025-06-12T10:01:00+08:00', 'source_id': '0021990100'})
            assert weather['data']['observations'][0]['metrics']['temperature']['source_value'] == '26.80'
            assert weather['data']['observations'][0]['metrics']['pressure']['source_value'] is None
            weather_stations = await call('find_weather_stations', {'name':'玛多'})
            linked_station = next(s for s in weather_stations['data']['stations'] if s['object']['object_ref']['object_id']=='900463000000000001')
            assert linked_station['station']['name'] == '玛多变'
            assert linked_station['grid']['name'] == '青海果洛电网'
            weather_in_scope = await call('find_weather_stations', {'scope':linked_station['grid']['object_ref'],'limit':50})
            assert any(s['object']['object_ref']==linked_station['object']['object_ref'] for s in weather_in_scope['data']['stations'])
            weather_alignment = await call('align_grid_weather_with_metric', {'metric_ref':metric_ref,
                'start_time':'2025-06-01T00:00:00+08:00','end_time':'2025-06-01T00:05:00+08:00',
                'measurement_source_id':'0021110000','weather_source_id':'0021990100'})
            assert weather_alignment['data']['rows'][0]['status'] == 'matched'
            assert weather_alignment['data']['rows'][0]['measurement']['value'] == 6061.34
            assert weather_alignment['data']['rows'][0]['weather_records'][0]['metrics']['temperature']['source_value'] == '19.80'
            assert weather_alignment['data']['measurement_points_not_on_weather_axis'] == 4
            events = await call('query_distribution_events', {'event_type': 'breaker_signal',
                'start_time': '2026-01-01T00:00:00+08:00', 'end_time': '2026-01-02T00:00:00+08:00'})
            assert events['status'] == 'partial' and len(events['data']['events']) > 0
            routes = await call('find_transfer_routes', {'route_type': 'corridor', 'route_id': '043099010003000765'})
            plans = await call('query_transfer_plans', {'route_ref': routes['data']['routes'][0]['route_ref'],
                'trading_date': '2024-08-05', 'plan_type': 'day_ahead'})
            assert plans['status'] == 'partial' and len(plans['data']['plans']) > 0
            assert len(plans['data']['plans'][0]['slots']) == 96
            assert not plans['data']['selected_latest']
            assert plans['data']['plans'][0]['unit'] == 'MWh'
            path_routes = await call('find_transfer_routes', {'route_type':'corridor','route_id':'043099010003000135'})
            path_members = await call('get_transfer_route_paths', {'route_ref':path_routes['data']['routes'][0]['route_ref'],
                'path_id':'043199010004072858'})
            assert len(path_members['data']['paths']) == 1
            assert len(path_members['data']['paths'][0]['members']) > 0
            assert all(m['direction']['status']=='resolved' for m in path_members['data']['paths'][0]['members'])
            outage_overlap = await call('query_distribution_events', {'event_type':'transformer_outage',
                'start_time':'2026-01-11T09:00:00+08:00','end_time':'2026-01-11T10:00:00+08:00',
                'device_id':'170335010000157906','time_selection':'overlap'})
            assert len(outage_overlap['data']['events']) > 0
            assert outage_overlap['data']['events'][0]['occurred_at'].startswith('2026-01-11 08:00:00')
            assert outage_overlap['data']['events'][0]['catalog_context']['device_status'] == 'not_found'
            outage_summary = await call('summarize_distribution_outages', {'start_time':'2026-01-11T09:00:00+08:00',
                'end_time':'2026-01-11T10:00:00+08:00','device_id':'170335010000157906'})
            assert outage_summary['data']['groups'][0]['observed_closed_union_seconds'] == 3600
            assert not outage_summary['data']['actual_total_outage_verified']
            catalog = await call('discover_business_services', {})
            candidates = await call('find_business_objects', {'object_type': 'line', 'name': '吴塘Ⅱ线'})
            objects = candidates['data']['objects']
            # Fixed expected source identity is a test oracle, not an agent selection heuristic.
            line = next(x for x in objects if x['object_ref']['object_id'] == '120199010200000001')
            detail = await call('get_business_object', {'object_ref': line['object_ref']})
            relations = {r['relation']: r for r in detail['data']['relations']}
            assert relations['start_station']['status'] == 'resolved'
            assert relations['end_station']['status'] == 'resolved'
            assert relations['start_station']['targets'][0]['name'] == '练塘站'
            assert relations['end_station']['targets'][0]['name'] == '东吴站'
            station = await call('get_business_object', {'object_ref': relations['start_station']['targets'][0]['object_ref']})
            assert station['data']['object']['name'] == '练塘站'
            connectivity = await call('get_network_connectivity', {'station_refs': [station['data']['object']['object_ref']], 'max_lines': 100})
            assert connectivity['status'] == 'partial'
            assert any(x['object']['object_ref'] == line['object_ref'] for x in connectivity['data']['lines'])
            assert not connectivity['data']['quality']['electrical_bus_reduction_performed']
            semantic_catalog = await call('search_data_catalog', {'query':'气象站','limit':5})
            assert semantic_catalog['data']['tables']
            semantic_table = await call('describe_data_table', {'table':'SG_COM_WEATHERSTATION_B'})
            near = next(c for c in semantic_table['data']['columns'] if c['name']=='NEAR_STATION')
            assert any(x['target_table'].endswith('SG_CON_COMMONSUBSTATION_B') for x in near['declared_links'])
            exploration_request = {'table':'SG_CON_PWRGRID_B','columns':['t.ID','t.NAME'],
                'filters':[{'field':'t.ID','op':'eq','value':'0101110000'}]}
            prepared = await call('prepare_data_query', {'request':exploration_request})
            explored = await call('execute_data_query', {'request':exploration_request,'expected_query_ref':prepared['data']['query_ref']})
            assert explored['data']['rows']==[{'t.ID':'0101110000','t.NAME':'北京电网'}]
            assert explored['data']['semantic_context'][0]['registered_business_objects'][0]['object_type']=='grid'
            profile = await call('profile_data_table', {'table':'SG_CON_PWRGRID_B','columns':['ID','NAME'],'sample_rows':3})
            assert profile['data']['sample_rows']==3
            relation_check = await call('check_data_relation', {'left_table':'SG_COM_WEATHERSTATION_B','left_field':'NEAR_STATION',
                'right_table':'SG_CON_COMMONSUBSTATION_B','right_field':'ID','sample_rows':2})
            reverse = await call('find_related_objects', {'object_ref':station['data']['object']['object_ref'],
                'source_type':'line','relation':'start_station','limit':5})
            assert reverse['data']['objects']
            coverage_report = await call('get_metric_coverage_report', {'queries':[{'metric_ref':metric_ref}],
                'start_time':'2025-06-01T00:00:00+08:00','end_time':'2025-06-01T00:05:00+08:00','cache_mode':'refresh'})
            assert coverage_report['data']['all_windows_queried']
            coverage_index = await call('list_metric_coverage_index', {'metric_ref':metric_ref})
            assert coverage_index['data']['entries']
            alignment = await call('align_object_metrics', {'queries':[{'metric_ref':metric_ref,'source_id':'0021110000'}],
                'start_time':'2025-06-01T00:00:00+08:00','end_time':'2025-06-01T00:05:00+08:00','bin_seconds':300})
            assert alignment['data']['series'][0]['bins'][0]['valid_points']==5
            exploration = {'catalog':semantic_catalog,'description':semantic_table,'prepared':prepared,'query':explored,
                'profile':profile,'relation_check':relation_check,'reverse':reverse,'coverage':coverage_report,'coverage_index':coverage_index,'alignment':alignment}
            return {'exploration':exploration,'weather_stations':weather_stations, 'weather_stations_in_scope':weather_in_scope, 'weather_alignment':weather_alignment, 'outage_summary':outage_summary, 'province_members':province_members, 'region_objects':region_objects, 'primary_resources':primary_resources, 'metric_availability':availability, 'resource_types':resource_types, 'regional_resources':regional_resources, 'regional_resources_page2':regional_page2, 'nuclear_resources':nuclear_resources, 'path_members':path_members, 'outage_overlap':outage_overlap, 'weather': weather, 'events': events, 'routes': routes, 'plans': plans, 'resource_inventory': resource_list, 'resource': resource, 'section': section, 'extra_operations': extra_operations, 'metric_sources': sources, 'metrics': metrics, 'operation': operation, 'north_members': north_members, 'north_members_page2': page2, 'state_grid_members': all_members, 'region_scopes': scopes, 'south_three': south, 'whole_grid': whole, 'connectivity': connectivity, 'status': 'passed', 'transport': 'streamable-http', 'tools': names,
                    'requests_require_physical_tables': False, 'source_database_contacted': False,
                    'scope': 'Exact object identity and direct station relationships; not regional electrical topology',
                    'catalog': catalog, 'candidates': candidates, 'line': detail, 'station': station}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=Path('config/gateway.database.sqlite.json'))
    parser.add_argument('--output', type=Path, default=Path('docs/validation/business-services-2026-10-24'))
    parser.add_argument('--port', type=int, default=19002)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    os.environ['NO_PROXY'] = os.environ['no_proxy'] = '127.0.0.1,localhost'
    token = secrets.token_hex(32)
    env = dict(os.environ, DATA_GATEWAY_TOKEN=token)
    with (args.output / 'server.log').open('w') as log:
        process = subprocess.Popen([sys.executable, '-m', 'data_gateway', '--config', str(args.config.resolve()),
                                    '--transport', 'streamable-http', '--host', '127.0.0.1', '--port', str(args.port)],
                                   env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(40):
                if process.poll() is not None:
                    raise RuntimeError('Validation gateway exited before startup')
                try:
                    if httpx.get(f'http://127.0.0.1:{args.port}/health', timeout=1, trust_env=False).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(.25)
            else:
                raise RuntimeError('Gateway health check timed out')
            report = asyncio.run(probe(f'http://127.0.0.1:{args.port}/mcp', token))
            (args.output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
            print('Business services HTTP MCP passed: objects, operation, resources, weather, events, plans, sections and bounded connectivity')
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == '__main__':
    main()
