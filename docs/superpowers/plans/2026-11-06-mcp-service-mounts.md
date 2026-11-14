# Independent MCP service registry and mounts implementation

Use subagent-driven-development; shared dirty workspace, no unsolicited commits or rollback of unrelated changes.

- Registry worker owns mcp_services.py/tests: bounded atomic private registry, secret redaction, management operations and live MCP catalog refresh (no tool flattening). API Registry(root), list_public(allowed_ids=None), async manage(payload), resolve(service_id), generation/revision.
- Proxy worker owns mcp_service_proxy.py/tests: ASGI path dispatcher for /mcp/services/{id}; Registry injected, authorization callback injected; native HTTP streaming/session isolation, no business wrapping; POST/GET/DELETE, limits, secret/header isolation and cancellation/notification tests.
- Root owns server.py/provider_access.py/task_ui.py integration: add registry to mcp, discovery field/resource, admin route, Bearer auth projection, proxy dispatcher integration at every HTTP entrypoint.
- Workbench worker owns new mcp-services.html/js and shared-layout navigation, integration docs; existing fixed layout, separate from provider board; admin bridge /api/mcp-services/manage.
- Complete independent service colocation on63/local, verify66 exact source; server fixtures and fullregression, real two independent services throughgateway, original bus/client isolation; installed wheel and三环境candidate/deployment. Provide private connectionJSON to user first.
