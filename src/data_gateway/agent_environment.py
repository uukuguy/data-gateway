"""Task-local source selection from the current authorized MCP listing."""

import hashlib
import json

from .agent_query import REFERENCE, TaskQueries
from .capability_summary import (
    DISCOVERY_ROLE,
    OPERATION_ROLE,
    SOURCE_DESCRIPTION,
    discovery_entry,
)
from .evidence_revision import EvidenceRevision

GUARDS = {
    "expected_data_environment",
    "expected_source_sha256",
    "expected_service_sha256",
}


REVISION = "expected_source_revision"
MANAGED = GUARDS | {REVISION, REFERENCE}
STATIC_ROLES = ("region-scopes/1", "region-resolution/1")
REVISION_ERRORS = (
    "source_changed",
    "region_source_changed",
    "source_revision_mismatch",
    "source_revision_unavailable",
)


class EvidenceInvalidated(RuntimeError):
    """Stop the task before a subsequent model turn can reuse earlier evidence."""


def description_provider(tool):
    meta = tool.get("meta") or {}
    provider = meta.get("data-gateway/provider-id")
    if (
        isinstance(provider, str)
        and provider.strip()
        and meta.get(DISCOVERY_ROLE) == SOURCE_DESCRIPTION
        and discovery_entry(
            meta.get("data-gateway/discovery-entry"), tool.get("annotations")
        )
        and not tool["inputSchema"].get("properties")
    ):
        return provider
    return None


def identity(origin, environment):
    if not isinstance(origin, dict) or origin.get("data_environment") != environment:
        return None
    guards = {"expected_data_environment": environment}
    for role in ("source", "service"):
        value = origin.get(role + "_instance")
        if not isinstance(value, str) or not value.strip():
            return None
        guards["expected_" + role + "_sha256"] = hashlib.sha256(
            json.dumps(value).encode()
        ).hexdigest()
    return guards


def consistent_provenance(value, environment, guards):
    if isinstance(value, list):
        return all(consistent_provenance(item, environment, guards) for item in value)
    if not isinstance(value, dict):
        return True
    if "provenance" in value and identity(value["provenance"], environment) != guards:
        return False
    return all(
        consistent_provenance(item, environment, guards) for item in value.values()
    )


