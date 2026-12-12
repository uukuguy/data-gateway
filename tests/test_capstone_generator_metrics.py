"""Reject false confidence in generator metadata or window coverage."""

import pytest

from scripts.capstone_generator_metrics import compare

REF = {"object_type": "generator", "object_id": "fixture", "source_instance": "local"}
EXPECTED = {"p": ("power", "MW", False)}


def page():
    return dict(
        object={"object_ref": REF},
        next_offset=None,
        definition_revision="test",
        metrics=[
            dict(
                measurement_id="p",
                name="power",
                unit="MW",
                obsolete=False,
                measurement_object_type="1101",
                window_data_verified=False,
                bus_binding_verified=False,
                query_options=[],
                queryability="not_mapped_or_obsolete",
                gaps=[],
                source_evidence={"key": {"OBJ_ID": "1101", "MEAS_ID": "p"}},
            )
        ],
    )


@pytest.mark.parametrize("native", [True, False])
def test_unmapped_definition_and_unconfirmed_unit(native):
    data = page()
    compare(data, REF, EXPECTED, native)
    data["metrics"][0].update(unit="", gaps=["unit_not_confirmed"])
    compare(data, REF, {"p": ("power", "", False)}, native)
    data["metrics"] *= 2
    with pytest.raises(AssertionError):
        compare(data, REF, {"p": ("power", "", False)}, native)


@pytest.mark.parametrize(
    ("native", "changes"),
    [
        (True, dict(bus_binding_verified=True)),
        (True, dict(measurement_object_type="0101")),
        (False, dict(query_options=[{"metric_ref": "unexpected"}])),
        (False, dict(window_data_verified=True)),
        (False, dict(source_evidence={"key": {"OBJ_ID": "0101", "MEAS_ID": "p"}})),
        (True, dict(unit="kW")),
        (False, dict(obsolete=True)),
        (True, dict(unit="", gaps=[])),
    ],
)
def test_wrong_identity_or_unexpected_claim(native, changes):
    data = page()
    data["metrics"][0].update(changes)
    with pytest.raises((AssertionError, ValueError)):
        compare(data, REF, EXPECTED, native)
