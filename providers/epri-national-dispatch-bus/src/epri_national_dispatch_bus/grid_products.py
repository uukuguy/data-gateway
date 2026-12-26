"""Immutable, time-specific products bound to a national observation catalog."""

from collections import Counter
from datetime import datetime, timedelta
import hashlib
import json
import math
from pathlib import Path
import re
import tempfile

from .case_library import observation_catalog
from .grid_case import case_directory, digest, publish
from .source import BridgeError
from .grid_series import RELEASE, alias, label

SCHEMA = "national-grid-products/1"
KINDS = ("branch", "section")
LIMITATIONS = (
    "局部单线实验。电压由量测推算，参数单位与对称 π 型假设待核实，不代表省网运行方式。"
)


def minute(value):
    dt = datetime.fromisoformat(value)
    if dt.utcoffset() != timedelta(hours=8) or dt.second or dt.microsecond:
        raise ValueError("请使用带 +08:00 时区的完整历史分钟")
    return dt.isoformat()


def identity(record):
    return digest([SCHEMA, record])


def catalog(bus):
    if not getattr(bus, "observation_library_path", None):
        return []
    folder = Path(bus.observation_library_path)
    path = folder / "products.json"
    if not path.exists():
        return []
    base = observation_catalog(bus)
    index = json.loads(path.read_bytes())
    if index.get("schema") != SCHEMA or index.get("catalog_revision") != digest(base):
        raise BridgeError("national_case_source_changed")
    items = index["items"]
    if len({item["case_id"] for item in items}) != len(items):
        raise BridgeError("case_library_invalid")
    for item in items:
        if (
            item["kind"] not in KINDS
            or item["case_id"] != identity(item["record"])
            or item["kind"] != item["record"]["kind"]
            or item["grid"] != item["record"]["grid"]
            or item["observation_time"] != minute(item["record"]["observation_time"])
            or item["name"] != item["record"]["name"]
        ):
            raise BridgeError("case_library_invalid")
    return items


def summary(item):
    kind = item["kind"]
    engines = ["pandapower"] if kind == "branch" else []
    if kind == "branch" and item.get("pypsa_sha256"):
        engines.append("pypsa")
    return (
        {k: item[k] for k in ("case_id", "kind", "grid", "name", "observation_time")}
        | label(item["case_id"])
        | dict(
            preview=(
                {
                    key: item["record"][key]
                    for key in ("line_id", "ends", "node_ids", "vn_kv", "measured")
                }
                if kind == "branch"
                else dict(
                    member_count=len(item["record"]["members"]),
                    reported=item["record"]["reported"],
                )
            ),
            engines=engines,
            analysis="experimental_ac_power_flow"
            if kind == "branch"
            else "member_active_power_sum",
            power_flow_ready=kind == "branch",
            real_power_flow_ready=False,
            demo_only=False,
        )
    )


def available(items):
    counts = Counter(i["kind"] for i in items)
    return dict(
        schema=SCHEMA,
        counts=dict(counts),
        series=dict(
            name="SGAI",
            version=1,
            codes=sorted(
                {info["series_code"] for i in items if (info := label(i["case_id"]))}
            ),
            usage="用 grid 传系列编号，默认打开固定参考分钟。可指定 history_at。",
        ),
        real_power_flow_ready=False,
        usage="用 case_kind=branch 查询单线潮流实验，section 查询输电断面有功复算。打开时传 grid、case_kind 和 expected_case_id。",
    )


def listing(items, kind, grid, at, page, size):
    if kind not in KINDS:
        raise ValueError("Unknown case kind")
    stamp = minute(at) if at else None
    rows = [
        summary(i)
        for i in items
        if i["kind"] == kind
        and (
            grid is None
            or i["grid"] == grid
            or i["case_id"] in RELEASE.get(alias(grid), ())
        )
        and (stamp is None or i["observation_time"] == stamp)
    ]
    end = page * size
    return dict(
        schema=SCHEMA,
        cases=rows[end - size : end],
        total=len(rows),
        next_page=page + 1 if end < len(rows) else None,
        real_power_flow_ready=False,
        case_kind=kind,
    )


