"""Offline regression and opt-in replay of private branch measurements."""

from collections import defaultdict
import json
import os
import pytest

from scripts.national_branch_experiment import METRICS, ROOT, reading


@pytest.mark.parametrize("bad", [None, "", float("inf"), "nan", True])
def test_invalid_terminal_reading_is_never_imputed(bad):
    data = defaultdict(list)
    data["a", "source", METRICS[0]].append({"V59": bad})
    with pytest.raises(ValueError, match="finite"):
        reading(data, "a", "source", "V59")


def test_missing_and_duplicate_values_rejected():
    data = defaultdict(list)
    for rows in ([], [{}, {}]):
        data["a", "source", METRICS[0]] = rows
        with pytest.raises(ValueError, match="Missing or duplicate"):
            reading(data, "a", "source", "V59")


@pytest.mark.skipif(
    os.getenv("CHECK_PRIVATE_BRANCHES") != "1", reason="private branch archive"
)
def test_private_replay():
    import pandapower as pp

    folder = ROOT.parent / "experiment" / "pilot" / "replays"
    entries = json.loads((folder / "index.json").read_text())
    assert len(entries) == 18
    for row in entries:
        net = pp.from_json(folder / row["file"])
        assert not net.gateway_quality["real_power_flow_ready"]
        assert len(net.bus) == 2 and len(net.impedance) == 1
        assert net.gateway_quality["source"] == row["source"]
        assert net.gateway_quality["observation_time"] == row["observation_time"]
        assert max(row["errors"].values()) <= 0.02
        pp.runpp(net, numba=False)
        assert net.converged
        s, i = row["measured"]
        assert net.load.p_mw.at[0] == pytest.approx(-i[0])
        assert net.load.q_mvar.at[0] == pytest.approx(-i[1])
        assert net.ext_grid.vm_pu.at[0] * net.bus.vn_kv.at[0] == pytest.approx(s[3])
        assert (
            abs(
                complex(
                    net.res_ext_grid.p_mw.at[0] - s[0],
                    net.res_ext_grid.q_mvar.at[0] - s[1],
                )
            )
            / abs(complex(*s[:2]))
            <= 0.02
        )
