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
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from epri_national_dispatch_bus import implementation as impl
from epri_national_dispatch_bus import private_replay as replay
from epri_national_dispatch_bus.operations import NationalBus
from epri_national_dispatch_bus.private_replay import millis, offline, request_key
from epri_national_dispatch_bus.private_replay import original_window as original_window
from epri_national_dispatch_bus.source import BridgeError as BridgeError
from mcp.server.fastmcp import FastMCP

ROOT = Path(__file__).resolve().parents[1] / "runtime/atlas-replay"
PACK = ROOT / "atlas.jsonl.gz"
TABLES = {"targets", "records", "atlas_metrics", "atlas_table_families", "atlas_generations"}


def database():
    return replay.database(ROOT)


def transport(request, timeout):
    return replay.transport(request, timeout, root=ROOT)


def records_db():
    return replay.records_db(ROOT)


def create_bus(tmp):
    return replay.create_bus(tmp, ROOT)


def build():
    with PACK.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    if digest != (ROOT / "atlas.sha256").read_text().split()[0]:
        raise ValueError("离线文件摘要不符")
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        bus = NationalBus(dict(state_path=tmp), call=replay.blocked)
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
