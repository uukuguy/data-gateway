"""Pin model-visible tools and evidence to the task's authorized MCP publication."""

import json

from pydantic import AnyUrl

from .agent_environment import EvidenceInvalidated
from .progressive_discovery import BASE, EXTENSION, encode_request, fingerprint


class TaskPublication:
    def __init__(self, session, declaration):
        self.session = session
        self.revision = declaration.get("publication_revision")
        self.view = declaration.get("access_view_id")
        self.contracts = {}
        if not all(isinstance(v, str) and v for v in (self.revision, self.view)):
            raise EvidenceInvalidated("网关未提供有效的发布版本和授权范围。")

    async def _read(self, operation, **params):
        uri = (
            BASE
            + operation
            + "/"
            + encode_request(dict(publication_revision=self.revision, **params))
        )
        try:
            response = await self.session.read_resource(AnyUrl(uri))
            packet = json.loads(response.contents[0].text)
        except Exception as exc:
            raise EvidenceInvalidated("无法核对网关授权目录，请重新开始任务。") from exc
        if not (
            isinstance(packet, dict)
            and packet.get("protocol_version") == "1"
            and packet.get("status") == "ok"
            and packet.get("source_accessed") is False
            and packet.get("access_view_id") == self.view
            and packet.get("publication_revision") == self.revision
        ):
            raise EvidenceInvalidated(
                "网关授权或工具发布已变化或无法核对，请重新开始任务。"
            )
        return packet

    @classmethod
    async def discover(cls, session, tools):
        init = getattr(session, "gateway_initialize", None)
        experimental = (
            getattr(getattr(init, "capabilities", None), "experimental", None) or {}
        )
        declaration = experimental.get(EXTENSION)
        if not isinstance(declaration, dict) or declaration.get("version") != "1":
            return None
        self = cls(session, declaration)
        schemas = {t["name"]: fingerprint(t["inputSchema"]) for t in tools}
        params = dict(view="tools", limit=50)
        while True:
            page = await self._read("catalog", **params)
            items = page.get("items")
            if (
                page.get("view") != "tools"
                or page.get("total") != len(tools)
                or not isinstance(items, list)
                or (not items and tools)
            ):
                raise EvidenceInvalidated("授权目录与工具列表不一致。")
            for item in items:
                name = item.get("name")
                revision = item.get("tool_contract_revision")
                if (
                    name not in schemas
                    or name in self.contracts
                    or not isinstance(revision, str)
                    or not revision
                    or item.get("section_fingerprints", {}).get("input_schema")
                    != schemas[name]
                ):
                    raise EvidenceInvalidated("工具名称或参数契约与授权目录不一致。")
                self.contracts[name] = revision
            if (
                page.get("truncated") is False
                and len(self.contracts) == len(tools)
                and not page.get("next_cursor")
            ):
                return self
            cursor = page.get("next_cursor")
            if (
                page.get("truncated") is not True
                or not isinstance(cursor, str)
                or not cursor
                or len(self.contracts) >= len(tools)
            ):
                raise EvidenceInvalidated("授权目录分页不完整。")
            params["cursor"] = cursor

    async def check(self):
        if (await self._read("check")).get("changed") is not False:
            raise EvidenceInvalidated("网关发布版本无法确认，请重新开始任务。")

    def metadata(self, name):
        return {
            EXTENSION: dict(
                version="1",
                access_view_id=self.view,
                expected_publication_revision=self.revision,
                expected_tool_contract_revision=self.contracts[name],
            )
        }

    async def call(self, client, name, args):
        params = dict(name=name, arguments=args, meta=self.metadata(name))
        try:
            returned = await client.request("tools/call", params)
        except Exception:
            # A revoked token can fail at transport level before dispatch.
            await self.check()
            raise
        if returned.get("isError"):
            await self.check()
            packet = returned.get("structuredContent")
            if isinstance(packet, dict) and packet.get("executed") is False:
                error = packet.get("error")
                if isinstance(error, dict) and error.get("code") in {
                    "authorization_view_changed",
                    "publication_changed",
                    "tool_contract_changed",
                    "tool_not_available",
                    "invalid_version_binding",
                }:
                    raise EvidenceInvalidated("网关拒绝使用旧契约，请重新开始任务。")
        return returned


def invalidation_cause(exc):
    """MCP transport task groups can wrap an evidence failure on session exit."""
    if isinstance(exc, EvidenceInvalidated):
        return exc
    if isinstance(exc, BaseExceptionGroup):
        for error in exc.exceptions:
            if cause := invalidation_cause(error):
                return cause
    return None
