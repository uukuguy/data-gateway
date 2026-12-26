"""Host-side transport adapter for Capstone's existing GatewayModelArtifactBroker."""


def national_case_transport(invoke, case):
    """Bind one national study result to the broker without shadowing other providers."""
    metadata = case["metadata"]
    bundle = case["bundle"]
    ref = case["artifact_ref"]
    if (case["schema"] != "national-grid-case/1" or metadata["artifact_ref"] != ref
            or metadata["target_format"] != "pandapower" or metadata["sha256"] != bundle["artifact"]
            or metadata["baseline"]["model_revision"] != case["model_revision"]):
        raise ValueError("Unexpected national case binding")

    async def transfer(tool, arguments):
        if arguments.get("artifact_ref") != ref:
            raise ValueError("Unexpected national artifact")
        if tool == "get_network_model_artifact":
            transport = dict(metadata["transport"], tool="read_network_model_artifact")
            return dict(status="partial", data=dict(metadata, transport=transport))
        if tool != "read_network_model_artifact":
            raise ValueError("Unsupported transport operation")
        response = await invoke("read_national_grid_case", dict(
            artifact=bundle["artifact"], offset=arguments["offset"], length=arguments["length"]))
        if response.get("status") != "ok":
            return response
        chunk = dict(response["data"], artifact_ref=ref)
        chunk["base64"] = chunk.pop("content_base64")
        return dict(response, data=chunk)

    return transfer
