"""Turn-scoped tool selection over the task's already filtered MCP definitions."""

import json

SELECT = "select_task_tools"
PAGE = 8
SELECTOR = {
    "type": "function",
    "function": {
        "name": SELECT,
        "description": "按关键词搜索并加载一页工具，留空可遍历。也可按完整名称加载一组工具。新选择下一轮生效并替换上一次选择。仅查本次授权目录，不取业务数据。",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "maxLength": 200,
                    "description": "工具名、服务名、用途或别名中的连续文字",
                },
                "offset": {"type": "integer", "minimum": 0},
                "names": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": PAGE,
                    "uniqueItems": True,
                    "items": {"type": "string"},
                },
            },
            "additionalProperties": False,
        },
    },
}
GUIDE = (
    "\n本次授权目录较大。用 select_task_tools 搜索并加载工具，按 next_offset 翻页，"
    "或指定 names 同时选取相关工具。仅下一轮起可调用加载的工具。每轮最多选择一次。"
    "搜索未命中时换关键词或留空浏览，不能由此判断业务数据缺失。"
    "需要服务自述时可搜索 source-description/1。"
)


class ToolMenu:
    def __init__(self, tools, definitions, extra, descriptions):
        self.entries = {d["function"]["name"]: d for d in definitions}
        self.extra = extra
        self.enabled = (
            len(definitions) + len(extra) > 48
            or len(json.dumps(definitions + extra, ensure_ascii=False).encode()) > 65536
        )
        self.selected = []
        self.base = []
        if not self.enabled:
            return
        if SELECT in self.entries:
            raise ValueError("MCP tool name collides with task selector")
        self.search = {}
        for tool in tools:
            name = tool["name"]
            meta = tool.get("meta") or {}
            terms = [name, self.entries[name]["function"]["description"]]
            for field in ("provider-id", "toolset", "operation-role", "discovery-role"):
                term = meta.get("data-gateway/" + field)
                if isinstance(term, str):
                    terms.append(term)
            self.search[name] = "\n".join(terms).casefold()
            if name == "discover_gateway" and not meta.get("data-gateway/provider-id"):
                self.base.append(name)
        self.base.extend(sorted(descriptions)[:PAGE])

    def definitions(self):
        if not self.enabled:
            return list(self.entries.values()) + self.extra
        names = dict.fromkeys(self.base + self.selected)
        return [self.entries[name] for name in names] + [SELECTOR] + self.extra

    def select(self, args):
        if "names" in args:
            if len(args) != 1 or any(n not in self.entries for n in args["names"]):
                raise ValueError("names 只能单独使用，且必须是本次任务可用的完整名称。")
            matches = args["names"]
            start = 0
        else:
            query = args.get("query", "").strip().casefold()
            matches = sorted(
                (name for name, text in self.search.items() if query in text),
                key=lambda n: (n.casefold() != query, query not in n.casefold(), n),
            )
            start = args.get("offset", 0)
        page = matches[start : start + PAGE]
        if page:
            self.selected = page
        return dict(
            total=len(matches),
            selected=self.selected,
            next_offset=start + len(page) if start + len(page) < len(matches) else None,
            matches=[
                dict(
                    name=n, description=self.entries[n]["function"]["description"][:180]
                )
                for n in page
            ],
        )
