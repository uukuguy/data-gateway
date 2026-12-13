"""Recover an executed-but-discarded native result without replay or payload export."""

import asyncio
import json
from unittest.mock import patch

import httpx
import pytest


def test_query_discard_survives_lost_http_response():
    pytest.importorskip("capstone_agent.data_gateway_mcp")
    pytest.importorskip("epri_query.server")
    from epri_query.database.exploration import Exploration
    from epri_query.errors import SourceError
    from scripts.check_capstone_native_grants import PROVIDER, run, write_grants
    from scripts.check_capstone_receipt_loss import duplicate
    from scripts.check_capstone_shared_session import (
        bind,
        connection,
        control,
        execute,
        prepare,
    )

    async def exercise(root, token, client, path, gate, reads):
        gate.release.set()
        write_grants(
            root, {token: dict(providers=[PROVIDER], investigation_subject="reader")}
        )
        args = await prepare(client, await client.prepare(), "s1")
        async with connection(root, token) as http:
            scope = await bind(http)
            for index, (reason, code) in enumerate(
                [
                    ("source_changed", "query_rows_discarded_source_changed"),
                    ("schema_recheck_failed", "query_rows_discarded_schema_unverified"),
                ],
                1,
            ):
                label = f"discard-{index}"

                async def lose(response):
                    await response.aread()
                    packet = response.json()["result"]["structuredContent"]
                    assert packet["status"] == "error" and packet["data"] == {}
                    assert packet["error"]["reason"] == reason
                    raise httpx.ReadError("synthetic loss", request=response.request)

                # Inject at the verification boundary after the real SQLite read.
                failure = SourceError(
                    reason, "private failure", executed=True, rows_discarded=True
                )
                with patch.object(
                    Exploration, "_verify_executed_plan", side_effect=failure
                ) as verify:
                    async with connection(
                        root, token, event_hooks={"response": [lose]}
                    ) as lossy:
                        with pytest.raises(httpx.ReadError, match="synthetic loss"):
                            await execute(lossy, scope, args, label)
                    verify.assert_called_once()

                query = dict(**scope, client_call_id=label)
                receipt = await control(http, "read", query)
                assert (
                    receipt["state"] == "observed"
                    and receipt["observed_status"] == "error"
                )
                assert (
                    receipt["error_code"] == code
                    and receipt["automatic_retry"] is False
                )
                await duplicate(http, scope, args, label, receipt)
                assert len(reads) == index
                logs = await control(http, "logs", query)
                assert any(
                    "已执行" in row["message"] and "已丢弃" in row["message"]
                    for row in logs["records"]
                )
                evidence = await control(http, "evidence", query)
                assert (
                    evidence["first_confirmed_anomaly"]["error_category"]
                    == "source_unavailable"
                )
                assert code not in json.dumps(evidence)
                for value in (
                    "main.stations",
                    args["expected_query_ref"],
                    "private failure",
                ):
                    assert value not in json.dumps([receipt, logs, evidence])
            stale = dict(
                args,
                request=dict(args["request"], expected_field_context_sha256="f" * 64),
            )

            async def lose_rejection(response):
                await response.aread()
                result = response.json()["result"]
                error = result["structuredContent"]["error"]
                assert (
                    error["reason"] == "field_context_changed"
                    and error["scope"]["executed"] is False
                )
                # This grant publishes structured_query only. A receipt must
                # survive even though the metadata recovery tool is offline.
                assert "data-gateway/recovery-tool" not in (result.get("_meta") or {})
                raise httpx.ReadError("lost rejection", request=response.request)

            async with connection(
                root, token, event_hooks={"response": [lose_rejection]}
            ) as lossy:
                with pytest.raises(httpx.ReadError, match="lost rejection"):
                    await execute(lossy, scope, stale, "field-change")
            query = dict(**scope, client_call_id="field-change")
            receipt = await control(http, "read", query)
            assert (
                receipt["observed_status"] == "error"
                and receipt["error_code"] == "field_context_changed"
            )
            await duplicate(http, scope, stale, "field-change", receipt)
            assert len(reads) == 3
            logs = await control(http, "logs", query)
            assert any(
                "原关键词" in r["message"] and "未执行" in r["message"]
                for r in logs["records"]
            )
            evidence = await control(http, "evidence", query)
            assert (
                evidence["first_confirmed_anomaly"]["error_category"]
                == "source_unavailable"
            )
            for value in ("main.stations", "f" * 64, args["expected_query_ref"]):
                assert value not in json.dumps([receipt, logs, evidence])
            await control(http, "close", scope)

    asyncio.run(run(shared_check=exercise))
