"""SGAI station-level replay. All electrical inputs are archival observations."""

import math
from .grid_case import digest

CODE = "SGAI-AH4"
AH5 = "SGAI-AH5"
AH13 = "SGAI-AH13"
AH13_LIMIT = "C级十三站500 kV等值。平圩外置，古泉注入为求解值。未核实开关、补偿、热限和换流响应，仅供潮流与灵敏度实验。"
C_LIMIT = "C级五站500 kV等值。实测定PQ边界，敬亭数值平衡。未核实开关、补偿、热限和外网响应，仅供潮流与灵敏度实验。"
REF = "2026-12-18T12:38:00+08:00"
LIMIT = (
    "四站500 kV单母线等值实验。未核实开关初态、高抗口径和外网响应，仅供交流潮流复核。"
)


def analysis_permissions(quality):
    """Station-equivalent replay and operational claims have distinct prerequisites."""
    replay = (
        quality.get("demo_only") is False and quality.get("power_flow_ready") is True
    )
    operating = (
        replay
        and quality.get("real_power_flow_ready") is True
        and quality.get("injection_verified") is True
    )
    return dict(
        station_equivalent_replay=replay,
        operating_power_flow=operating,
        operational_overload_claim=operating
        and quality.get("thermal_rating_verified") is True,
    )


def station_quality():
    quality = dict(
        demo_only=False,
        power_flow_ready=True,
        real_power_flow_ready=False,
        injection_verified=False,
        thermal_rating_verified=False,
    )
    return dict(**quality, analysis_permissions=analysis_permissions(quality))


def build(r):
    import pandapower as pp

    net = pp.create_empty_network(name=CODE, sn_mva=100, f_hz=50)
    buses = {}
    for st, x in r["stations"].items():
        buses[st] = pp.create_bus(net, 500, name=x["name"], source_id=st)
    slack = r["slack"]
    pp.create_ext_grid(
        net,
        buses[slack],
        vm_pu=r["stations"][slack]["kv"] / 500,
        name="敬亭平衡偏差",
        source_id=slack,
        source_table="SG_CON_SUBSTATION_B",
    )
    for x in r["lines"]:
        length = x["km"]
        pp.create_line_from_parameters(
            net,
            buses[x["a"]],
            buses[x["b"]],
            length,
            x["R"] / length,
            x["X"] / length,
            x["B"] * 1000 / (2 * math.pi * 50 * length),
            max_i_ka=float("nan"),
            name=x["name"],
            source_id=x["id"],
            start_end_id=x["ends"][0],
            finish_end_id=x["ends"][1],
        )
    for x in r["boundary"]:
        pp.create_load(
            net,
            buses[x["station"]],
            p_mw=x["p"],
            q_mvar=x["q"],
            name=x["name"],
            source_id=x["id"],
            source_table=x["table"],
        )
    net["gateway_quality"] = dict(
        case_id=digest(r),
        grid_id=CODE,
        scope=LIMIT,
        **station_quality(),
        observation_sha256=digest(r["evidence"]),
        observation_time=r["time"],
        analysis="station_equivalent_ac_replay",
        source=r["source"],
    )
    if r.get("series_code") == AH5:
        net.name = AH5
        net.gateway_quality.update(
            grid_id=AH5,
            scope=C_LIMIT,
            quality_grade="C",
            boundary_method="measured_fixed_pq",
        )
    if r.get("series_code") == AH13:
        net.name = AH13
        net.ext_grid.at[0, "name"] = "古泉换流站外部等值（求解值）"
        net.ext_grid.at[0, "source_table"] = "SG_CON_CONVERSUBSTATION_B"
        net.bus["source_table"] = "SG_CON_SUBSTATION_B"
        net.bus.at[buses[slack], "source_table"] = "SG_CON_CONVERSUBSTATION_B"
        net.gateway_quality.update(
            grid_id=AH13,
            scope=AH13_LIMIT,
            quality_grade="C",
            boundary_method="measured_fixed_pq_and_guquan_slack",
        )
    return net


def solve(r):
    import pandapower as pp

    net = build(r)
    pp.runpp(net, numba=False, init="flat", calculate_voltage_angles=True)
    if not net.converged:
        raise ValueError("AH4 failed")
    errors = []
    for line, row in zip(r["lines"], net.res_line.itertuples(), strict=True):
        for end, meas, p, q in zip(
            line["ends"],
            line["observed"],
            [row.p_from_mw, row.p_to_mw],
            [row.q_from_mvar, row.q_to_mvar],
            strict=True,
        ):
            errors.append(
                dict(
                    id=end,
                    line=line["name"],
                    p=p,
                    q=q,
                    delta_p=p - meas[0],
                    delta_q=q - meas[1],
                )
            )
    volts = {
        row.source_id: float(
            net.res_bus.at[row.Index, "vm_pu"] * 500
            - r["stations"][row.source_id]["kv"]
        )
        for row in net.bus.itertuples()
    }
    return net, dict(
        ends=errors,
        delta_kv=volts,
        slack_mw=float(net.res_ext_grid.at[0, "p_mw"]),
        slack_mvar=float(net.res_ext_grid.at[0, "q_mvar"]),
        max_p_mw=max(abs(x["delta_p"]) for x in errors),
        max_q_mvar=max(abs(x["delta_q"]) for x in errors),
    )


PIN = "c42fb5c876d0c57c66c409cf1205cdf581bf4e7edadeb7066e5f88708f679764"


