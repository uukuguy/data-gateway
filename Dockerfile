ARG PYTHON_IMAGE=ghcr.io/astral-sh/uv:0.10.7-python3.12-trixie-slim@sha256:45ac4870f74e4820da9609dc797d91caf336f8a236974784c9c59d5b40080317
FROM ${PYTHON_IMAGE} AS build
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1
WORKDIR /opt/data-gateway
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --extra dameng --extra models --no-dev --no-install-project
COPY engines/pypsa/pyproject.toml engines/pypsa/uv.lock ./engines/pypsa/
RUN uv sync --locked --project engines/pypsa --no-dev
COPY src ./src
COPY providers/epri-service-bus/src ./providers/epri-service-bus/src
COPY providers/grid-database/src ./providers/grid-database/src
COPY providers/epri-national-dispatch-bus/src ./providers/epri-national-dispatch-bus/src
COPY providers/epri-national-dispatch-bus/contracts ./providers/epri-national-dispatch-bus/contracts
RUN uv sync --locked --extra dameng --extra models --no-dev --no-editable
RUN .venv/bin/python -I -m data_gateway.release_check
RUN --mount=type=bind,target=/build-context \
    if [ -f /build-context/release.json ]; then cp /build-context/release.json ./release.json; \
    else printf '{}\n' > ./release.json; fi; \
    if [ -f /build-context/debug-source-v1.zip ]; then cp /build-context/debug-source-v1.zip ./debug-source-v1.zip; \
    else touch ./debug-source-v1.zip; fi

FROM ${PYTHON_IMAGE} AS runtime
ARG BUILD_FINGERPRINT=unrecorded
ARG RELEASE_VERSION=development
LABEL io.data-gateway.source-fingerprint=$BUILD_FINGERPRINT org.opencontainers.image.version=$RELEASE_VERSION
ENV PATH="/opt/data-gateway/.venv/bin:$PATH" \
    DATA_GATEWAY_ENGINE_SOURCE_ROOT=/opt/data-gateway/src \
    DATA_GATEWAY_PYPSA_PYTHON=/opt/data-gateway/engines/pypsa/.venv/bin/python \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    LD_LIBRARY_PATH=/opt/data-gateway/.venv/lib/python3.12/site-packages/dmssl \
    DATA_GATEWAY_CONFIG=/etc/data-gateway/gateway.json \
    DATA_GATEWAY_SCAN_CONFIG=/etc/data-gateway/scan.json \
    DATA_GATEWAY_STATE_DIR=/var/lib/data-gateway \
    DATA_GATEWAY_MCP_URL=http://gateway:8000/mcp
WORKDIR /opt/data-gateway
RUN groupadd --gid 10001 gateway && useradd --uid 10001 --gid gateway --no-create-home gateway \
    && mkdir -p /var/lib/data-gateway /etc/data-gateway \
    && chown gateway:gateway /var/lib/data-gateway
COPY --from=build /opt/data-gateway/.venv ./.venv
COPY --from=build /opt/data-gateway/release.json ./release.json
COPY --from=build /opt/data-gateway/debug-source-v1.zip ./debug-source-v1.zip
COPY --from=build /opt/data-gateway/src ./src
COPY --from=build /opt/data-gateway/providers ./providers
COPY --from=build /opt/data-gateway/engines/pypsa/.venv ./engines/pypsa/.venv
COPY config/task-presets ./config/task-presets
COPY config/business /etc/data-gateway/business
COPY deploy/config /etc/data-gateway
USER 10001:10001
EXPOSE 8000 8787
VOLUME ["/var/lib/data-gateway"]
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=2)"]
ENTRYPOINT ["python", "-m", "data_gateway.container_cli"]
CMD ["gateway"]
