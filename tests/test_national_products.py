"""The historical product index must never broaden a request or attest a grid."""

import json
from types import SimpleNamespace

import pytest

from epri_national_dispatch_bus.grid_products import SCHEMA, catalog, identity, minute
from epri_national_dispatch_bus.grid_case import grid_case, list_cases, digest
from epri_national_dispatch_bus.source import BridgeError


@pytest.fixture
def archive(tmp_path):
    bus = SimpleNamespace(
        root=tmp_path,
        archive=True,
        observation_library_path=tmp_path,
        fingerprint="a",
        expected_source="b",
    )
    base = dict(
        schema="national-grid-observations/1",
        atlas_fingerprint="a",
        source_fingerprint="b",
        cases=[],
        real_power_flow_ready=False,
    )
    (tmp_path / "catalog.json").write_text(json.dumps(base))
    items = []
    for m in (57, 58, 59):
        row = dict(
            kind="section",
            grid="G",
            name="S",
            observation_time=f"2026-12-20T23:{m}:00+08:00",
        )
        record = dict(row, members=[dict(p=4), dict(p=-4)], reported=0)
        items.append(dict(row, record=record, case_id=identity(record)))
    (tmp_path / "products.json").write_text(
        json.dumps(dict(schema=SCHEMA, catalog_revision=digest(base), items=items))
    )
    return bus


def test_closed_section_index(archive):
    query = dict(case_kind="section", grid="G")
    first = list_cases(archive, **query, page_size=2)
    assert first["total"] == 3 and first["next_page"] == 2
    last = list_cases(archive, **query, page_size=2, page_index=2)
    (item,) = last["cases"]
    assert not last["next_page"] and not item["power_flow_ready"]
    assert list_cases(archive, **query, history_at=item["observation_time"])[
        "cases"
    ] == [item]
    assert not list_cases(archive, **query, history_at="2026-12-20T23:56+08:00")[
        "cases"
    ]
    assert not list_cases(archive, verified_only=True)["grids"]
    args = dict(query, expected_case_id=item["case_id"], purpose="open")
    result = grid_case(archive, **args)
    assert (
        result["member_sum"] == 0 and result["residual"] == 0 and "native" not in result
    )
    for change in (
        dict(grid="other"),
        dict(history_at=first["cases"][0]["observation_time"]),
        dict(expected_case_id="wrong"),
        dict(case_kind="branch"),
    ):
        with pytest.raises(BridgeError):
            grid_case(archive, **(args | change))
    for change in (
        dict(engine="pandapower"),
        dict(purpose="operating"),
        dict(enrich_from_bus=True),
        dict(expected_case_id=None),
    ):
        with pytest.raises(ValueError):
            grid_case(archive, **(args | change))


@pytest.mark.parametrize(
    "value",
    [
        "2026-12-20",
        "2026-12-20T23:59",
        "2026-12-20T23:59:20+08:00",
        "2026-12-20T23:59Z",
    ],
)
def test_exact_minute_required(value):
    with pytest.raises(ValueError):
        minute(value)


@pytest.mark.parametrize("change", ["stale", "duplicate", "edited"])
def test_product_revision_rejected(archive, change):
    path = archive.root / "products.json"
    data = json.loads(path.read_text())
    if change == "stale":
        data["catalog_revision"] = "previous"
    elif change == "duplicate":
        data["items"].append(data["items"][0])
    else:
        data["items"][0]["record"]["reported"] = 1
    path.write_text(json.dumps(data))
    with pytest.raises(BridgeError):
        catalog(archive)


def test_series_reference_and_specific_minute(archive, monkeypatch):
    from epri_national_dispatch_bus.grid_series import RELEASE

    pins = tuple(i["case_id"] for i in catalog(archive))
    monkeypatch.setitem(RELEASE, "SGAI-S99", pins)
    query = dict(grid="sgai-s99")
    rows = list_cases(archive, **query)["cases"]
    assert [i["reference_case"] for i in rows] == [False, False, True]
    assert grid_case(archive, **query)["case_id"] == pins[-1]
    assert (
        grid_case(archive, **query, history_at=rows[0]["observation_time"])["case_id"]
        == pins[0]
    )
    with pytest.raises(BridgeError):
        grid_case(
            archive,
            **query,
            expected_case_id=pins[1],
            history_at=rows[0]["observation_time"],
        )
    with pytest.raises(BridgeError):
        grid_case(archive, **query, case_kind="branch")
    with pytest.raises(ValueError):
        list_cases(archive, **query, verified_only=True)
    monkeypatch.setitem(RELEASE, "SGAI-S99", (*pins, "absent"))
    with pytest.raises(BridgeError):
        grid_case(archive, **query)
