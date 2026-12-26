"""Check the pinned grade C series, including standalone NR replay."""

import json
import os
from pathlib import Path
from types import SimpleNamespace
import pytest
from epri_national_dispatch_bus.grid_case import grid_case, list_cases
from epri_national_dispatch_bus.source import BridgeError


@pytest.mark.parametrize("code", ["SGAI-AH5", "SGAI-AH13"])
def test_ah5_no_fallback(tmp_path, code):
    bus = SimpleNamespace(root=tmp_path)
    assert list_cases(bus, grid=code)["cases"] == []
    with pytest.raises(BridgeError):
        grid_case(bus, grid=code)


@pytest.mark.skipif(os.getenv("CHECK_PRIVATE_AH5") != "1", reason="private AH5")
@pytest.mark.parametrize("code", ["SGAI-AH5", "SGAI-AH13"])
def test_private_ah5(tmp_path, code):
    import pandapower as pp

    folder = Path("runtime/national-grid-cases/observations")
    doc = json.loads((folder / "catalog.json").read_text())
    bus = SimpleNamespace(
        root=tmp_path,
        archive=True,
        observation_library_path=folder,
        fingerprint=doc["atlas_fingerprint"],
        expected_source=doc["source_fingerprint"],
    )
    rows = list_cases(bus, grid=code)["cases"]
    assert len({r["case_id"] for r in rows}) == 5
    assert grid_case(bus, grid=code)["observation_time"][11:16] == "12:38"
    assert [r["observation_time"][11:16] for r in rows] == [
        "06:03",
        "08:28",
        "12:38",
        "14:14",
        "18:47",
    ]
    for row in rows:
        verify_snapshot(bus, row, pp)


def verify_snapshot(bus, row, pp):
    assert row["quality_grade"] == "C" and not row["real_power_flow_ready"]
    assert (
        row
        in list_cases(
            bus, case_kind="station_equivalent", history_at=row["observation_time"]
        )["cases"]
    )
    result = grid_case(
        bus,
        purpose="open",
        history_at=row["observation_time"],
        grid=row["grid"],
        expected_case_id=row["case_id"],
        with_bundle=True,
    )
    import base64
    import hashlib
    from epri_national_dispatch_bus.grid_case import read_case

    key = result["native"]["sha256"]
    payload = bytearray()
    while True:
        page = read_case(bus, key, offset=len(payload), length=4096)
        payload.extend(base64.b64decode(page["content_base64"], validate=True))
        if page["next_offset"] is None:
            break
        assert page["next_offset"] == len(payload)
    assert hashlib.sha256(payload).hexdigest() == key
    net = pp.from_json_string(payload.decode())
    assert (
        row["analysis_permissions"]
        == result["analysis_permissions"]
        == net.gateway_quality["analysis_permissions"]
    )
    assert row["analysis_permissions"] == dict(
        station_equivalent_replay=True,
        operating_power_flow=False,
        operational_overload_claim=False,
    )
    pp.runpp(net)
    assert net.converged and net.name == row["grid"]
    shape = (13, 26, 67) if row["grid"] == "SGAI-AH13" else (5, 8, 28)
    assert (len(net.bus), len(net.line), len(net.load)) == shape
    if shape[0] == 13:
        assert net.ext_grid.at[0, "source_table"] == "SG_CON_CONVERSUBSTATION_B"
        assert (
            net.bus.at[net.ext_grid.bus.at[0], "source_table"]
            == "SG_CON_CONVERSUBSTATION_B"
        )
        assert result["calculation_view"]["element_map"]["mapped_elements"] == 107
    for ref, x in zip(result["reference_flow"], net.res_line.itertuples(), strict=True):
        for key in ("p_from_mw", "p_to_mw", "q_from_mvar", "q_to_mvar"):
            assert getattr(x, key) == pytest.approx(ref[key], abs=1e-5)
