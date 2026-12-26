import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from data_gateway.instance_context import InstanceContext
from data_gateway.toolset_runtime import ToolsetRuntime
from epri_national_dispatch_bus.access_guard import PROTECTED, lane
from epri_national_dispatch_bus.monthly_features import query, request
from epri_national_dispatch_bus.source import BridgeError, HTTPBridge

ARGS = dict(
    object_id="0101340000",
    metric_id="11032001",
    data_source_id="0021990100",
    month="2024-02",
)
ROW = dict(
    create_time="2024-02-01",
    average=101.2,
    max_value=150.8,
    max_value_time="2024-02-01 14:00:00",
    min_value=60.3,
    min_value_time="2024-02-01 04:00:00",
    integral_power=145728.5,
)
TOOL = "query_national_month_features"


def reply(rows, **changes):
    key = dict(sgDevId=ARGS["object_id"], sgStId="")
    key.update(changes)
    return dict(
        success=True, body=json.dumps(dict(code=200, result={json.dumps(key): rows}))
    )


def test_runtime(tmp_path, monkeypatch):
    calls = []

    def respond(self, req, timeout):
        calls.append(req)
        return reply([ROW])

    monkeypatch.setattr(HTTPBridge, "call", respond)
    root = (
        Path(__file__).resolve().parents[1]
        / "providers/epri-national-dispatch-bus/contracts"
    )
    path = tmp_path / "gateway.json"
    path.write_text(
        json.dumps(
            dict(
                toolset_sources=[str(root / "national_measurement_data.json")],
                tool_connections={
                    "epri-national-dispatch-bus": dict(
                        url="http://fixture",
                        token_file="unused",
                        state_path=str(tmp_path),
                    )
                },
            )
        )
    )
    runtime = ToolsetRuntime(InstanceContext.from_file(path))
    assert TOOL not in runtime.published
    assert not calls
    from epri_national_dispatch_bus.operations import NationalBus

    result = query(
        NationalBus(dict(url="http://fixture", state_path=str(tmp_path))), **ARGS
    )
    assert result["rows"] == [ROW]
    assert not result["month_coverage_verified"]
    (req,) = calls
    assert TOOL in PROTECTED and lane(req) == "measurement"
    assert req["method"] == "PwrgridCalConMeas"
    assert req["params"]["endTime"] == "2024-02-29 23:59:59"
    assert set(req["params"]) == {
        "dataType",
        "ids",
        "measType",
        "dataSourceId",
        "startTime",
        "endTime",
    }


@pytest.mark.parametrize(
    "override",
    [
        dict(month="2099-12"),
        dict(month="2025-13"),
        dict(metric_id="00002001"),
        dict(object_id="120134000000000001", metric_id="00002001"),
        dict(station_id="01113400000001"),
        dict(data_source_id="0101340000"),
    ],
)
def test_reject_before_call(override):
    with pytest.raises(ValueError):
        query(
            SimpleNamespace(call=lambda *_: pytest.fail("unexpected call")),
            **dict(ARGS, **override),
        )


@pytest.mark.parametrize(
    "response",
    [
        reply([ROW, ROW]),
        reply([ROW], sgStId="01113400000001"),
        reply([ROW], sgDevId="0101350000"),
        reply([dict(ROW, average="nan")]),
        reply([dict(ROW, min_value_time="2024-03-01 00:00:00")]),
        dict(success=True, body=dict(code=501)),
        dict(success=False),
    ],
)
def test_no_retry(response):
    calls = []
    with pytest.raises(BridgeError):
        query(SimpleNamespace(call=lambda *a: calls.append(a) or response), **ARGS)
    assert len(calls) == 1


def test_empty():
    data = query(SimpleNamespace(call=lambda *_: reply([])), **ARGS)
    assert data["gaps"] and not data["automatic_minute_fallback"]


def test_endpoint():
    req = request(
        **dict(
            ARGS,
            object_id="120134000000000001",
            metric_id="00002001",
            station_id="01113400000001",
        )
    )
    assert req["params"]["ids"][0]["sgStId"] == "01113400000001"
    assert req["service"].endswith("CalculateDevMeasHis")


def test_java_accepts_only_bounded_feature_requests(tmp_path):
    import shutil
    import subprocess
    from epri_national_dispatch_bus.monthly_features import ROUTES

    if not shutil.which("javac") or not shutil.which("java"):
        pytest.skip("JDK required")
    java = (
        Path(__file__).resolve().parents[1]
        / "providers/epri-national-dispatch-bus/java/NationalBusReadBridge.java"
    )
    harness = tmp_path / "FeatureHarness.java"
    harness.write_text("""
import java.util.*;
public class FeatureHarness {
    public static void main(String[] args) {
        Map<String,Object> p = new HashMap<>();
        Map<String,String> id = new HashMap<>();
        id.put("sgDevId",args[2]);
        id.put("sgStId",args[3]);
        p.put("ids",Collections.singletonList(id));
        p.put("measType",args[4]);
        p.put("dataSourceId",args[5]);
        p.put("startTime",args[6]);
        p.put("endTime",args[7]);
        p.put("dataType",0);
        if (!NationalBusReadBridge.featureRequest(args[0],args[1],p)) throw new AssertionError();
        if (NationalBusReadBridge.featureRequest(args[0],"GenericCalConMeas",p)) throw new AssertionError();
        p.put("interval",1);
        if (NationalBusReadBridge.featureRequest(args[0],args[1],p)) throw new AssertionError();
        p.remove("interval");
        p.put("endTime","2024-03-01 00:00:00");
        if (NationalBusReadBridge.featureRequest(args[0],args[1],p)) throw new AssertionError();
        p.put("endTime",args[7]);
        p.put("ids",Arrays.asList(id,id));
        if (NationalBusReadBridge.featureRequest(args[0],args[1],p)) throw new AssertionError();
    }
}
""")
    subprocess.run(
        ["javac", "--release", "8", "-d", str(tmp_path), str(java), str(harness)],
        check=True,
    )
    for code, (_, metric) in ROUTES.items():
        length = {"0101": 10, "0111": 14, "0112": 14}.get(code, 18)
        req = request(
            **dict(
                ARGS,
                object_id=code.ljust(length, "0"),
                metric_id=metric,
                station_id="01123400000024" if code == "1201" else None,
            )
        )
        p = req["params"]
        (obj,) = p["ids"]
        subprocess.run(
            [
                "java",
                "-cp",
                str(tmp_path),
                "FeatureHarness",
                req["service"],
                req["method"],
                obj["sgDevId"],
                obj["sgStId"],
                p["measType"],
                p["dataSourceId"],
                p["startTime"],
                p["endTime"],
            ],
            check=True,
        )


def test_denied_and_operator_hold(monkeypatch):
    calls = []
    bus = SimpleNamespace(
        call=lambda *a: (
            calls.append(a) or dict(success=False, error="feature_access_denied")
        )
    )
    monkeypatch.delenv("NATIONAL_CON_FEATURE_ACCESS_DENIED", raising=False)
    with pytest.raises(BridgeError, match="source_feature_access_denied") as exc:
        query(bus, **ARGS)
    assert exc.value.source_code == "4005"
    monkeypatch.setenv("NATIONAL_CON_FEATURE_ACCESS_DENIED", "1")
    with pytest.raises(BridgeError, match="source_container_feature_disabled"):
        query(bus, **ARGS)
    assert len(calls) == 1
    with pytest.raises(BridgeError, match="source_feature_access_denied"):
        query(bus, **dict(ARGS, object_id="110134000000000002", metric_id="00002001"))
    assert len(calls) == 2
