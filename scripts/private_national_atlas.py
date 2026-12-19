"""Local stdio only. Import private historical observations, with no live transport."""

import argparse
import gzip
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from contextvars import ContextVar
from datetime import datetime
from functools import wraps
from pathlib import Path
from types import SimpleNamespace

from epri_national_dispatch_bus import implementation as impl
from epri_national_dispatch_bus.measurements import NationalMeasurements
from epri_national_dispatch_bus.operations import NationalBus
from epri_national_dispatch_bus.source import BridgeError
from mcp.server.fastmcp import FastMCP

ROOT = Path(__file__).resolve().parents[1] / "runtime/atlas-replay"
PACK = ROOT / "atlas.jsonl.gz"
TABLES = {"targets", "records", "atlas_metrics", "atlas_table_families", "atlas_generations"}


def millis(stamp):
    dt = datetime.fromisoformat(stamp)
    if dt.tzinfo is None:
        raise ValueError("需要带时区的时间")
    return int(dt.timestamp() * 1000)


def build():
    with PACK.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    if digest != (ROOT / "atlas.sha256").read_text().split()[0]:
        raise ValueError("离线文件摘要不符")
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        bus = NationalBus(dict(state_path=tmp), call=blocked)
        catalog = bus.directory_catalog()
        with gzip.open(PACK, "rt") as stream, catalog.db() as db:
            db.execute("PRAGMA journal_mode=OFF")
            db.execute("PRAGMA synchronous=OFF")
            db.executescript("""
                CREATE TABLE windows(id INTEGER, method, metric, source, step, lo, hi, obj);
                CREATE TABLE samples(id INTEGER, obj, stamp INTEGER, value, quality);
                CREATE TABLE manifest(defaults, digest);
            """)
            index = 0
            done = False
            for line in stream:
                kind, *args = json.loads(line)
                if done:
                    raise ValueError("回放文件尾部异常")
                if kind == "defaults":
                    db.execute("INSERT INTO manifest VALUES(?,?)", (json.dumps(args[0]), digest))
                elif kind == "window":
                    index += 1
                    method, metric, source, step, start, end, objects = args
                    db.executemany(
                        "INSERT INTO windows VALUES(?,?,?,?,?,?,?,?)",
                        [
                            (index, method, metric, source, step, millis(start), millis(end), obj)
                            for obj in objects
                        ],
                    )
                elif kind == "point":
                    obj, stamp, value, quality = args
                    db.execute(
                        "INSERT INTO samples VALUES(?,?,?,?,?)", (index, obj, millis(stamp), value, quality)
                    )
                elif kind in TABLES:
                    db.execute(f"INSERT INTO {kind} VALUES({','.join('?' for _ in args)})", args)
                elif kind == "done":
                    done = True
                else:
                    raise ValueError("未知记录")
            if not done or not index:
                raise ValueError("回放文件不完整")
            db.execute("CREATE UNIQUE INDEX points_lookup ON samples(id,obj,stamp)")
            db.execute("CREATE INDEX coverage ON windows(method,metric,obj,step,source)")
            db.execute("INSERT INTO settings VALUES('policy',?)", (json.dumps({"enabled": True}),))
            print(
                "任务、样本、目录行",
                index,
                db.execute("SELECT count(*) FROM samples").fetchone()[0],
                db.execute("SELECT count(*) FROM records").fetchone()[0],
            )
        os.replace(catalog.path, ROOT / "atlas.sqlite3")


def blocked(*args):
    raise BridgeError("offline_window_not_captured")


original_window = ContextVar("original_window", default=None)
cadence = ContextVar("cadence", default=1)


def database():
    db = sqlite3.connect((ROOT / "atlas.sqlite3").as_uri() + "?mode=ro&immutable=1", uri=True)
    db.row_factory = sqlite3.Row
    return closing(db)


