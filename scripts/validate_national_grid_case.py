"""Opt-in private Atlas acceptance. Only counts and pass flags go to stdout."""

import argparse
import asyncio
import base64
import hashlib
import json
import math
import zipfile
from pathlib import Path
import tempfile

from data_gateway.instance_context import InstanceContext
from data_gateway.toolset_runtime import ToolsetRuntime
from scripts.national_snapshot_contracts import replay_registrations


async def validate(root, args):
    contracts = []
    for doc in replay_registrations(model_transport=True):
        path = root / (doc["id"] + ".json")
        path.write_text(json.dumps(doc))
        contracts.append(str(path))
    config = root / "gateway.json"
    config.write_text(
        json.dumps(
            {
                "toolset_sources": contracts,
                "tool_connections": {
                    "epri-national-dispatch-bus": dict(
                        private_replay_path=str(args.atlas.resolve()),
                        observation_library_path=str(args.observations.resolve())
                        if args.observations
                        else None,
                        state_path=str(root / "state"),
                    )
                },
            }
        )
    )
    runtime = ToolsetRuntime(InstanceContext.from_file(config))

    async def invoke(tool, params):
        packet = (await runtime.call(tool, params)).structuredContent
        if packet["status"] not in ("ok", "partial"):
            raise RuntimeError(tool, packet.get("gaps"))
        assert packet["provenance"]["source_requests"] == 0
        return packet

    manifest = (await invoke("get_national_grid_model", {}))["data"]
    assert manifest["missing_declarations"] == {}
    candidates = (await invoke("list_national_grid_cases", {}))["data"]
    assert candidates["total"] > 0
    if args.observations:
        catalog = json.loads((args.observations / "catalog.json").read_text())["cases"]
        assert {r["case_id"] for r in candidates["mounted_provinces"]} == {
            r["case_id"] for r in catalog if r.get("level") == "省级"
        }
    listing = (await invoke("list_national_grid_cases", dict(verified_only=True)))[
        "data"
    ]
    assert not listing["demo_only"] and not listing["grids"]
    params = dict(grid=args.grid, minimum_kv=args.minimum_kv or 220)
    inspected = (
        await invoke("get_national_grid_case", dict(params, purpose="inspect"))
    )["data"]
    assert inspected["lines"] and not inspected["real_power_flow_ready"]
    opened = (await invoke("get_national_grid_case", params))["data"]
    assert (
        not opened["demo_only"]
        and not opened["real_power_flow_ready"]
        and "native" not in opened
    )
    if getattr(args, "capstone", False):
        from scripts.check_national_capstone import check

        await check(invoke, opened)
    topology = opened["topology"]
    path = root / "topology.json"
    offset = 0
    with path.open("wb") as out:
        while offset is not None:
            part = (
                await invoke(
                    "read_national_grid_case",
                    dict(artifact=topology["artifact"], offset=offset),
                )
            )["data"]
            out.write(base64.b64decode(part["content_base64"], validate=True))
            offset = part["next_offset"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == topology["sha256"]
    import pandapower as pp
    from pandapower.topology import create_nxgraph

    net = pp.from_json(path)
    assert len(net.bus) == opened["buses"] and len(net.line) == opened["lines"]
    assert not len(net.ext_grid) and not len(net.load) and not len(net.gen)
    assert (
        not len(net.trafo)
        and not len(net.trafo3w)
        and not net.gateway_quality["injection_verified"]
    )
    for key in ("source_transformers", "source_windings", "equivalent_pq_candidates"):
        assert len(net[key]) == opened[key]
    assert (
        len(net.source_transformers) == opened["observations"]["counts"]["transformers"]
    )
    assert len(net.source_windings) == opened["observations"]["counts"]["windings"]
    assert set(net.equivalent_pq_candidates.time) <= {
        net.gateway_quality["observation_time"]
    }
    assert len(net.line) == create_nxgraph(net).number_of_edges()
    print("National topology download verified", len(net.bus), len(net.line))
    if args.observations:
        data = (
            await invoke(
                "get_national_grid_case",
                dict(
                    params, purpose="operating", expected_case_id=inspected["case_id"]
                ),
            )
        )["data"]
        assert (
            not data["real_power_flow_ready"] and "native" not in data and data["gaps"]
        )
        proof = data["observations"]
        offset, sha = 0, hashlib.sha256()
        while offset is not None:
            part = (
                await invoke(
                    "read_national_grid_case",
                    dict(artifact=proof["artifact"], offset=offset),
                )
            )["data"]
            sha.update(base64.b64decode(part["content_base64"], validate=True))
            offset = part["next_offset"]
        assert sha.hexdigest() == proof["sha256"]
        date = proof["grid_observation"]["time"][:10]
        for when in (date, date + "T12:00:00+08:00"):
            hist = (
                await invoke(
                    "get_national_grid_case",
                    dict(params, purpose="operating", history_at=when),
                )
            )["data"]
            assert "native" not in hist and not hist["real_power_flow_ready"]
            assert (
                len(hist["history"]["metrics"]) == 3
                and not hist["history"]["uncaptured_days"]
            )
        print("Historical day, time and operating evidence passed", proof["counts"])


def verify_line_points(net, archive):
    """Verify reloaded P/Q against the original point for each imported line and source."""
    with zipfile.ZipFile(archive) as z:
        pairs = json.loads(z.read("paired_lines.json"))
    terminals = {
        line.source_id: (line.start_end_id, line.finish_end_id)
        for line in net.line.itertuples()
    }
    expected = {}
    for pair in pairs:
        line = pair["line_id"]
        if line not in terminals:
            continue
        if (
            tuple(e["id"] for e in pair["ends"]) != terminals[line]
            or pair["time"] != net.gateway_quality["observation_time"]
        ):
            raise ValueError("Line terminal or time mismatch")
        for end in pair["ends"]:
            key = (line, end["id"], pair["source"], pair["time"])
            if key in expected:
                raise ValueError("Duplicate line observation")
            p, q = (float(end["values"][m]) for m in ("00002001", "00002002"))
            expected[key] = (p, q, math.hypot(p, q))
    for point in net.observed_pq.itertuples():
        key = (point.line_id, point.terminal_id, point.source, point.time)
        values = expected.pop(key, None)
        if values is None or not all(
            math.isfinite(actual)
            and math.isclose(actual, raw, rel_tol=1e-12, abs_tol=1e-10)
            for actual, raw in zip(
                (point.p_raw, point.q_raw, point.pq_magnitude), values
            )
        ):
            raise ValueError("Line observation value mismatch")
    if expected:
        raise ValueError("Missing line observations after import")


def export_topologies(library, destination):
    """Stage the whole catalog and check each serialized network before replacing files."""
    import pandapower as pp
    from pandapower.topology import create_nxgraph
    from data_gateway.national_grid import open_grid

    rows = json.loads((library / "catalog.json").read_text())["cases"]
    if not rows or len({r["name"] for r in rows}) != len(rows):
        raise ValueError("Empty or ambiguous grid catalog")
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=destination) as tmp:
        for index, row in enumerate(rows, 1):
            name = row["name"] + ".json"
            if Path(name).name != name:
                raise ValueError("Invalid grid filename")
            path = Path(tmp) / name
            net = open_grid(row["grid_id"], library)
            pp.to_json(net, path)
            path.chmod(0o600)
            loaded = pp.from_json(path)
            if (
                loaded.gateway_quality["observation_sha256"] != row["sha256"]
                or loaded.gateway_quality["real_power_flow_ready"]
                or loaded.gateway_quality["injection_verified"]
                or any(
                    len(loaded[t])
                    for t in ("trafo", "trafo3w", "load", "gen", "ext_grid", "sgen")
                )
                or len(loaded.line)
                != create_nxgraph(
                    loaded, calc_branch_impedances=False
                ).number_of_edges()
                or len(loaded.source_transformers) != row["counts"]["transformers"]
                or len(loaded.source_windings) != row["counts"]["windings"]
            ):
                raise ValueError("National topology scope mismatch")
            for table, columns in {
                "line": ["source_id", "start_end_id", "finish_end_id"],
                "source_transformers": ["ID", "ST_ID"],
                "source_windings": ["ID", "TRANSFM_ID", "node_id"],
                "source_transformer_tests": ["ID"],
                "equivalent_pq_candidates": [
                    "equivalent_id",
                    "station_id",
                    "source",
                    "time",
                ],
                "observed_generator_pq": ["device", "station", "source", "time", "job"],
                "observed_winding_taps": ["device", "source", "time", "job"],
                "observed_pq": ["line_id", "terminal_id", "source", "time"],
            }.items():
                if len(net[table]) != len(loaded[table]) or (
                    len(net[table])
                    and not net[table][columns].equals(loaded[table][columns])
                ):
                    raise ValueError("National source identity mismatch in " + table)
            verify_line_points(loaded, library / (row["sha256"] + ".zip"))
            print(
                "Verified topology",
                index,
                "/",
                len(rows),
                "lines",
                len(loaded.line),
                "paired",
                loaded.observed_pq.line_id.nunique(),
                "points",
                len(loaded.observed_pq),
                flush=True,
            )
            del net, loaded
        for path in Path(tmp).glob("*.json"):
            path.replace(destination / path.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--atlas", type=Path, default=Path("runtime/atlas-replay"))
    parser.add_argument("--grid", default="安徽电网")
    parser.add_argument("--capstone", action="store_true")
    parser.add_argument("--minimum-kv", type=float)
    parser.add_argument(
        "--export-all",
        type=Path,
        help="Export and reload all private pandapower topologies",
    )
    parser.add_argument(
        "--observations",
        type=Path,
        default=Path("runtime/national-grid-cases/observations"),
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        asyncio.run(validate(Path(temp), args))
    if args.export_all:
        export_topologies(args.observations, args.export_all)
