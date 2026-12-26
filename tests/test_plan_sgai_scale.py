import networkx as nx
import pytest

from scripts.plan_sgai_scale import shortlist


def test_parallel_lines_do_not_create_corridor_cycle():
    g = nx.MultiGraph()
    for k, u, v in [(1, "a", "b"), (2, "a", "b"), (3, "b", "c")]:
        g.add_edge(u, v, key=k, pq=True, rxb=True)
    args = (g, ["a", "b"], {"a": {"t1", "t2"}}, 4, (4, 4, 3, 4, 1, 2))
    with pytest.raises(ValueError):
        shortlist(*args)
    g.add_edge("a", "c", key=4, pq=False, rxb=False)
    c = shortlist(*args)
    assert c["independent_cycles"] == 1
    assert c["line_ids"] == [1, 2, 3, 4]
    assert c["missing_terminal_pq"] == c["missing_rxb"] == [4]
    assert c["transformer_ids"] == ["t1", "t2"]
    with pytest.raises(ValueError):
        shortlist(*args[:-1], (4, 4, 3, 4, 1, 1))


def test_typical_day_requires_complete_distinct_regimes():
    from scripts.anhui_typical_day import select

    with pytest.raises(ValueError):
        select([1] * 1439)
    with pytest.raises(ValueError):
        select([1] * 1440)
    values = [100] * 1440
    values[360], values[510], values[758], values[860], values[1120] = (
        0,
        210,
        220,
        20,
        140,
    )
    assert [i for i, _ in select(values)] == [360, 510, 758, 860, 1120]


def test_split_at_converter_keeps_local_signed_ports():
    from scripts.anhui_backbone_check import split_at

    model = dict(
        stations=dict(a={}, b={}, c={}),
        slack="a",
        boundary=[],
        lines=[
            dict(
                a="a", b="c", name="ac", ends=["a1", "c1"], observed=[[-3, 4], [5, 6]]
            ),
            dict(
                a="c", b="b", name="cb", ends=["c2", "b1"], observed=[[7, 8], [9, -10]]
            ),
        ],
    )
    parts = list(split_at(model, "c"))
    assert sorted(
        (row["id"], row["p"], row["q"]) for part in parts for row in part["boundary"]
    ) == [("a1", -3, 4), ("b1", 9, -10)]
    assert len(parts) == 2 and not any(part["lines"] for part in parts)