def captured(db, method, obj, metric, step, lo, hi):
    rows = db.execute(
        """
        SELECT source,id FROM windows WHERE method=? AND obj=? AND metric=? AND step=?
        AND lo<=? AND hi>=? AND (? - lo) % (step*60000)=0 ORDER BY (lo=? AND hi=?) DESC,id DESC
    """,
        (method, obj, metric, step, lo, hi, lo, lo, hi),
    )
    sources = {}
    for source, index in rows:
        sources.setdefault(source, index)
    return sources


def transport(request, timeout):
    if not request.get("service", "").startswith("dcloud.bigdata.measure."):
        blocked()
    p = request["params"]
    results = {}
    with database() as db:
        for item in p["ids"]:
            obj = item["sgDevId"]
            lo, hi = p["startTime"], p["endTime"]
            index = captured(
                db,
                request["method"],
                obj,
                p["measType"],
                p["timeSpace"],
                *(original_window.get() or (lo, hi)),
            ).get(p["dataSourceId"])
            if index is None:
                blocked()
            rows = db.execute(
                "SELECT stamp,value,quality FROM samples WHERE id=? AND obj=? AND stamp>=? AND stamp<? ORDER BY stamp",
                (index, obj, lo, hi),
            )
            results[obj] = [
                dict(time=t, value=v, isNull={"valid": 1, "invalid": 0}.get(q)) for t, v, q in rows
            ]
    return dict(success=True, body=dict(code=200, result=results))


class OfflineMeasurements(NationalMeasurements):
    def _fetch_page(self, query, job_id, shard, timeout):
        plan, _ = self._plan(job_id)
        token = original_window.set((millis(plan.shards[0].start), millis(plan.shards[-1].end)))
        try:
            return super()._fetch_page(query, job_id, shard, timeout)
        finally:
            original_window.reset(token)

    def discover(self, **kwargs):
        token = cadence.set(kwargs.get("sample_minutes", 1))
        try:
            return super().discover(**kwargs)
        finally:
            cadence.reset(token)

    def replay_candidates(self, method, objects, metrics, start, end):
        result = {}
        with database() as db:
            for metric in metrics:
                matches = [
                    captured(db, method, obj, metric, cadence.get(), millis(start), millis(end))
                    for obj in objects
                ]
                sources = set.intersection(*(set(m) for m in matches))
                candidates = []
                for source in sorted(sources):
                    count = sum(
                        db.execute(
                            "SELECT count(*) FROM samples WHERE id=? AND obj=? AND stamp>=? AND stamp<?",
                            (m[source], obj, millis(start), millis(end)),
                        ).fetchone()[0]
                        for m, obj in zip(matches, objects)
                    )
                    candidates.append(
                        dict(
                            method=method,
                            object_ids=objects,
                            metric_id=metric,
                            data_source_id=source,
                            source_fingerprint=self.fingerprint,
                            verification="offline_completed_window",
                            evidence={"samples": count},
                        )
                    )
                result[metric] = dict(
                    candidate_bindings=candidates,
                    source_key_scan_complete=True,
                    requested_window_coverage_verified=False,
                    source_lookup_state="offline_captured" if candidates else "offline_window_not_captured",
                )
        return result

    def prepare(
        self, method, object_ids, metric_id, data_source_id, start_time, end_time, sample_minutes=1, **kw
    ):
        with database() as db:
            for obj in object_ids:
                if data_source_id not in captured(
                    db, method, obj, metric_id, sample_minutes, millis(start_time), millis(end_time)
                ):
                    blocked()
        return super().prepare(
            method, object_ids, metric_id, data_source_id, start_time, end_time, sample_minutes, **kw
        )


def request_key(request):
    shape = {
        key: request.get(key) for key in ("table", "columns", "filters", "domain", "group_by", "aggregates")
    }
    for field in ("filters", "group_by", "aggregates"):
        shape[field] = shape[field] or []
    return json.dumps(shape, sort_keys=True, ensure_ascii=False)