PINS = {
    AH13: "fee0f0b749dcfd7bb4222eaa04db8da05866a5ba2a90c6a93113b24bda024fab",
    CODE: PIN,
    AH5: "d78c3b7a04a3a0b9b7c7afad250e2e8fd07cfcdcf0bbbcd500fa32fd142588e8",
}


def archive(bus, code=CODE):
    import json
    from pathlib import Path
    from .case_library import observation_catalog
    from .source import BridgeError

    folder = getattr(bus, "observation_library_path", None)
    filename = {CODE: "ah4.json", AH5: "ah5.json", AH13: "ah13-day.json"}[code]
    pin = PINS[code]
    if code == AH5 and folder and (Path(folder) / "ah5-day.json").is_file():
        filename = "ah5-day.json"
        pin = "999c4f461f710c0526422fe6d3bb5090d1e272b4da22a9e52d955c458d0239e7"
    if not folder or not (Path(folder) / filename).is_file():
        return []
    base = observation_catalog(bus)
    try:
        doc = json.loads((Path(folder) / filename).read_bytes())
        if (
            digest(doc) != pin
            or doc["atlas"] != base["atlas_fingerprint"]
            or doc["source"] != base["source_fingerprint"]
        ):
            raise BridgeError("national_case_source_changed")
    except (KeyError, ValueError) as exc:
        raise BridgeError("case_library_invalid") from exc
    check_archive_items(doc["items"], code)
    return doc["items"]


def check_archive_items(items, code):
    from .grid_products import minute
    from .source import BridgeError

    seen = set()
    for item in items:
        record = item["record"]
        when = record["time"]
        if (
            record.get("series_code", CODE) != code
            or minute(when) != when
            or when in seen
            or not record["evidence"]
            or item["case_id"] != digest(record)
        ):
            raise BridgeError("national_case_source_changed")
        seen.add(when)


def summary(item):
    r = item["record"]
    code = r.get("series_code", CODE)
    result = dict(
        series_code=code,
        series_version=1,
        case_id=item["case_id"],
        kind="station_equivalent",
        grid=code,
        name="安徽四站 500 kV",
        observation_time=r["time"],
        reference_case=r["time"] == REF,
        engines=["pandapower"],
        preview=dict(
            stations=[s["name"] for s in r["stations"].values()],
            buses=4,
            lines=6,
            voltage_kv=500,
            boundaries=27,
        ),
        buses=4,
        lines=6,
        analysis="station_equivalent_ac_replay",
        model_scope=LIMIT,
        **station_quality(),
    )

    if code in (AH5, AH13):
        large = code == AH13
        result.update(
            name="安徽十三站 500 kV" if large else "安徽五站 500 kV",
            buses=len(r["stations"]),
            lines=len(r["lines"]),
            quality_grade="C",
            boundary_method="measured_fixed_pq",
            model_scope=AH13_LIMIT if large else C_LIMIT,
        )
        if "target" in item:
            result.update(
                series_version=2,
                scenario_label=item["target"]["label"],
                grid_load_mw=item["target"]["grid_load"],
            )
        if large:
            result["boundary_method"] = "measured_fixed_pq_and_guquan_slack"
        result["preview"].update(
            buses=result["buses"], lines=result["lines"], boundaries=len(r["boundary"])
        )
    return result


def listing(bus, at, page, size, matched=True, code=None):
    from .grid_products import minute

    stamp = minute(at) if at is not None else None
    rows = [
        summary(i)
        for series in ([code] if code else PINS)
        for i in archive(bus, series)
        if matched and (stamp is None or i["record"]["time"] == stamp)
    ]
    end = page * size
    return dict(
        schema="national-grid-products/1",
        case_kind="station_equivalent",
        cases=rows[end - size : end],
        total=len(rows),
        next_page=page + 1 if end < len(rows) else None,
        real_power_flow_ready=False,
    )


def open_case(bus, key, at, inspect, with_bundle, code=CODE):
    from .grid_products import minute
    from .source import BridgeError
    from .grid_case import case_directory, publish
    import tempfile
    from pathlib import Path

    stamp = minute(at) if at is not None else (REF if key is None else None)
    hits = [
        i
        for i in archive(bus, code)
        if (key is None or key == i["case_id"])
        and (stamp is None or stamp == i["record"]["time"])
    ]
    if len(hits) != 1:
        raise BridgeError("national_case_source_changed")
    item = hits[0]
    result = summary(item) | dict(
        schema="national-grid-products/1",
        observations=dict(sha256=digest(item["record"]["evidence"])),
        review=item["review"],
        evidence=item["record"],
        engine="pandapower",
    )
    if code in (AH5, AH13):
        result["reference_flow"] = item["review"]["reference_flow"]
    if inspect:
        return result
    import pandapower as pp

    net = build(item["record"])
    quality = net.gateway_quality
    if (
        quality["case_id"] != result["case_id"]
        or quality["grid_id"] != result["grid"]
        or quality["observation_time"] != result["observation_time"]
        or quality["observation_sha256"] != result["observations"]["sha256"]
        or any(quality.get(k) != result[k] for k in station_quality())
    ):
        raise BridgeError("national_case_source_changed")
    directory = case_directory(bus)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        path = Path(tmp) / "model.json"
        pp.to_json(net, str(path))
        native = publish(directory, path)
    result.update(native=native, topology=native, model_revision=native["sha256"])
    if with_bundle:
        from .grid_artifact import package

        result.update(package(bus, net, native, branch=True))
    return result
