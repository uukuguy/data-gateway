from types import SimpleNamespace

import pytest

from epri_national_dispatch_bus import ah4
from epri_national_dispatch_bus.grid_case import digest
from epri_national_dispatch_bus.source import BridgeError


def item():
    record = dict(time=ah4.REF, evidence=["fixture"], stations={})
    return dict(record=record, case_id=digest(record), review={})


def test_archive_identity():
    value = item()
    ah4.check_archive_items([value], ah4.CODE)
    for rows, code in [
        ([value, value], ah4.CODE),
        ([value], ah4.AH13),
        ([dict(value, case_id="stale")], ah4.CODE),
    ]:
        with pytest.raises(BridgeError):
            ah4.check_archive_items(rows, code)


def test_routing_requires_matching_time_and_case(monkeypatch):
    value = item()
    monkeypatch.setattr(ah4, "archive", lambda *_: [value])
    bus = SimpleNamespace()
    for bad in ("", "2026-12-18T12:38:01+08:00", "2026-12-18T12:38:00"):
        with pytest.raises(ValueError):
            ah4.listing(bus, bad, 1, 10, code=ah4.CODE)
        with pytest.raises(ValueError):
            ah4.open_case(bus, None, bad, True, False)
    for key, when in [
        (value["case_id"], "2026-12-18T12:39:00+08:00"),
        ("stale", ah4.REF),
    ]:
        with pytest.raises(BridgeError):
            ah4.open_case(bus, key, when, True, False)
    row = ah4.listing(bus, ah4.REF, 1, 10, code=ah4.CODE)["cases"][0]
    opened = ah4.open_case(bus, value["case_id"], ah4.REF, True, False)
    for k, v in ah4.station_quality().items():
        assert row[k] == opened[k] == v


def test_flags_fail_closed():
    q = ah4.station_quality()
    assert not q["analysis_permissions"]["operating_power_flow"]
    for missing in (None, 1, "true", False):
        assert not ah4.analysis_permissions(
            dict(
                q,
                real_power_flow_ready=True,
                injection_verified=missing,
                thermal_rating_verified=True,
            )
        )["operational_overload_claim"]
        assert not ah4.analysis_permissions(dict(q, power_flow_ready=missing))[
            "station_equivalent_replay"
        ]
