"""Run the application's imported model through its registered authority."""

import asyncio
import json
import tempfile
from pathlib import Path
from scripts.check_national_capstone import check
from scripts.national_snapshot_contracts import replay_registrations
from data_gateway.instance_context import InstanceContext
from data_gateway.toolset_runtime import ToolsetRuntime


async def run(root, library):
    paths = []
    for doc in replay_registrations(model_transport=True):
        path = root / (doc["id"] + ".json")
        path.write_text(json.dumps(doc))
        paths.append(str(path))
    config = root / "gateway.json"
    config.write_text(
        json.dumps(
            dict(
                toolset_sources=paths,
                tool_connections={
                    "epri-national-dispatch-bus": dict(
                        private_replay_path=str(Path("runtime/atlas-replay").resolve()),
                        observation_library_path=str(library.resolve()),
                        state_path=str(root / "state"),
                    )
                },
            )
        )
    )
    runtime = ToolsetRuntime(InstanceContext.from_file(config))

    async def invoke(tool, params):
        packet = (await runtime.call(tool, params)).structuredContent
        if packet["status"] not in ("ok", "partial"):
            raise RuntimeError(tool, packet.get("gaps"))
        assert packet["provenance"]["source_requests"] == 0
        return packet

    await verify(invoke)


async def verify(invoke):
    import hashlib
    import base64

    for kind in ("section", "branch"):
        items = (
            await invoke(
                "list_national_grid_cases", dict(case_kind=kind, page_size=100)
            )
        )["data"]["cases"]
        assert len(items) == (18 if kind == "branch" else 36)
        for idx, item in enumerate(items):
            args = dict(
                grid=item["grid"],
                case_kind=kind,
                expected_case_id=item["case_id"],
                history_at=item["observation_time"],
            )
            opened = (await invoke("get_national_grid_case", args))["data"]
            assert (
                opened["case_id"] == item["case_id"]
                and not opened["real_power_flow_ready"]
            )
            if kind == "section":
                assert abs(opened["residual"]) < 0.01 and not opened["power_flow_ready"]
                continue
            result = await check(invoke, opened)
            assert result["converged"] and result["result_ref"]
            view = opened["calculation_view"]
            assert (
                view["selection_ref"] == item["case_id"]
                and view["artifact_ref"] == opened["artifact_ref"]
            )
            assert (
                len(view["streams"]["devices"]) == 5
                and len(view["streams"]["connections"]) == 4
            )
            other = (
                await invoke("get_national_grid_case", dict(args, engine="pypsa"))
            )["data"]
            assert other["case_id"] == item["case_id"] and other["native"][
                "filename"
            ].endswith(".nc")
            sha = hashlib.sha256()
            offset = 0
            while offset is not None:
                part = (
                    await invoke(
                        "read_national_grid_case",
                        dict(artifact=other["native"]["artifact"], offset=offset),
                    )
                )["data"]
                sha.update(base64.b64decode(part["content_base64"], validate=True))
                offset = part["next_offset"]
            assert sha.hexdigest() == other["model_revision"]
        print("verified", kind, len(items), flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(run(Path(tmp), Path("runtime/national-grid-cases/observations")))