def build_branch(r, case_id):
    import pandapower as pp

    vn = r["vn_kv"]
    length = r["length_km"]
    resistance, x, b = (r["raw_parameters"][k] for k in ("R", "X", "B"))
    send, receive = r["measured"]
    if (
        not all(
            type(v) in (float, int) and math.isfinite(v) and v > 0
            for v in (vn, length, resistance, x, b)
        )
        or len(set(r["node_ids"])) != 2
        or len(set(r["ends"])) != 2
        or not send[0] > 0 > receive[0]
        or send[0] + receive[0] <= 0
    ):
        raise ValueError("Invalid measured branch")
    for p, q, i, u in (send, receive):
        if (
            i <= 0
            or not 0.9 <= u / vn <= 1.1
            or not math.isclose(
                math.hypot(p, q) * 1000 / (math.sqrt(3) * i), u, rel_tol=1e-9
            )
        ):
            raise ValueError("Inconsistent port measurement")
    net = pp.create_empty_network(name=r["name"], sn_mva=math.hypot(*send[:2]), f_hz=50)
    for node, end in zip(r["node_ids"], r["ends"], strict=True):
        pp.create_bus(net, vn_kv=vn, name=end, source_id=node)
    # Preserve total susceptance at the serialization frequency. No inferred thermal rating.
    pp.create_line_from_parameters(
        net,
        0,
        1,
        length_km=length,
        r_ohm_per_km=resistance / length,
        x_ohm_per_km=x / length,
        c_nf_per_km=b * 1e3 / (2 * math.pi * net.f_hz * length),
        max_i_ka=float("nan"),
        name=r["name"],
        source_id=r["line_id"],
        start_end_id=r["ends"][0],
        finish_end_id=r["ends"][1],
    )
    pp.create_ext_grid(net, 0, vm_pu=send[3] / vn, name="送端电压参考")
    pp.create_load(net, 1, p_mw=-receive[0], q_mvar=-receive[1], name="受端交换功率")
    net["gateway_quality"] = dict(
        case_id=case_id,
        grid_id=r["grid_id"],
        scope=LIMITATIONS,
        demo_only=False,
        power_flow_ready=True,
        real_power_flow_ready=False,
        injection_verified=False,
        observation_sha256=r["observation_sha256"],
        observation_time=r["observation_time"],
        analysis="experimental_ac_power_flow",
        source=r["source"],
        line_id=r["line_id"],
        units_hypothesis=r["units_hypothesis"],
        thermal_rating_verified=False,
    )
    return net


def open_product(bus, grid, kind, key, at, engine, with_bundle, inspect):
    hits = [
        i
        for i in catalog(bus)
        if i["grid"] == grid and i["kind"] == kind and i["case_id"] == key
    ]
    if len(hits) != 1 or (at is not None and minute(at) != hits[0]["observation_time"]):
        raise BridgeError("national_case_source_changed")
    item = hits[0]
    r = item["record"]
    result = summary(item) | dict(schema=SCHEMA, evidence=r)
    if kind == "section":
        if engine is not None:
            raise ValueError("输电断面仅支持有功复算")
        total = math.fsum(m["p"] for m in r["members"])
        result.update(
            member_sum=total,
            residual=total - r["reported"],
            model_scope="输电断面成员有功复算，非全网状态",
        )
        return result
    engine = engine or "pandapower"
    if engine not in result["engines"]:
        raise ValueError("未挂载所选引擎")
    result.update(
        engine=engine,
        model_scope=LIMITATIONS,
        buses=2,
        lines=1,
        observations=dict(sha256=r["observation_sha256"]),
        topology_link=dict(
            line_id=r["line_id"],
            node_ids=r["node_ids"],
            terminal_ids=r["ends"],
            case_id=key,
        ),
    )
    if inspect:
        return result
    directory = case_directory(bus)
    directory.mkdir(exist_ok=True, parents=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        if engine == "pypsa":
            sha = item["pypsa_sha256"]
            if not re.fullmatch("[a-f0-9]{64}", sha):
                raise BridgeError("case_library_invalid")
            raw = (Path(bus.observation_library_path) / (sha + ".nc")).read_bytes()
            if hashlib.sha256(raw).hexdigest() != sha:
                raise BridgeError("case_library_invalid")
            path = Path(temp) / "branch.nc"
            path.write_bytes(raw)
            result.update(native=publish(directory, path), model_revision=sha)
        else:
            import pandapower as pp

            net = build_branch(r, key)
            path = Path(temp) / "branch.pandapower.json"
            pp.to_json(net, path)
            topology = publish(directory, path)
            result.update(
                native=topology, topology=topology, model_revision=topology["sha256"]
            )
            if with_bundle:
                from .grid_artifact import package

                result.update(package(bus, net, topology, branch=True))
    return result
