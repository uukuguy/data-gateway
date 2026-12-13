"""Request-local provider grants. Never alter the shared publication runtime."""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import copy
from dataclasses import dataclass, replace
import json
from pathlib import Path

from .platform_contracts import concepts as platform_concepts


@dataclass(frozen=True)
class ProviderGrant:
    providers: frozenset[str]
    mcp_services: frozenset[str] = frozenset()
    investigation_subject: str | None = None
    debug_source_read: bool = False

    def allows(self, tool):
        return (tool.provider_metadata or {}).get('provider_id') in self.providers


grant_valid = ContextVar('grant_valid', default=None)
current_principal = ContextVar('gateway_principal', default=None)
current_grant = ContextVar('gateway_provider_grant', default=None)


def grant_still_valid():
    """Recheck the request credential against the live grant configuration."""
    validate = grant_valid.get()
    return validate is None or validate()


@contextmanager
def access_scope(grant, *, principal=None, validate=None):
    check = grant_valid.set(validate)
    identity = current_principal.set(principal)
    marker = current_grant.set(grant)
    try:
        yield
    finally:
        current_grant.reset(marker)
        current_principal.reset(identity)
        grant_valid.reset(check)


def load_grants(path):
    if not path:
        return {}

    def unique_fields(items):
        fields = {}
        for key, value in items:
            if key in fields:
                raise ValueError('Duplicate access configuration key')
            fields[key] = value
        return fields

    return parse_grants(json.loads(Path(path).read_text(), object_pairs_hook=unique_fields))


def parse_grants(document):
    if not isinstance(document, dict):
        raise ValueError('Provider access configuration must be an object')
    grants = {}
    for token, entry in document.items():
        if not isinstance(token, str) or not token.strip() or not isinstance(entry, dict) or not set(entry) <= {'providers','mcp_services','investigation_subject','debug_source_read'} or not entry:
            raise ValueError('Each access token requires explicit providers and/or mcp_services lists')
        providers = entry.get('providers', [])
        services = entry.get('mcp_services', [])
        if not isinstance(services,list) or any(not isinstance(x,str) or not x.strip() or x=='*' for x in services):
            raise ValueError('MCP service grants require explicit IDs')
        if not isinstance(providers, list) or (not providers and not services) or any(not isinstance(p, str) or not p.strip() or p == '*' for p in providers):
            raise ValueError('Provider grants require explicit nonempty provider IDs')
        source_read = entry.get("debug_source_read", False)
        if type(source_read) is not bool:
            raise ValueError("Debug source grant must be boolean")
        subject = entry.get("investigation_subject")
        if "investigation_subject" in entry:
            from .diagnostics import identifier
            if not providers or identifier(subject) is None:
                raise ValueError("Investigation grants require a subject and explicit providers")
        grants[token] = ProviderGrant(frozenset(providers),frozenset(services),subject,source_read)
    return grants


def visible_runtime(runtime):
    """Read-only contract projection; execution always uses the original runtime."""
    grant = current_grant.get()
    if grant is None:
        return runtime
    view = copy(runtime)
    view.access_providers = grant.providers
    view.tools = {name: tool for name, tool in runtime.tools.items() if name in runtime.published and grant.allows(tool)}
    view.published = set(view.tools)
    def groups(collection):
        return {key: replace(group, tools=[t for t in group.tools if t.definition.name in view.tools])
                for key, group in collection.items() if any(t.definition.name in view.tools for t in group.tools)}
    view.groups = groups(runtime.groups)
    view.registrations = groups(runtime.registrations)
    view.schemas = {key: value for group in view.groups.values() for key, value in group.schemas.items()}
    view.concepts = platform_concepts()
    for group in view.groups.values():
        view.concepts.update(group.concepts)
    # Instance data sources are not scoped to provider IDs; omit them from scoped discovery.
    view.data_sources = []
    return view
