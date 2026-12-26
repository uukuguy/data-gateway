import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from scripts import national_case_terminal_samples as terminal
from scripts import national_terminal_sources as sources

POINT = dict(time="2026-12-20T23:59:00+08:00", slot="V59", source="bus")


def inventory():
    table, filters = sources.window(POINT)
    return dict(
        state="succeeded",
        job_id="job",
        stored_rows=1,
        reported_count=1,
        rows=[dict(DATASOURCE_ID="01", N_ROWS="2")],
        plan=dict(
            table=table,
            filters=filters,
            source_fingerprint="bus",
            group_by=["DATASOURCE_ID"],
            request=dict(
                aggregates=[dict(function="count", column="*", alias="N_ROWS")]
            ),
        ),
    )


@pytest.mark.parametrize(
    "change",
    [
        dict(state="paused"),
        dict(stored_rows=2),
        dict(reported_count=2),
        dict(rows=[dict(DATASOURCE_ID="", N_ROWS=1)]),
        dict(rows=[dict(DATASOURCE_ID="01", N_ROWS=1.5)]),
        dict(stored_rows=2, reported_count=2, rows=inventory()["rows"] * 2),
    ],
)
def test_inventory_rejects_uncertain_source_sets(change):
    with pytest.raises(ValueError):
        sources.validate(inventory() | change, POINT)


def test_inventory_is_bound_to_hour_and_gateway():
    assert sources.validate(inventory(), POINT) == {"01": 2}
    for change in [
        dict(source="other"),
        dict(time="2026-12-20T22:59:00+08:00"),
        dict(slot="V01"),
        dict(time="2026-12-20T23:59:00"),
    ]:
        with pytest.raises(ValueError):
            sources.validate(inventory(), POINT | change)


def test_source_drift_does_not_replace_inventory(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "ROOT", tmp_path)
    data = inventory()

    async def call(tool, params):
        return SimpleNamespace(structuredContent=dict(data=data))

    session = SimpleNamespace(call_tool=call)
    assert (asyncio.run(sources.discover(session, POINT)))["value"] == ["01"]
    data["rows"][0]["N_ROWS"] = "3"
    with pytest.raises(ValueError, match="changed"):
        asyncio.run(sources.discover(session, POINT))
    assert sources.provenance(POINT)["rows"] == 2


def test_cached_terminal_scope(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "ROOT", tmp_path)
    monkeypatch.setattr(terminal, "ROOT", tmp_path)
    sources.inventory_path(POINT).write_text(json.dumps(inventory()))
    table, filters = sources.window(POINT)
    folder = tmp_path / table
    folder.mkdir()
    row = dict(
        ID="",
        ACLINEEND_ID="e",
        ST_ID="",
        MEAS_TYPE=sources.PQ[0],
        V59="0",
        DATASOURCE_ID="01",
        CREATE_TIME=int(
            datetime.fromisoformat(POINT["time"]).replace(minute=0).timestamp() * 1000
        ),
    )
    doc = dict(
        table=table,
        source="bus",
        job_id="j",
        retrieved=POINT["time"],
        columns=list(row),
        filters=[
            dict(field="ACLINEEND_ID", op="in", value=["e", "empty"]),
            *filters,
            dict(field="DATASOURCE_ID", op="in", value=["01"]),
        ],
    )
    path = folder / "batch.json"
    path.write_text(json.dumps(dict(doc, rows=[row])))
    assert terminal.samples(POINT)["empty"]["rows"] == []
    sources.inventory_path(POINT).write_text(
        json.dumps(dict(inventory(), retrieved="2026-12-20T23:58:00+08:00"))
    )
    with pytest.raises(ValueError, match="Recheck"):
        terminal.samples(POINT, require_recheck=True)
    sources.inventory_path(POINT).write_text(
        json.dumps(dict(inventory(), retrieved="2026-12-21T00:01:00+08:00"))
    )
    assert terminal.samples(POINT, require_recheck=True)["e"]["rows"] == [row]
    for change in [
        dict(ACLINEEND_ID="other"),
        dict(DATASOURCE_ID="02"),
        dict(MEAS_TYPE="other"),
        dict(CREATE_TIME=0),
    ]:
        path.write_text(json.dumps(dict(doc, rows=[row | change])))
        with pytest.raises(ValueError):
            terminal.samples(POINT)


def test_unique_pair_coverage_excludes_cross_source_and_duplicate():
    p, q = [dict(DATASOURCE_ID="01", MEAS_TYPE=m, V59="0") for m in sources.PQ]
    observed = {
        "a": dict(rows=[p, q]),
        "b": dict(rows=[p, p, q]),
        "c": dict(rows=[p, dict(q, DATASOURCE_ID="02")]),
        "d": dict(rows=[p, dict(q, V59="nan")]),
    }

    def line(key, ends, kind):
        return dict(
            atlas=dict(id=key),
            gaps=[],
            terminals=[dict(end=dict(ID=e), nodes=[dict(TYPE=kind)]) for e in ends],
        )

    report = sources.coverage(
        [line("1", "ab", "接地点"), line("2", "cd", "连接点")], observed, [], "V59"
    )
    assert report["terminal_status"] == dict(
        unique_pq_within_source=1,
        duplicate_without_valid_pair=1,
        missing_or_nonfinite_pq=2,
    )
    pairs = [
        dict(source=s, line_id=k) for s, k in [("01", "1"), ("02", "1"), ("01", "2")]
    ]
    report = sources.coverage(
        [line("1", "ab", "接地点"), line("2", "cd", "连接点")],
        dict.fromkeys("abcd", observed["a"]),
        pairs,
        "V59",
    )
    assert report["counts"] == dict(
        terminals_with_same_source_pq=4,
        paired_lines_multiple_sources=1,
        paired_lines_connection_or_bus=1,
        max_paired_lines_one_source=2,
    )


def test_pandapower_reload_checks_values_and_source(tmp_path):
    import zipfile
    from scripts.validate_national_grid_case import verify_line_points

    def table(rows):
        return SimpleNamespace(itertuples=lambda: iter(rows))

    archive = tmp_path / "points.zip"
    pair = dict(
        line_id="L",
        source="01",
        time=POINT["time"],
        ends=[
            dict(id=k, values=dict(zip(sources.PQ, ["0", "-2"]))) for k in ("a", "b")
        ],
    )
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("paired_lines.json", json.dumps([pair]))
    points = [
        SimpleNamespace(
            line_id="L",
            terminal_id=k,
            source="01",
            time=POINT["time"],
            p_raw=0,
            q_raw=-2,
            pq_magnitude=2,
        )
        for k in ("a", "b")
    ]
    net = SimpleNamespace(
        line=table(
            [SimpleNamespace(source_id="L", start_end_id="a", finish_end_id="b")]
        ),
        gateway_quality=dict(observation_time=POINT["time"]),
        observed_pq=table(points),
    )
    verify_line_points(net, archive)
    points[0].q_raw = 2
    with pytest.raises(ValueError, match="value mismatch"):
        verify_line_points(net, archive)
    points[0].q_raw = -2
    points[0].source = "02"
    with pytest.raises(ValueError, match="value mismatch"):
        verify_line_points(net, archive)
    points.pop(0)
    with pytest.raises(ValueError, match="Missing"):
        verify_line_points(net, archive)
