"""Check catalog changes and live grant narrowing through the Capstone HTTP adapter."""

import json
from secrets import token_hex

from data_gateway.http_middleware import BearerMiddleware
from scripts import series_fixture


async def verify_transition(root, patch, build, reads, profiles, adapter, serve):
    grants = root / "access.json"
    patch.setenv("DATA_GATEWAY_ACCESS_FILE", str(grants))
    token = token_hex(24)
    admin = token_hex(24)
    events = []
    phase = "initial"

    def authorize(providers):
        pending = root / "access.new"
        pending.touch(mode=0o600)
        pending.write_text(json.dumps({token: {"providers": providers}}))
        pending.replace(grants)

    async def invoke(name, *, reject=None, **args):
        reply = await client.call("data_gateway_" + name, args, catalog)
        packet = reply["structuredContent"]
        if reject:
            assert packet["status"] == "error", (name, packet["status"])
            assert packet["gaps"][0]["reason"] == reject, packet["gaps"]
        else:
            assert not reply.get("isError") and packet["status"] == "ok", packet.get(
                "gaps"
            )
        events.append(
            dict(
                phase=phase,
                tool=name,
                action=args.get("action"),
                outcome=reject or "ok",
                reads=len(reads),
            )
        )
        return packet.get("data", {})

    async def discover():
        return await invoke("discover_series_sources", query="青禾省")

    async def reject_plan(ref, reason):
        for action in ("status", "advance", "retry", "replay"):
            await invoke("run_series_plan", plan_ref=ref, action=action, reject=reason)
        await invoke("read_series_evidence", plan_ref=ref, shard=0, reject=reason)

    authorize(["grid", "audit"])
    app = BearerMiddleware(build().streamable_http_app(), admin)
    async with serve(root, app, adapter) as connect:
        client = connect("reader.json", token)
        catalog = await client.prepare()
        original = await discover()
        ids = {c["unit"]: c["id"] for c in original["candidates"]}
        args = dict(
            power_series_id=ids["MW"],
            reported_series_id=ids["MWh"],
            baseline_month="2025-07",
            target_month="2026-07",
            period_hours=12,
            expected_catalog_revision=original["catalog_revision"],
        )
        plan = await invoke("prepare_monthly_comparison", **args)
        old = plan["plan_ref"]
        part = await invoke("run_series_plan", plan_ref=old, max_shards=1)
        assert part["remaining_shards"] == 14 and len(reads) == 1
        before = await invoke("read_series_evidence", plan_ref=old, shard=0, limit=1)
        assert before["rows"][0][1] == 107

    # Preserve instance, credentials, directory IDs and retained inputs across restart.
    power = series_fixture.power

    async def revised_power(object_id, start_time, end_time):
        packet = await power(object_id, start_time, end_time)
        for row in packet["data"]["points"]:
            row["value"] += 1
        return packet

    phase = "revised"
    profiles[0]["revision"] = "r2-transition"
    patch.setattr(series_fixture, "power", revised_power)
    app = BearerMiddleware(build().streamable_http_app(), admin)
    async with serve(root, app, adapter) as connect:
        client = connect("reader.json", token)
        catalog = await client.prepare()
        await invoke(
            "discover_series_sources",
            query="青禾省",
            offset=1,
            expected_catalog_revision=original["catalog_revision"],
            reject="analysis_catalog_changed",
        )
        await invoke(
            "prepare_monthly_comparison", **args, reject="analysis_catalog_changed"
        )
        await reject_plan(old, "analysis_binding_changed")
        assert len(reads) == 1
        current = await discover()
        assert current["catalog_revision"] != original["catalog_revision"]
        assert ids == {c["unit"]: c["id"] for c in current["candidates"]}
        args["expected_catalog_revision"] = current["catalog_revision"]
        fresh = await invoke("prepare_monthly_comparison", **args)
        ref = fresh["plan_ref"]
        assert ref != old and len(reads) == 1
        final = await invoke("run_series_plan", plan_ref=ref, max_shards=16)
        assert reads[0] == reads[1] and len(reads) == 16
        assert len(set(reads[1:])) == 15
        page = await invoke("read_series_evidence", plan_ref=ref, shard=0, limit=1)
        assert (
            page["rows"][0][1] == 108 and page["input_sha256"] != before["input_sha256"]
        )
        summary = final["monthly_summary"]
        assert summary["baseline"]["converted_energy_MWh"] == str(118 * 744)
        assert summary["target"]["converted_minus_reported_MWh"] == "713"

        phase = "restricted"
        authorize(["grid"])
        # Reuse the accepted Capstone catalog once before refreshing the grant view.
        try:
            await invoke(
                "read_series_evidence",
                plan_ref=ref,
                shard=0,
                reject="analysis_reference_unavailable",
            )
        except adapter.GatewayError as error:
            assert str(error) == "gateway_publication_changed", str(error)
            events.append(
                dict(
                    phase=phase,
                    tool="read_series_evidence",
                    action=None,
                    outcome=str(error),
                    reads=len(reads),
                )
            )
        else:
            raise AssertionError("Capstone accepted the obsolete authorization view")
        assert len(reads) == 16
        catalog = await client.prepare()
        await reject_plan(ref, "analysis_reference_unavailable")
        await invoke(
            "prepare_monthly_comparison", **args, reject="analysis_catalog_changed"
        )
        limited = await discover()
        assert limited["catalog_revision"] != current["catalog_revision"]
        assert [c["id"] for c in limited["candidates"]] == [ids["MW"]]
        assert ids["MWh"] not in json.dumps(limited)
        args["expected_catalog_revision"] = limited["catalog_revision"]
        await invoke(
            "prepare_monthly_comparison", **args, reject="analysis_source_unavailable"
        )
        assert len(reads) == 16
        del args["reported_series_id"]
        new = await invoke("prepare_monthly_comparison", **args)
        assert new["budget"]["planned_reads"] == 10
        result = await invoke(
            "run_series_plan", plan_ref=new["plan_ref"], max_shards=16
        )
        assert len(reads) == 26 and all(row[0] == "power" for row in reads[16:])
        assert len(set(reads[16:])) == 10
        assert "reported_energy_MWh" not in result["monthly_summary"]["target"]
        assert result["monthly_summary"]["target"]["converted_energy_MWh"] == str(
            138 * 744
        )
    return dict(
        scope="synthetic_loopback",
        model_called=False,
        case="transition",
        steps=events,
        source_reads=len(reads),
        old_first_MW=107,
        revised_first_MW=108,
        revised_difference_MWh="713",
        restricted_power_reads=10,
    )
