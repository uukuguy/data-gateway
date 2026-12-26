"""Offline acceptance checks for the station equivalent."""

import json
import os
from pathlib import Path
from types import SimpleNamespace
import zipfile
import pytest
from epri_national_dispatch_bus.ah4 import CODE, REF
from epri_national_dispatch_bus.grid_case import grid_case, list_cases, case_directory
from epri_national_dispatch_bus.source import BridgeError


def test_no_implicit_fallback(tmp_path):
    bus = SimpleNamespace(root=tmp_path)
    assert not list_cases(bus, grid=CODE)["cases"]
    with pytest.raises(BridgeError):
        grid_case(bus, grid=CODE)
    for change in [
        dict(engine="pypsa"),
        dict(enrich_from_bus=True),
        dict(purpose="operating"),
        dict(case_kind="branch"),
    ]:
        with pytest.raises(ValueError):
            grid_case(bus, grid=CODE, **change)
    with pytest.raises(ValueError):
        list_cases(bus, grid=CODE, verified_only=True)


@pytest.mark.skipif(os.getenv("CHECK_PRIVATE_AH4") != "1", reason="private AH4 archive")
def test_private_ah4(tmp_path):
    import pandapower as pp
    from epri_national_dispatch_bus.ah4 import solve, archive

    folder = Path("runtime/national-grid-cases/observations")
    doc = json.loads((folder / "catalog.json").read_text())
    bus = SimpleNamespace(
        root=tmp_path,
        archive=True,
        observation_library_path=folder,
        fingerprint=doc["atlas_fingerprint"],
        expected_source=doc["source_fingerprint"],
    )
    rows = list_cases(bus, grid=CODE, page_size=100)["cases"]
    options = dict(case_kind="station_equivalent")
    first = list_cases(bus, **options, page_size=50)
    assert first["schema"] == "national-grid-products/1"
    assert first["case_kind"] == options["case_kind"]
    assert first["next_page"] == 2 and len(first["cases"]) == 50
    assert not list_cases(bus, **options, grid="other")["cases"]
    assert grid_case(bus, grid=CODE, **options)["preview"]["lines"] == 6
    assert len({r["case_id"] for r in rows}) == 60
    assert [r["observation_time"] for r in rows if r["reference_case"]] == [REF]
    for item in archive(bus):
        net, report = solve(item["record"])
        assert net.converged and len(report["ends"]) == 12
        assert report["slack_mw"] == pytest.approx(item["review"]["slack_mw"])
    result = grid_case(bus, grid=CODE, purpose="open", with_bundle=True)
    assert result["observation_time"] == REF and not result["real_power_flow_ready"]
    assert result["calculation_view"]["element_map"]["mapped_elements"] == 38
    with zipfile.ZipFile(case_directory(bus) / result["bundle"]["sha256"]) as z:
        net = pp.from_json_string(z.read("model.pandapower.json").decode())
    pp.runpp(net, numba=False, calculate_voltage_angles=True, init="flat")
    assert net.converged
    assert net.res_ext_grid.at[0, "p_mw"] == pytest.approx(result["review"]["slack_mw"])
    assert (
        grid_case(bus, grid=CODE, expected_case_id=rows[0]["case_id"])[
            "observation_time"
        ]
        == rows[0]["observation_time"]
    )
    for change in [
        dict(history_at=REF, expected_case_id=rows[0]["case_id"]),
        dict(history_at="2026-12-18T13:00:00+08:00"),
    ]:
        with pytest.raises(BridgeError):
            grid_case(bus, grid=CODE, **change)
    bus.observation_library_path = tmp_path
    (tmp_path / "catalog.json").write_text(json.dumps(doc))
    (tmp_path / "ah4.json").write_text("{}")
    with pytest.raises(BridgeError):
        list_cases(bus, grid=CODE)
