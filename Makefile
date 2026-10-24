.DEFAULT_GOAL := help

UV ?= uv
SCAN_CONFIG ?= config/scans/epri-http.json
SCAN_STDIO_CONFIG ?= config/scans/epri.json

.PHONY: help scan-data-services scan-data-services-stdio check-data-services

help:
	@printf '%s\n' \
	  'make scan-data-services        Synchronize and verify the running HTTP MCP' \
	  'make scan-data-services-stdio  Synchronize and verify an independent stdio MCP' \
	  'make check-data-services       Compare only; do not synchronize discovery' \
	  'make sqlite-status            Show committed rows and remaining snapshot tables' \
	  'make sqlite-build             Build/resume the full local SQLite snapshot' \
	  'make sqlite-build-metadata    Build the independent metadata SQLite snapshot' \
	  'make database-validate       Replay recorded data through SQLite MCP offline' \
	  'make workbench-database       Start network HTTP MCP + workbench (18001 / 18787)' \
	  'make workbench-stdio          Development only: stdio workbench on localhost:18789' \
	  'make business-services-validate Validate full SQLite business and exploration tools' \
	  'make container-package        Build amd64/arm64 offline deployment bundle' \
	  'make container-up             Start container gateway (deploy/.env required)' \
	  'make container-scan           Synchronize discovery in the container deployment' \
	  'make container-workbench      Start optional workbench' \
	  'make container-down           Stop containers, retaining state volume' \
	  'Override config: make scan-data-services SCAN_CONFIG=path/to/scan.json'

# Publish scanned service facts and refresh configured metadata, then verify.
# Unsupported methods still fail; the scanner does not generate adapter code.
scan-data-services:
	$(UV) run --locked python scripts/scan_data_services.py --config "$(SCAN_CONFIG)"

scan-data-services-stdio:
	$(UV) run --locked python scripts/scan_data_services.py --config "$(SCAN_STDIO_CONFIG)"

check-data-services:
	$(UV) run --locked python scripts/scan_data_services.py --config "$(SCAN_CONFIG)" --check-only


.PHONY: container-package container-up container-scan container-workbench container-down
CONTAINER_COMPOSE ?= deploy/compose.yaml
CONTAINER_ENV ?= $(dir $(CONTAINER_COMPOSE)).env

container-package:
	$(UV) run --locked python scripts/build_container_package.py

container-up:
	docker compose --env-file "$(CONTAINER_ENV)" -f "$(CONTAINER_COMPOSE)" up -d gateway

container-scan:
	docker compose --env-file "$(CONTAINER_ENV)" -f "$(CONTAINER_COMPOSE)" run --rm scan

container-workbench:
	docker compose --env-file "$(CONTAINER_ENV)" -f "$(CONTAINER_COMPOSE)" --profile workbench up -d workbench

container-down:
	docker compose --env-file "$(CONTAINER_ENV)" -f "$(CONTAINER_COMPOSE)" down


.PHONY: dameng-check
DAMENG_CONFIG ?= runtime/dameng/connection.json

dameng-check:
	$(UV) run --locked --extra dameng python scripts/verify_dameng_client.py --config "$(DAMENG_CONFIG)"


.PHONY: sqlite-build sqlite-build-metadata database-validate
SQLITE_EXPORT ?= runtime/exports/dameng-20261023
SQLITE_OUTPUT ?= runtime/sqlite/full-20261024
SQLITE_METADATA_OUTPUT ?= runtime/sqlite/metadata-20261024
SQLITE_RESERVE_GIB ?= 5
DATABASE_VALIDATE_CONFIG ?= runtime/validation/database-backend-20261024/gateway.sqlite.json
DATABASE_VALIDATE_OUTPUT ?= docs/validation/database-backend-2026-10-24/offline-replay

sqlite-build:
	$(UV) run --locked python scripts/build_sqlite_snapshot.py --export "$(SQLITE_EXPORT)" --output "$(SQLITE_OUTPUT)" --reserve-gib "$(SQLITE_RESERVE_GIB)"

sqlite-build-metadata:
	$(UV) run --locked python scripts/build_sqlite_snapshot.py --export "$(SQLITE_EXPORT)" --output "$(SQLITE_METADATA_OUTPUT)" --metadata-only --reserve-gib "$(SQLITE_RESERVE_GIB)"

# Real recorded validation subset; does not claim complete historical coverage.
database-validate:
	$(UV) run --locked python scripts/validate_database_backend.py --sqlite-config "$(DATABASE_VALIDATE_CONFIG)" --output "$(DATABASE_VALIDATE_OUTPUT)"

.PHONY: sqlite-status
sqlite-status:
	$(UV) run --locked python scripts/sqlite_snapshot_status.py --output "$(SQLITE_OUTPUT)"

.PHONY: model-selection-preview
MODEL_SELECTION_RULES ?= config/business/model-selection.json
MODEL_SELECTION_REPORT ?= docs/validation/model-selection-2026-10-24/preview.json
model-selection-preview:
	$(UV) run --locked python scripts/audit_model_selection.py --snapshot "$(SQLITE_OUTPUT)" --rules "$(MODEL_SELECTION_RULES)" --output "$(MODEL_SELECTION_REPORT)"

.PHONY: workbench-database network-serve workbench-stdio business-services-validate
WORKBENCH_CONFIG ?= config/gateway.database.sqlite.json
WORKBENCH_PORT ?= 18787
MCP_PORT ?= 18001
NETWORK_BIND ?= 0.0.0.0
PUBLIC_HOST ?=
workbench-database: network-serve

network-serve:
	$(UV) run --locked python scripts/serve_network.py --config "$(WORKBENCH_CONFIG)" --host "$(NETWORK_BIND)" --port "$(MCP_PORT)" --workbench-port "$(WORKBENCH_PORT)" --public-host "$(PUBLIC_HOST)"

workbench-stdio:
	$(UV) run --locked python -m data_gateway.client --gateway-config "$(WORKBENCH_CONFIG)" serve --stdio --host 127.0.0.1 --port 18789 --runs-dir runtime/workbench-dev/runs --presets-dir runtime/workbench-dev/presets

business-services-validate:
	$(UV) run --locked python scripts/validate_business_services.py --config "$(WORKBENCH_CONFIG)" --output docs/validation/semantic-exploration-2026-10-25
