"""Task-local source selection from the current authorized MCP listing."""

import hashlib
import json

from .capability_summary import DISCOVERY_ROLE, SOURCE_DESCRIPTION, discovery_entry

GUARDS = {
    "expected_data_environment",
    "expected_source_sha256",
    "expected_service_sha256",
}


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

    def permits(self, name):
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
                if key not in GUARDS
            },
        }
        if "required" in schema:
            visible["required"] = [
                key for key in schema["required"] if key not in GUARDS
            ]
        return visible

    def prepare(self, name, args):
        if name in self.descriptions:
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
        if any(key in args and args[key] != value for key, value in guards.items()):
            raise ValueError("Arguments conflict with the reviewed source")
        return {**args, **guards}

    def accept(self, name, result):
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
                self.reviewed[provider] = guards
                return result
        else:
            provider = self.readers[name]
            if (
                guards
                and guards == self.reviewed.get(provider)
                and consistent_provenance(result, self.environment, guards)
            ):
                return result
        self.reviewed.pop(provider, None)
        return {
            "status": "unavailable",
            "gaps": [
                f"Source identity or environment not verified for {self.environment}. Rediscover a matching service."
            ],
        }
