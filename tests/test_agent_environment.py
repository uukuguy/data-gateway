import json

import pytest

from data_gateway.agent_documents import EvidenceStore, render_document
from data_gateway.task_requirements import resolve_requirements


def packet(label):
    return {
        "status": "ok",
        "provenance": {
            "data_environment": label,
            "source_instance": "instance",
            "service_instance": "service",
        },
        "data": {"value": 7, "note": "private-sample"},
    }


def report(tmp_path, store, identifier, **options):
    doc = dict(
        title="来源核验",
        summary="见证据记录",
        sections=[
            dict(heading="结论", body="核对环境"),
            dict(heading="依据与局限", body="按来源区分"),
        ],
        citations=[identifier],
    )
    delivery = render_document(doc, store, resolve_requirements(options), tmp_path)
    return delivery, (tmp_path / delivery["file"]).read_text()


@pytest.mark.parametrize("label", ["synthetic", "recorded_sample"])
@pytest.mark.parametrize(
    "tool", ["find_operation_data", "describe_data_table", "provider__execute"]
)
def test_forbidden_packet_is_unavailable_even_to_inspection_and_html(
    tmp_path, label, tool
):
    store = EvidenceStore()
    store.add("list_source_tables", {}, {"status": "ok"})
    identifier = store.add(tool, {}, {"status": "ok", "data": [packet(label)]})
    ref = dict(evidence_id=identifier, pointer="/data/0/data/value")
    assert "private-sample" not in json.dumps(store.items)
    assert store.resolve(dict(evidence_id=identifier))[0]["status"] == "unavailable"
    with pytest.raises(KeyError):
        store.resolve(ref)
    with pytest.raises(KeyError):
        store.calculate(dict(operation="sum", inputs=[ref]))
    delivery, body = report(tmp_path, store, identifier)
    assert delivery["has_gaps"] and "private-sample" not in body


@pytest.mark.parametrize("fmt", ["html", "markdown"])
def test_calculation_inherits_historical_copy_notice(tmp_path, fmt):
    store = EvidenceStore()
    identifier = store.add("describe_data_table", {}, packet("historical_copy"))
    args = dict(
        operation="sum", inputs=[dict(evidence_id=identifier, pointer="/data/value")]
    )
    calculated = store.add("calculate", args, store.calculate(args))
    delivery, body = report(tmp_path, store, calculated, delivery={"format": fmt})
    assert delivery["origins"] == ["historical_copy"]
    assert "历史副本" in body and "不能据此判断当前生产状态" in body


def test_opt_in_sample_and_unknown_are_labeled(tmp_path):
    store = EvidenceStore(True)
    identifier = store.add(
        "describe_data_table", {}, [packet("synthetic"), packet("unknown")]
    )
    delivery, body = report(tmp_path, store, identifier, data={"allow_synthetic": True})
    assert delivery["origins"] == ["synthetic", "unknown"]
    assert "合成/样本" in body and "环境未确认" in body


def test_legacy_discovery_and_business_columns_are_not_service_labels():
    store = EvidenceStore()
    catalog = {"data": [{"origin": "synthetic"}]}
    key = store.add("find_operation_data", {}, catalog)
    assert store.resolve(dict(evidence_id=key))[0] == catalog
    data = packet("live_production")
    data["data"]["data_environment"] = "synthetic"
    key = store.add("read", {}, data)
    assert store.resolve(dict(evidence_id=key))[0] == data
    key = store.add("read", {}, {"data": [{"origin": "recorded_sample"}]})
    assert store.resolve(dict(evidence_id=key))[0]["status"] == "unavailable"


@pytest.mark.parametrize(
    "field", ["source_instance", "service_instance", "data_environment"]
)
def test_percent_change_rejects_mixed_source_context(field):
    store = EvidenceStore()
    current, prior = packet("live_production"), packet("live_production")
    prior["provenance"][field] = (
        "historical_copy" if field == "data_environment" else "other"
    )
    inputs = [
        dict(evidence_id=store.add("read", {}, item), pointer="/data/value")
        for item in (current, prior)
    ]
    with pytest.raises(ValueError, match="source environment"):
        store.calculate(dict(operation="percent_change", inputs=inputs))


def test_intermediate_calculations_preserve_environment_boundaries():
    store = EvidenceStore()
    refs = []
    for label in ("live_production", "historical_copy"):
        item = packet(label)
        item["data"]["status"] = "ok"
        key = store.add("read", {}, item)
        refs.append(dict(evidence_id=key, pointer="/data/value"))

    def total(inputs):
        args = dict(operation="sum", inputs=inputs)
        key = store.add("calculate", args, store.calculate(args))
        return dict(evidence_id=key, pointer="/value")

    live, copy = (total([ref]) for ref in refs)
    mixed = total([live, copy])
    assert (
        store.calculate(dict(operation="percent_change", inputs=[live, live]))["value"]
        == 0
    )
    for inputs in ([live, copy], [mixed, mixed], [live, total([mixed])]):
        with pytest.raises(ValueError, match="source environment"):
            store.calculate(dict(operation="percent_change", inputs=inputs))


def test_task_loop_only_exposes_gap_to_model_and_saved_evidence(tmp_path, monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager

    from data_gateway import agent_runner

    @asynccontextmanager
    async def connect(*args):
        yield None

    class Client:
        def __init__(self, *args):
            pass

        async def request(self, method, *args):
            if method == "tools/list":
                return {
                    "tools": [
                        {
                            "name": "describe_data_table",
                            "inputSchema": {"type": "object"},
                        }
                    ]
                }
            return {"structuredContent": packet("recorded_sample")}

    class Stub:
        model = kind = "test_stub"
        calls = 0

        async def complete(self, messages, definitions):
            self.calls += 1
            assert "private-sample" not in json.dumps(messages)
            if self.calls == 1:
                name, args = "describe_data_table", {}
            else:
                assert (
                    json.loads(messages[-1]["content"])["result"]["status"]
                    == "unavailable"
                )
                name, args = (
                    "submit_report",
                    dict(
                        title="资料核对",
                        summary="无可用数据",
                        sections=[
                            dict(heading="结论", body="未使用样本"),
                            dict(heading="依据与局限", body="数据缺口"),
                        ],
                        citations=["e0001"],
                    ),
                )
            call = dict(
                id=str(self.calls),
                type="function",
                function=dict(name=name, arguments=json.dumps(args)),
            )
            return dict(role="assistant", tool_calls=[call]), {}

    monkeypatch.setattr(agent_runner, "connect", connect)
    monkeypatch.setattr(agent_runner, "LocalMCPClient", Client)
    result = asyncio.run(
        agent_runner.run_task(
            "环境核验",
            resolve_requirements(),
            None,
            tmp_path,
            model=Stub(),
            max_turns=2,
        )
    )
    assert result["status"] == "complete"
    assert result["delivery"]["has_gaps"]
    for filename in ("evidence.json", "events.jsonl", "report.html"):
        assert "private-sample" not in (tmp_path / filename).read_text()
