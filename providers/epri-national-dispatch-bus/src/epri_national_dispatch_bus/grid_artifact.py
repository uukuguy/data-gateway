"""Private real-data topology bundles for the standard network artifact transport."""

import hashlib
import json
import os
import re
import tempfile
import time
import zipfile

from pathlib import Path
from .grid_case import case_directory, digest, publish, read_case
from .source import BridgeError


def encode(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()


def element_map(net, baseline, ref, version):
    from data_gateway.electrical_structure import object_ref

    source = baseline["source_snapshot_ref"]
    station = net.gateway_quality.get("analysis") == "station_equivalent_ac_replay"
    elements = []
    buses = {}
    for row in net.bus.itertuples():
        key = int(row.Index)
        buses[key] = "element:" + digest([ref, "bus", key])
        elements.append(
            dict(
                element_table="bus",
                element_key=key,
                element_ref=buses[key],
                kind="bus",
                origin="source_equivalence" if station else "source",
                label=str(row.name),
                source_refs=[
                    object_ref(
                        source,
                        getattr(row, "source_table", "SG_CON_SUBSTATION_B")
                        if station
                        else "SG_CON_PWRGRID_P_NODE",
                        row.source_id,
                    )
                ],
                endpoints=[],
            )
        )
    for row in net.line.itertuples():
        key = int(row.Index)
        ends = []
        for role, index, terminal in (
            ("from", row.from_bus, row.start_end_id),
            ("to", row.to_bus, row.finish_end_id),
        ):
            ends.append(
                dict(
                    role=role,
                    element_table="bus",
                    element_key=int(index),
                    element_ref=buses[index],
                    source_port_refs=[
                        object_ref(source, "SG_DEV_ACLINEEND_B", terminal)
                    ],
                )
            )
        elements.append(
            dict(
                element_table="line",
                element_key=key,
                element_ref="element:" + digest([ref, "line", key]),
                kind="line",
                origin="source",
                label=str(row.name),
                source_refs=[object_ref(source, "SG_DEV_ACLINE_B", row.source_id)],
                endpoints=ends,
            )
        )
    for table in ("load", "ext_grid"):
        for row in net[table].itertuples():
            index = int(row.bus)
            endpoint = row.source_id if station else net.bus.at[index, "name"]
            source_table = row.source_table if station else "SG_DEV_ACLINEEND_B"
            elements.append(
                dict(
                    element_table=table,
                    element_key=int(row.Index),
                    element_ref="element:" + digest([ref, table, int(row.Index)]),
                    kind=table,
                    origin="source_equivalence",
                    label=str(row.name),
                    source_refs=[object_ref(source, source_table, endpoint)],
                    endpoints=[
                        dict(
                            role="bus",
                            element_table="bus",
                            element_key=index,
                            element_ref=buses[index],
                            source_port_refs=[
                                object_ref(source, source_table, endpoint)
                            ],
                        )
                    ],
                )
            )
    for element in elements if len(net.ext_grid) else ():
        element.update(
            mapping_status="mapped",
            scenario_object_id=None,
            endpoint_role_basis="native_model",
        )
        for port in element["endpoints"]:
            port["source_port_mapping_status"] = "mapped"
    return dict(
        **baseline,
        **(
            dict(mapping_rule_version="gateway-element-map/1", source_mapping_missing=0)
            if len(net.ext_grid)
            else {}
        ),
        schema="gateway-element-map/1",
        artifact_ref=ref,
        engine="pandapower",
        engine_version=version,
        scenario_revision=digest(None),
        covered_element_tables=["bus", "line"]
        + [t for t in ("load", "ext_grid") if len(net[t])],
        mapped_elements=len(elements),
        native_key_coverage_complete=True,
        elements=elements,
    )


def package(bus, net, topology, *, branch=False):
    import pandapower as pp

    quality = dict(net.gateway_quality, power_flow_ready=branch)
    shapes = {
        "experimental_ac_power_flow": [2, 1, 1, 1],
        "station_equivalent_ac_replay": {
            "SGAI-AH13": [13, 26, 1, 67],
            "SGAI-AH5": [5, 8, 1, 28],
            "SGAI-AH4": [4, 6, 1, 27],
        }.get(quality.get("grid_id")),
    }
    if branch and [
        len(net[k]) for k in ("bus", "line", "ext_grid", "load")
    ] != shapes.get(quality.get("analysis")):
        raise ValueError("Invalid experiment scope")
    if (
        pp.__version__ != "3.4.0"
        or quality["demo_only"] is not False
        or quality["real_power_flow_ready"] is not False
        or quality["injection_verified"] is not False
        or any(
            len(net[t])
            for t in (
                "ext_grid",
                "trafo",
                "trafo3w",
                "load",
                "gen",
                "sgen",
                "switch",
                "impedance",
            )
            if not branch or t not in ("ext_grid", "load")
        )
    ):
        raise ValueError("Expected a verified line-only topology")
    directory = case_directory(bus)
    version = pp.__version__
    baseline = dict(
        model_ref="national-grid:" + quality["grid_id"],
        model_revision=topology["sha256"],
        selection_ref=quality["case_id"],
        source_snapshot_ref=quality["observation_sha256"],
    )
    ref = digest(["national-topology-bundle/2", bus.fingerprint, baseline, version])
    mapping = element_map(net, baseline, ref, version)
    map_bytes = encode(mapping)
    # The client accepts native columns only. Keep all additional tables in source-model.json.
    native = pp.create_empty_network(name=net.name)
    for table in mapping["covered_element_tables"]:
        native[table] = net[table].loc[:, native[table].columns].copy()
    native["gateway_quality"] = quality
    native["sn_mva"] = net.sn_mva if branch else None
    native["f_hz"] = net.f_hz if branch else None
    doc = dict(
        artifact_ref=ref,
        baseline=baseline,
        target_format="pandapower",
        engine_version=version,
        quality=quality,
        model_file="model.pandapower.json",
        package_format="zip",
        element_map=dict(
            schema=mapping["schema"],
            file="element-map.json",
            sha256=hashlib.sha256(map_bytes).hexdigest(),
            native_key_coverage_complete=True,
            mapped_elements=len(mapping["elements"]),
        ),
        loaded_counts=dict(
            buses=len(net.bus),
            lines=len(net.line),
            transformers=0,
            loads=len(net.load),
            balance_sources=len(net.ext_grid),
        ),
        source_gaps=[
            dict(reason="operating_case_unverified", message=quality["scope"])
        ],
        transport=dict(
            tool="read_network_model_artifact",
            encoding="base64",
            max_chunk_bytes=196608,
        ),
    )
    from data_gateway.model_element_map import calculation_structure

    files = {
        doc["model_file"]: pp.to_json(native).encode(),
        "element-map.json": map_bytes,
        "quality.json": encode(doc),
        "demo-assumptions.json": b"{}",
        "calculation-structure.json": encode(calculation_structure(mapping))
        if branch
        else encode(dict(scope="line_topology", baseline=baseline)),
        "source-model.json": (directory / topology["sha256"]).read_bytes(),
    }
    if (
        hashlib.sha256(files["source-model.json"]).hexdigest()
        != baseline["model_revision"]
    ):
        raise ValueError("Topology changed while packaging")
    if sum(map(len, files.values())) > 256 * 1024**2 or any(
        len(data) > (160 if name == "source-model.json" else 64) * 1024**2
        for name, data in files.items()
    ):
        raise BridgeError("model_artifact_processing_limit")
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        path = Path(tmp) / "model.zip"
        with zipfile.ZipFile(path, "w") as archive:
            for name, data in files.items():
                archive.writestr(
                    zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED
                )
        if path.stat().st_size > 64 * 1024**2:
            raise BridgeError("model_artifact_processing_limit")
        bundle = publish(directory, path)
        doc.update(
            sha256=bundle["sha256"],
            bytes=bundle["bytes"],
            expires_at=time.time() + 86390,
        )
        manifest = path.with_name("manifest.json")
        manifest.write_bytes(encode(doc))
        os.replace(manifest, directory / (ref + ".artifact.json"))
    return dict(
        artifact_ref=ref,
        model_revision=baseline["model_revision"],
        bundle=bundle,
        metadata=doc,
        **(
            dict(
                calculation_view=dict(
                    **baseline,
                    state="ready",
                    representation="calculation_bus_branch",
                    artifact_ref=ref,
                    derivation=dict(
                        artifact_ref=ref,
                        engine=mapping["engine"],
                        engine_version=version,
                        scenario_revision=mapping["scenario_revision"],
                        demo_only=False,
                    ),
                    element_map=mapping,
                    streams=calculation_structure(mapping),
                )
            )
            if branch
            else {}
        ),
    )


def transport(bus, artifact_ref, *, offset=None, length=65536, expected_sha256=None):
    if not re.fullmatch("[a-f0-9]{64}", artifact_ref):
        raise ValueError("Invalid model reference")
    directory = case_directory(bus)
    path = directory / (artifact_ref + ".artifact.json")
    if not path.is_file():
        raise BridgeError("model_artifact_unavailable")
    doc = json.loads(path.read_bytes())
    if doc["artifact_ref"] != artifact_ref or (
        expected_sha256 is not None and expected_sha256 != doc["sha256"]
    ):
        raise BridgeError("national_case_source_changed")
    if time.time() >= doc["expires_at"]:
        raise BridgeError("model_artifact_expired")
    if offset is None:
        return dict(doc, gaps=doc["source_gaps"])
    chunk = read_case(bus, doc["sha256"], offset, length)
    chunk["base64"] = chunk.pop("content_base64")
    return dict(chunk, artifact_ref=artifact_ref)