def build_records():
    pack = ROOT / "records.jsonl.gz"
    with pack.open("rb") as stream:
        if (
            hashlib.file_digest(stream, "sha256").hexdigest()
            != (ROOT / "records.sha256").read_text().split()[0]
        ):
            raise ValueError("结构化数据校验失败")
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        path = Path(tmp) / "records.sqlite3"
        with closing(sqlite3.connect(path)) as db, gzip.open(pack, "rt") as stream:
            db.executescript(
                "CREATE TABLE requests(id INTEGER PRIMARY KEY, name, shape); CREATE TABLE facts(id, payload);"
            )
            index = 0
            done = False
            for line in stream:
                kind, *args = json.loads(line)
                if done:
                    raise ValueError("记录文件尾部异常")
                if kind == "request":
                    index += 1
                    db.execute(
                        "INSERT INTO requests VALUES(?,?,?)", (index, args[0]["table"], request_key(args[0]))
                    )
                elif kind == "row":
                    db.execute(
                        "INSERT INTO facts VALUES(?,?)",
                        (index, json.dumps(dict(row=args[0], codes=args[1]), ensure_ascii=False)),
                    )
                elif kind == "done":
                    done = True
                else:
                    raise ValueError("未知记录")
            if not done or not index:
                raise ValueError("记录文件不完整")
            db.execute("CREATE INDEX fact_lookup ON facts(id)")
            db.execute("CREATE INDEX shape_lookup ON requests(shape)")
            db.commit()
            print(
                "结构化任务、表、行",
                index,
                db.execute("SELECT count(distinct name) FROM requests").fetchone()[0],
                db.execute("SELECT count(*) FROM facts").fetchone()[0],
            )
        os.replace(path, ROOT / "records.sqlite3")


def records_db():
    return closing(sqlite3.connect((ROOT / "records.sqlite3").as_uri() + "?mode=ro&immutable=1", uri=True))


class ReplayBus(NationalBus):
    def prepare_records(self, **kwargs):
        import uuid

        shape = request_key(kwargs)
        with records_db() as archive, self.db() as db:
            match = archive.execute("SELECT max(id) FROM requests WHERE shape=?", (shape,)).fetchone()[0]
            if match is None:
                raise BridgeError("offline_query_not_captured")
            job = uuid.uuid4().hex
            plan = json.loads(shape)
            plan.update(
                source_fingerprint=self.fingerprint,
                aggregate=bool(plan["aggregates"]),
                request=kwargs,
                mode="offline_replay",
                page_size=kwargs.get("page_size", 200),
            )
            values = archive.execute("SELECT payload FROM facts WHERE id=? ORDER BY rowid", (match,))
            db.executemany(
                "INSERT INTO records(job,identity,payload) VALUES(?,?,?)",
                ((job, str(i), p) for i, (p,) in enumerate(values)),
            )
            count = db.execute("SELECT count(*) FROM records WHERE job=?", (job,)).fetchone()[0]
            db.execute(
                "INSERT INTO jobs(id,plan,state,page,attempts,expected) VALUES(?,?,'succeeded',2,0,?)",
                (job, json.dumps(plan), count),
            )
        return self.status(job)


def list_offline_windows(method: str = "", object_id: str = "", metric_id: str = "", offset: int = 0) -> dict:
    """列出现有历史量测窗口及样本数。按方法、对象编码或指标过滤。空窗与未收录窗口不同。"""
    if offset < 0:
        raise ValueError("offset 必须非负")
    with database() as db:
        rows = db.execute(
            """SELECT w.*, (SELECT count(*) FROM samples s WHERE s.id=w.id AND s.obj=w.obj) AS n
         FROM windows w WHERE id=(SELECT max(x.id) FROM windows x WHERE (x.method,x.metric,x.obj,x.step,x.source,x.lo,x.hi)=(w.method,w.metric,w.obj,w.step,w.source,w.lo,w.hi)) AND (?='' OR method=?) AND (?='' OR obj=?) AND (?='' OR metric=?)
         ORDER BY id DESC,obj LIMIT 21 OFFSET ?""",
            (method, method, object_id, object_id, metric_id, metric_id, offset),
        ).fetchall()
    from zoneinfo import ZoneInfo

    def iso(t):
        return datetime.fromtimestamp(t / 1000, ZoneInfo("Asia/Shanghai")).isoformat()

    return dict(
        windows=[
            dict(
                method=r["method"],
                object_ids=[r["obj"]],
                metric_id=r["metric"],
                data_source_id=r["source"],
                sample_minutes=r["step"],
                start_time=iso(r["lo"]),
                end_time=iso(r["hi"]),
                samples=r["n"],
            )
            for r in rows[:20]
        ],
        next_offset=offset + 20 if len(rows) > 20 else None,
    )


