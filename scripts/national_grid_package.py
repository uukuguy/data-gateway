"""Build a resumable national-only node-breaker package through published MCP tools."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sqlite3
from contextlib import closing

from data_gateway.client import connect


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS manifest(identity TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS progress(family TEXT PRIMARY KEY, expected INTEGER, next_page INTEGER);
        CREATE TABLE IF NOT EXISTS pages(family TEXT, page INTEGER, digest TEXT, evidence TEXT,
                                         PRIMARY KEY(family,page));
        CREATE TABLE IF NOT EXISTS nodes(id TEXT PRIMARY KEY, payload TEXT);
        CREATE TABLE IF NOT EXISTS elements(family TEXT,id TEXT,payload TEXT,PRIMARY KEY(family,id));
        CREATE TABLE IF NOT EXISTS terminals(family TEXT,id TEXT,port INTEGER,node TEXT,
                                              PRIMARY KEY(family,id,port));
        CREATE INDEX IF NOT EXISTS by_node ON terminals(node);
    """)


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def save_page(db, packet, scope):
    """One atomic commit per page. A changed source, count or duplicate aborts the page."""
    data, prov = packet["data"], packet["provenance"]
    family, number = data["family"], data["page_index"]
    if (prov["provider_id"] != "epri-national-dispatch-bus" or not prov.get("source_instance")
            or data["schema"] != "national-grid-model/1" or data["station_id"] != scope["station_id"]
            or data["topology_table"] != scope["topology_table"] or family not in scope["families"]):
        raise ValueError("Unexpected national model scope")
    identity = encode(dict(scope=scope, source=prov["source_instance"], environment=prov["data_environment"],
                           schema=data["schema"], generation=data["atlas_fields_generation"]))
    total = data["reported_count"]
    size = scope["page_size"]
    if (len(data["elements"]) != min(size, max(0, total - (number - 1) * size))
            or data["next_page"] != (number + 1 if number * size < total else None)):
        raise ValueError("Incomplete model page")
    with db:
        current = db.execute("SELECT identity FROM manifest").fetchone()
        if current is None:
            db.execute("INSERT INTO manifest VALUES (?)", (identity,))
        elif current[0] != identity:
            raise ValueError("Model scope or source changed")
        prev = db.execute("SELECT expected,next_page FROM progress WHERE family=?", (family,)).fetchone()
        if (prev or (total, 1)) != (total, number):
            raise ValueError("Count changed or page out of sequence")
        for node, records in data["nodes"].items():
            payload = encode(records)
            db.execute("INSERT OR IGNORE INTO nodes VALUES (?,?)", (node, payload))
            if db.execute("SELECT payload FROM nodes WHERE id=?", (node,)).fetchone()[0] != payload:
                raise ValueError("Conflicting node evidence")
        for item in data["elements"]:
            db.execute("INSERT INTO elements VALUES (?,?,?)", (family, item["id"], encode(item)))
            for port, node in enumerate(item["node_ids"]):
                if len(data["nodes"].get(node, [])) != 1:
                    raise ValueError("Unverified node reference")
                db.execute("INSERT INTO terminals VALUES (?,?,?,?)", (family, item["id"], port, node))
        evidence = {k: data[k] for k in ("table", "terminal_table", "node_table", "reads", "field_evidence")}
        db.execute("INSERT INTO pages VALUES (?,?,?,?)", (family, number, data["page_digest"], encode(evidence)))
        db.execute("INSERT OR REPLACE INTO progress VALUES (?,?,?)", (family, total, data["next_page"]))


async def collect(session, db, args):
    async def call(**params):
        reply = await session.call_tool("get_national_grid_model", params)
        packet = reply.structuredContent
        if not packet or packet["status"] not in ("ok", "partial") or not packet.get("data"):
            raise RuntimeError("National model request failed. Resume explicitly after checking the gateway.")
        return packet

    manifest = (await call())["data"]
    families = [k for k, v in manifest["families"].items() if not args.station_id or v["terminal_table"]]
    if args.family:
        if not set(args.family) <= set(families):
            raise ValueError("Unknown family or unsupported station selection")
        families = list(dict.fromkeys(args.family))
    scope = dict(families=families, station_id=args.station_id, page_size=20,
                 topology_table=manifest["topology_tables"][args.topology])
    current = db.execute("SELECT identity FROM manifest").fetchone()
    if current and json.loads(current[0])["scope"] != scope:
        raise ValueError("Use a separate package for another scope")
    remaining = args.max_pages
    for family in families:
        prior = db.execute("SELECT next_page FROM progress WHERE family=?", (family,)).fetchone()
        page = prior[0] if prior else 1
        while page and remaining > 0:
            packet = await call(family=family, topology=args.topology, station_id=args.station_id,
                                page_index=page, page_size=scope["page_size"])
            if packet["data"]["family"] != family or packet["data"]["page_index"] != page:
                raise ValueError("Unexpected page identity")
            save_page(db, packet, scope)
            page = packet["data"]["next_page"]
            remaining -= 1
    done = [r[0] for r in db.execute("SELECT family FROM progress WHERE next_page IS NULL")]
    return dict(pending=[k for k in families if k not in done], scanned=done, power_flow_ready=False,
                transaction_snapshot_verified=False, pages_added=args.max_pages - remaining)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connection", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--station-id")
    parser.add_argument("--family", action="append")
    parser.add_argument("--topology", choices=["general", "sg", "multiport"], default="general")
    parser.add_argument("--max-pages", type=int, default=10)
    args = parser.parse_args()
    if args.max_pages < 1:
        parser.error("Specify a positive page budget")
    cfg = json.loads(args.connection.read_text())
    scheme, token = cfg["headers"]["Authorization"].split(" ", 1)
    if scheme != "Bearer" or not token:
        raise ValueError("Bearer connection required")
    os.environ["DATA_GATEWAY_TOKEN"] = token
    os.umask(0o077)
    with closing(sqlite3.connect(args.output)) as db:
        initialize(db)
        async with connect(None, cfg["url"]) as session:
            print(encode(await collect(session, db, args)))


if __name__ == "__main__":
    asyncio.run(main())
