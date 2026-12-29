"""Provider-owned gateway-navigation/1 policy for grid-default (Dameng/SQLite)."""
from __future__ import annotations

from typing import Any

from data_gateway.navigation import SCHEMA


def _clean_actions(actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    for action in actions:
        if not isinstance(action, dict):
            continue
        tool = action.get('tool')
        args = action.get('arguments')
        if isinstance(tool, str) and tool.strip() and isinstance(args, dict):
            cleaned.append({**action, 'tool': tool, 'arguments': dict(args)})
    return cleaned


def attach_navigation(
    response: dict[str, Any],
    actions: list[dict[str, Any]],
    *,
    requires_choice: bool = False,
    review: bool = False,
    reason: str | None = None,
    done: bool = False,
) -> dict[str, Any]:
    """Attach a gateway-navigation/1 receipt obeying project_navigation invariants."""
    if not isinstance(response, dict):
        return response
    cleaned = _clean_actions(actions)
    if cleaned:
        choice = bool(requires_choice)
        decision = 'review' if (choice or review) else 'ready'
    elif requires_choice:
        choice = True
        decision = 'clarify'
    elif done:
        choice = False
        decision = 'done'
    else:
        choice = False
        decision = 'stop'

    provenance = response.setdefault('provenance', {})
    provenance['next_action_scope'] = 'provider'
    provenance['next_actions'] = cleaned
    nav: dict[str, Any] = {
        'schema': SCHEMA,
        'decision': decision,
        'requires_choice': choice,
        'action_count': len(cleaned),
        'repeat_same_input': False,
    }
    if reason:
        nav['reason'] = reason
    provenance['navigation'] = nav
    return response


def navigate_business_objects(response: dict[str, Any]) -> dict[str, Any]:
    if response.get('status') not in {'ok', 'partial'} or not isinstance(response.get('data'), dict):
        return response
    objects = response['data'].get('objects') or []
    truncated = response['data'].get('next_offset') is not None
    if not objects:
        return attach_navigation(response, [], reason='no_matching_objects')
    if len(objects) == 1 and not truncated:
        ref = objects[0].get('object_ref')
        if isinstance(ref, dict):
            return attach_navigation(
                response,
                [
                    {'tool': 'get_business_object', 'arguments': {'object_ref': ref}},
                    {'tool': 'list_object_metrics', 'arguments': {'object_ref': ref}},
                ],
                requires_choice=False,
            )
    actions = [
        {'tool': 'get_business_object', 'arguments': {'object_ref': item['object_ref']}}
        for item in objects[:3]
        if isinstance(item, dict) and isinstance(item.get('object_ref'), dict)
    ]
    return attach_navigation(response, actions, requires_choice=True)


def navigate_object_metrics(response: dict[str, Any]) -> dict[str, Any]:
    if response.get('status') not in {'ok', 'partial'} or not isinstance(response.get('data'), dict):
        return response
    metrics = response['data'].get('metrics') or []
    truncated = response['data'].get('next_offset') is not None
    options: list[dict[str, Any]] = []
    for metric in metrics:
        if not isinstance(metric, dict):
            continue
        for opt in metric.get('query_options') or []:
            if isinstance(opt, dict) and isinstance(opt.get('metric_ref'), dict):
                options.append(opt)
    if not options:
        return attach_navigation(response, [], reason='no_mapped_metrics')

    actions: list[dict[str, Any]] = []
    for opt in options:
        years = [y for y in (opt.get('available_partition_years') or []) if isinstance(y, int) and not isinstance(y, bool)]
        if not years:
            continue
        actions.append({
            'tool': 'get_metric_availability',
            'arguments': {
                'metric_ref': opt['metric_ref'],
                'start_year': min(years),
                'end_year': max(years),
            },
        })
        if len(actions) >= 3:
            break

    if len(options) == 1 and not truncated and len(actions) == 1:
        return attach_navigation(response, actions, requires_choice=False)
    if actions:
        return attach_navigation(response, actions, requires_choice=True)
    return attach_navigation(response, [], requires_choice=True, reason='target_window_required')


def navigate_metric_sources(
    response: dict[str, Any],
    *,
    metric_ref: dict[str, Any],
    start_time: str,
    end_time: str,
) -> dict[str, Any]:
    if response.get('status') not in {'ok', 'partial'} or not isinstance(response.get('data'), dict):
        return response
    data = response['data']
    sources = data.get('sources') or []
    scan_complete = data.get('scan_complete', True) is True
    has_source_col = data.get('has_source_column', True)
    if not sources:
        return attach_navigation(response, [], reason='no_metric_sources')
    if len(sources) == 1 and scan_complete and response.get('status') == 'ok':
        sid = sources[0].get('source_id') if isinstance(sources[0], dict) else None
        args: dict[str, Any] = {
            'metric_ref': metric_ref,
            'start_time': start_time,
            'end_time': end_time,
        }
        if sid and has_source_col is not False:
            args['source_id'] = sid
        return attach_navigation(
            response,
            [{'tool': 'query_object_series', 'arguments': args}],
            requires_choice=False,
        )
    actions: list[dict[str, Any]] = []
    for item in sources:
        if not isinstance(item, dict):
            continue
        sid = item.get('source_id')
        if sid is not None and sid != '':
            actions.append({
                'tool': 'query_object_series',
                'arguments': {
                    'metric_ref': metric_ref,
                    'start_time': start_time,
                    'end_time': end_time,
                    'source_id': sid,
                },
            })
            if len(actions) >= 3:
                break
    if actions:
        return attach_navigation(
            response,
            actions,
            requires_choice=True,
            reason='multiple_or_incomplete_sources',
        )
    return attach_navigation(response, [], requires_choice=True, reason='source_selection_required')


def navigate_data_catalog(response: dict[str, Any]) -> dict[str, Any]:
    if response.get('status') not in {'ok', 'partial'} or not isinstance(response.get('data'), dict):
        return response
    data = response['data']
    readable = [
        item for item in (data.get('tables') or [])
        if isinstance(item, dict) and item.get('readable') is True and item.get('table_ref')
    ]
    complete = data.get('metadata_search_complete', True) is True and data.get('next_offset') is None
    if not readable:
        return attach_navigation(response, [], reason='no_readable_tables')
    if len(readable) == 1 and complete:
        return attach_navigation(
            response,
            [{'tool': 'describe_data_table', 'arguments': {'table': readable[0]['table_ref']}}],
            requires_choice=False,
        )
    actions = [
        {'tool': 'describe_data_table', 'arguments': {'table': item['table_ref']}}
        for item in readable[:3]
    ]
    return attach_navigation(response, actions, requires_choice=True)