def list_offline_queries(table: str = "", offset: int = 0) -> dict:
    """列出已采集的结构化查询。按原条件调用 prepare_national_query，不扩大范围。"""
    if offset < 0:
        raise ValueError("offset 必须非负")
    with records_db() as db:
        rows = db.execute(
            """SELECT shape FROM requests WHERE (?='' OR name=?) GROUP BY shape
                        ORDER BY max(id) DESC LIMIT 11 OFFSET ?""",
            (table, table, offset),
        ).fetchall()
    return dict(
        requests=[json.loads(r[0]) for r in rows[:10]], next_offset=offset + 10 if len(rows) > 10 else None
    )


def create_bus(tmp):
    with database() as db:
        defaults, digest = db.execute("SELECT * FROM manifest").fetchone()
        anchor = db.execute("SELECT max(updated) FROM targets").fetchone()[0]
    bus = ReplayBus(dict(state_path=tmp, source_fingerprint=digest), call=transport)
    catalog = bus.directory_catalog()
    catalog.db = database
    catalog.clock = lambda: anchor
    # Immutable snapshot. Never expire into an attempted live lookup.
    catalog.interval = lambda key: 10**10
    bus._measurement_service = OfflineMeasurements(
        bus.call,
        bus.root / "measurements",
        digest,
        metric_defaults=json.loads(defaults),
        directory_catalog=bus.directory_catalog,
        call_history=lambda j, n: bus.bus_call_history("measurement", j, n),
    )
    return bus


def offline(fn):
    @wraps(fn)
    async def invoke(**kwargs):
        if kwargs.get("access_mode") == "source":
            raise ValueError("离线测试禁止访问实时来源")
        packet = await fn(**kwargs)
        provenance = packet["provenance"]
        provenance.update(
            data_environment="private_offline_replay",
            source_accessed=False,
            source_access_attempted=False,
            replay_requests=provenance.get("source_requests", 0),
            source_requests=0,
            source_request_scope="全部调用仅回放本地历史数据",
        )
        data = packet.get("data") or {}
        if "environment" in data:
            data["environment"] = "private_offline_replay"
        return packet

    return invoke


def server(tmp):
    bus = create_bus(tmp)
    names = [
        "discover_national_bus",
        "search_national_directory",
        "query_national_model_records",
        "prepare_national_query",
        "get_national_query",
        "read_national_result",
        *impl.GROUPS["national_measurement_data"][1],
        *impl.GROUPS["national_file_delivery"][1],
    ]
    settings = SimpleNamespace(
        tool_connections={impl.PROVIDER_ID: dict(state_path=tmp, url="offline", token_file="unused")}
    )
    gateway = SimpleNamespace(
        catalog=SimpleNamespace(settings=settings),
        _national_bus_provider=bus,
        _published_tool_names=lambda: set(names),
    )
    contract = dict(tools=[dict(name=n, execution=dict(target=n)) for n in names])
    app = FastMCP(
        "private-national-atlas",
        instructions="本地历史样本。先发现对象和指标，再用 lookup_source=true 核实本地窗口。空值不补零。",
    )
    for name, tool in impl.load(gateway, contract).items():
        app.add_tool(offline(tool.fn), name=name, description="仅离线回放。" + tool.description)
    app.add_tool(list_offline_queries)
    app.add_tool(list_offline_windows)
    return app


if __name__ == "__main__":

    def deny_network(event, args):
        if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.bind"):
            raise PermissionError("离线回放禁用网络")

    sys.addaudithook(deny_network)
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", action="store_true")
    if parser.parse_args().build:
        build()
        build_records()
    else:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            server(tmp).run(transport="stdio")