class TaskEnvironment:
    """Keep each provider's verified source identity separate for this task."""

    def __init__(self, environment, tools):
        self.environment = environment
        self.descriptions = {}
        self.readers = {}
        self.reviewed = {}
        self.description_ids = {}
        self.source_groups = {}
        self.versioned = set()
        self.static = set()
        self.pins = {}
        self.bindings = {}
        self.source_modes = {}
        self.platform = {
            tool["name"]
            for tool in tools
            if tool["name"] == "discover_gateway"
            and not (tool.get("meta") or {}).get("data-gateway/provider-id")
            and not tool["inputSchema"].get("properties")
        }
        providers = {}
        for tool in tools:
            provider = description_provider(tool)
            if provider:
                providers.setdefault(provider, []).append(tool["name"])
        for provider, names in providers.items():
            if len(names) == 1:
                self.descriptions[names[0]] = provider
        for tool in tools:
            meta = tool.get("meta") or {}
            provider = meta.get("data-gateway/provider-id")
            if (
                provider in self.descriptions.values()
                and discovery_entry(True, tool.get("annotations"))
                and GUARDS.issubset(tool["inputSchema"].get("properties", {}))
            ):
                self.readers[tool["name"]] = provider
                if REVISION in tool["inputSchema"]["properties"]:
                    self.versioned.add(tool["name"])
                elif meta.get(OPERATION_ROLE) in STATIC_ROLES:
                    self.static.add(tool["name"])

        self.queries = TaskQueries(tools, self.readers)

    def permits(self, name):
        if name in self.queries.executions:
            return self.queries.executions[name] is not None
        return (
            name in self.descriptions or name in self.readers or name in self.platform
        )

    def model_schema(self, tool):
        """The model chooses business arguments. Validate the complete request at dispatch."""
        schema = tool["inputSchema"]
        if tool["name"] not in self.readers:
            return schema
        visible = {
            **schema,
            "properties": {
                key: field
                for key, field in schema["properties"].items()
                if key not in MANAGED
            },
        }
        if "required" in schema:
            visible["required"] = [
                key for key in schema["required"] if key not in MANAGED
            ]
        return visible

    def prepare(self, name, args, *, turn=0):
        if name in self.descriptions:
            self.description_ids.pop(self.descriptions[name], None)
            self.queries.forget(self.descriptions[name])
            self.reviewed.pop(self.descriptions[name], None)
            return args
        if name in self.platform:
            return args
        if name not in self.readers:
            raise ValueError("Tool cannot enforce the required environment")
        provider = self.readers[name]
        if provider not in self.reviewed:
            entry = next(
                key for key, value in self.descriptions.items() if value == provider
            )
            raise ValueError(
                f"Review {entry} for the required environment before reading"
            )
        guards = self.reviewed[provider]
        source = guards["expected_source_sha256"]
        if source in self.pins and name not in self.static:
            if name not in self.versioned:
                raise ValueError("This tool cannot enforce the source revision")
            guards = {**guards, **self.pins[source].guard()}
        if REVISION in args and REVISION not in guards:
            raise ValueError("Only the task can supply the source revision")
        if any(key in args and args[key] != value for key, value in guards.items()):
            raise ValueError("Arguments conflict with the reviewed source")
        return self.queries.prepare(name, {**args, **guards}, turn)

    def accept(self, name, result, *, args=None, turn=0):
        if name in self.platform:
            return result
        guards = identity(result.get("provenance"), self.environment)
        if name in self.descriptions:
            provider = self.descriptions[name]
            data = result.get("data")
            if (
                guards
                and result.get("status") == "ok"
                and isinstance(data, dict)
                and data.get("read_only_api") is True
                and data.get("environment_basis") == "service_configuration"
                and identity(data, self.environment)
                == guards
                == data.get("read_constraints")
            ):
                if self._bind_source(
                    provider,
                    guards,
                    result["provenance"].get("driver"),
                    data.get("source_revision_mode"),
                ):
                    self.reviewed[provider] = guards
                    return result
        else:
            provider = self.readers[name]
            if (
                guards
                and guards == self.reviewed.get(provider)
                and consistent_provenance(result, self.environment, guards)
            ):
                self._check_read(
                    name, provider, guards["expected_source_sha256"], result
                )
                try:
                    self.queries.verify(name, args or {}, result, turn)
                except ValueError as exc:
                    raise EvidenceInvalidated(
                        "查询结果与预检依据不符，任务已停止。"
                    ) from exc
                return result
        self.queries.forget(provider)
        self.reviewed.pop(provider, None)
        return {
            "status": "unavailable",
            "gaps": [
                f"Source identity or environment not verified for {self.environment}. Rediscover a matching service."
            ],
        }

    def link_evidence(self, identifier, item):
        """Link accepted evidence to the precise description reviewed before dispatch."""
        self.queries.link_evidence(identifier, item)
        name = item["tool"]
        if name in self.platform:
            return {}
        described = name in self.descriptions
        provider = self.descriptions[name] if described else self.readers[name]
        if item["result"].get("status") != "ok":
            if described:
                self.reviewed.pop(provider, None)
                self.description_ids.pop(provider, None)
            return {}
        guards = self.reviewed.get(provider)
        if not guards:
            raise EvidenceInvalidated("缺少已核对的服务自述。")
        source = guards["expected_source_sha256"]
        group = self.source_groups.setdefault(source, len(self.source_groups) + 1)
        links = {"source_group": group}
        if described:
            self.description_ids[provider] = identifier
        else:
            if provider not in self.description_ids:
                raise EvidenceInvalidated("未保存本次读取对应的服务自述。")
            links["source_description_id"] = self.description_ids[provider]
        item.update(links)
        return links

    def _bind_source(self, provider, guards, driver, mode):
        source = guards["expected_source_sha256"]
        binding = (guards, driver, mode)
        if provider in self.bindings and self.bindings[provider] != binding:
            raise EvidenceInvalidated("服务来源或版本策略已变化，请重新开始任务。")
        if source in self.source_modes and self.source_modes[source] != (driver, mode):
            raise EvidenceInvalidated("同一来源的版本策略不一致，请重新核对服务。")
        if (driver == "sqlite") != (mode == "sqlite-v1"):
            return False
        if driver == "sqlite":
            self.pins.setdefault(source, EvidenceRevision())
        self.source_modes[source] = (driver, mode)
        self.bindings[provider] = binding
        return True

    def _check_read(self, name, provider, source, result):
        if result["provenance"].get("driver") != self.bindings[provider][1]:
            raise EvidenceInvalidated("服务驱动已变化，请重新开始任务。")
        if source not in self.pins or name in self.static:
            return
        error = result.get("error")
        if isinstance(error, dict) and error.get("reason") in REVISION_ERRORS:
            raise EvidenceInvalidated(
                "来源版本变化或不可核验，本次任务已停止，请重新取证。"
            )
        if result.get("status") == "ok":
            data = result.get("data")
            try:
                self.pins[source].observe(data if isinstance(data, dict) else {})
            except ValueError as exc:
                raise EvidenceInvalidated(
                    "来源版本变化或缺失，本次任务已停止，请重新取证。"
                ) from exc
