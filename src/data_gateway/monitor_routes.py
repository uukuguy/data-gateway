"""The workbench collector owns one local index and one configured admin target."""

import asyncio
import os
import time
from pathlib import Path
from urllib.parse import urlsplit
import httpx
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route
from .diagnostics import identifier
from .monitor_store import MonitorStore, FILTERS, WIDTH, DAY
from .workbench_layout import ASSETS, render_page


class Monitor:
    def __init__(self, runs, log, url):
        self.path = runs / ".monitor" / "monitor.sqlite"
        self.log = Path(log) if log else None
        address = urlsplit(url or "")
        self.endpoint = (
            address._replace(path="/admin/runtime", query="", fragment="").geturl()
            if address.scheme in ("http", "https") and address.hostname
            else None
        )
        self.store = None
        self.latest = dict(
            runtime=None,
            connection="starting",
            coverage={"state": "starting"},
            updated=None,
        )
        self.routes = [Route("/monitor", self.page), Route("/api/monitor", self.report)]

    async def page(self, request):
        html = render_page("monitor.html", "运行监视", "/monitor")
        return HTMLResponse(
            html.replace("/*monitor-script*/", (ASSETS / "monitor.js").read_text()),
            headers={"Cache-Control": "no-store"},
        )

    async def collect(self):
        async with httpx.AsyncClient(trust_env=False, timeout=0.75) as client:
            while True:
                started = time.monotonic()
                now = int(time.time())
                token = os.getenv("DATA_GATEWAY_MANAGEMENT_TOKEN")
                connection = "not_configured"
                data = None
                if token and self.endpoint:
                    try:
                        response = await client.get(
                            self.endpoint, headers={"Authorization": "Bearer " + token}
                        )
                        response.raise_for_status()
                        packet = response.json()
                        if not isinstance(packet, dict) or not identifier(
                            packet.get("process")
                        ):
                            raise ValueError
                        data = {
                            k: packet.get(k)
                            for k in (
                                "process",
                                "instance_id",
                                "cpu_seconds",
                                "rss_bytes",
                                "active",
                                "jobs",
                                "running_jobs",
                                "jobs_truncated",
                                "unknown",
                                "write_failures",
                            )
                        }
                        connection = "online"
                    except (httpx.HTTPError, ValueError):
                        connection = "unreachable"
                try:
                    if self.store is None:
                        self.store = await asyncio.to_thread(
                            MonitorStore, self.path, self.log
                        )
                    coverage = await asyncio.to_thread(self.store.ingest, now)
                    await asyncio.to_thread(
                        self.store.sample, now, data, coverage["state"] == "ok"
                    )
                except Exception:
                    coverage = {"state": "unavailable"}
                self.latest = dict(
                    runtime=data, connection=connection, coverage=coverage, updated=now
                )
                await asyncio.sleep(max(0.05, 1 - (time.monotonic() - started)))

    async def report(self, request):
        q = request.query_params
        try:
            if set(q) - FILTERS - {"start", "end", "grain", "offset", "limit"} or len(
                q.multi_items()
            ) != len(q):
                raise ValueError
            grain = q.get("grain", "5s")
            end = int(q.get("end", int(time.time()) + 1))
            start = int(q.get("start", end - 900))
            offset = int(q.get("offset", 0))
            limit = int(q.get("limit", 25))
            if (
                grain not in WIDTH
                or not 0 <= offset <= 100000
                or not 1 <= limit <= 100
                or not 0 < start < end <= 4102444800
                or end - start > 367 * DAY
            ):
                raise ValueError
            filters = {k: q[k] for k in FILTERS if k in q}
            if not all(identifier(v) for v in filters.values()):
                raise ValueError
            if not self.store:
                return JSONResponse({"error": "监视索引尚未就绪"}, 503)
            report = await asyncio.to_thread(
                self.store.report, start, end, grain, filters, offset, limit
            )
        except ValueError:
            return JSONResponse(
                {"error": "请核对筛选条件，时间范围最多 2048 个统计桶"}, 400
            )
        return JSONResponse(
            {**report, **self.latest}, headers={"Cache-Control": "no-store"}
        )
