.DEFAULT_GOAL := help

UV ?= uv
SCAN_CONFIG ?= config/scans/epri-http.json
SCAN_STDIO_CONFIG ?= config/scans/epri.json

.PHONY: help scan-data-services scan-data-services-stdio check-data-services

help:
	@printf '%s\n' 'make check-gateway-verification  Run offline release proofs, counterexamples and contract tests'
	@printf '%s\n' 'make check-capstone-suite     Verify isolated Capstone HTTP workflows against sanitized receipts'
	@printf '%s\n' 'make test-akg                 Run isolated AKG wheel and gateway contract tests' 'make evaluate-capstone        Read local integration dictionary through Capstone'
	@printf '%s\n' 'make config-check             Validate fixed instance files offline' 'make config-reload            Apply checked config, preserving saved state' 'make config-release-check RELEASE=/path  Validate a prepared program release' 'make config-deploy RELEASE=/path         Switch program, retaining instance files' 'make offline-check            Run bounded regression; remote sockets forbidden' 'make test-fast                Run fast core, provider, and standalone service tests' 'make test-all                 Run isolated services, providers and the full root pytest suite'
	@printf '%s\n' \
	  'make business-sqlite-validate  Read-only checks on the existing business SQLite copy' \
	  'make three-mcp-validate        Run isolated synthetic three-entry MCP integration' \
	  'make scan-data-services        Synchronize and verify the running HTTP MCP' \
	  'make scan-data-services-stdio  Synchronize and verify an independent stdio MCP' \
	  'make check-data-services       Compare only; do not synchronize discovery' \
	  'make sqlite-status            Show committed rows and remaining snapshot tables' \
	  'make sqlite-build             Build/resume the full local SQLite snapshot' \
	  'make sqlite-build-metadata    Build the independent metadata SQLite snapshot' \
	  'make database-validate       Replay recorded data through SQLite MCP offline' \
	  'make workbench-database       Start synthetic MCP + workbench (18003 / 18789)' \
	  'make workbench-stdio          Synthetic stdio MCP (small fixture)' \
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
SQLITE_SNAPSHOT ?= runtime/sqlite/offline-baseline-20261026
# Build into staging; never overwrite the running baseline.
SQLITE_OUTPUT ?= runtime/sqlite-build/staging
SQLITE_METADATA_OUTPUT ?= runtime/sqlite-build/metadata-staging
SQLITE_RESERVE_GIB ?= 5
DATABASE_VALIDATE_CONFIG ?= config/gateway.database.sqlite.json
DATABASE_VALIDATE_OUTPUT ?= runtime/validation/current-sqlite-baseline

sqlite-build:
	$(UV) run --locked python scripts/build_sqlite_snapshot.py --export "$(SQLITE_EXPORT)" --output "$(SQLITE_OUTPUT)" --reserve-gib "$(SQLITE_RESERVE_GIB)"

sqlite-build-metadata:
	$(UV) run --locked python scripts/build_sqlite_snapshot.py --export "$(SQLITE_EXPORT)" --output "$(SQLITE_METADATA_OUTPUT)" --metadata-only --reserve-gib "$(SQLITE_RESERVE_GIB)"

# Real recorded validation subset; does not claim complete historical coverage.
database-validate:
	$(UV) run --locked python scripts/validate_database_backend.py --sqlite-config "$(DATABASE_VALIDATE_CONFIG)" --output "$(DATABASE_VALIDATE_OUTPUT)"

.PHONY: sqlite-status
sqlite-status:
	$(UV) run --locked python scripts/sqlite_snapshot_status.py --output "$(SQLITE_SNAPSHOT)"

.PHONY: model-selection-preview
MODEL_SELECTION_RULES ?= config/business/model-selection.json
MODEL_SELECTION_REPORT ?= docs/validation/model-selection-2026-10-24/preview.json
model-selection-preview:
	$(UV) run --locked python scripts/audit_model_selection.py --snapshot "$(SQLITE_OUTPUT)" --rules "$(MODEL_SELECTION_RULES)" --output "$(MODEL_SELECTION_REPORT)"

.PHONY: workbench-database network-serve workbench-stdio business-services-validate
WORKBENCH_CONFIG ?= config/gateway.database.dameng.json
WORKBENCH_PORT ?= 18789
MCP_PORT ?= 18003
NETWORK_BIND ?= 0.0.0.0
PUBLIC_HOST ?= 127.0.0.1
SYNTHETIC_PROFILE ?= research
SYNTHETIC_SEED ?= 20261028
workbench-database: network-serve

network-serve:
	.venv/bin/python scripts/serve_offline.py --fixture database --profile medium --port "$(MCP_PORT)" --workbench-port "$(WORKBENCH_PORT)"

workbench-stdio:
	.venv/bin/python scripts/serve_offline.py --fixture database --profile small

business-services-validate:
	$(UV) run --locked python scripts/validate_business_services.py --config "$(WORKBENCH_CONFIG)" --output docs/validation/semantic-exploration-2026-10-25

.PHONY: network-models-validate
network-models-validate:
	$(UV) run --locked --extra models python scripts/validate_network_models.py

.PHONY: model-engines
model-engines:
	$(UV) sync --locked --extra models --extra dameng
	$(UV) sync --locked --project engines/pypsa

.PHONY: development-online development-offline integration-online integration-offline
INTEGRATION_RELEASE ?= runtime/integration/releases/20261027-02
development-online:
	.venv/bin/python scripts/integration_gateway.py --environment development --backend dameng
development-offline:
	.venv/bin/python scripts/serve_offline.py --fixture database --profile medium --port 18003 --workbench-port 18789 --environment local_development
integration-online:
	.venv/bin/python scripts/integration_gateway.py --release "$(INTEGRATION_RELEASE)" --backend dameng
integration-offline:
	.venv/bin/python scripts/serve_offline.py --fixture database --profile medium --port 18001 --workbench-port 18787 --environment local_integration

.PHONY: synthetic-serve
synthetic-serve:
	.venv/bin/python scripts/serve_offline.py --fixture research --research-profile "$(SYNTHETIC_PROFILE)" --seed "$(SYNTHETIC_SEED)" --port 18005 --workbench-port 18791 --environment synthetic_validation

# Confidential-network-only: explicit real-source opt-in; never use for local synthetic work.
.PHONY: internal-network-serve internal-development-online internal-integration-online
internal-network-serve:
	.venv/bin/python scripts/serve_network.py --allow-real-source --config "$(WORKBENCH_CONFIG)" --host "$(NETWORK_BIND)" --port "$(MCP_PORT)" --workbench-port "$(WORKBENCH_PORT)" --public-host "$(PUBLIC_HOST)"
internal-development-online:
	.venv/bin/python scripts/integration_gateway.py --allow-real-source --environment development --backend dameng
internal-integration-online:
	.venv/bin/python scripts/integration_gateway.py --allow-real-source --release "$(INTEGRATION_RELEASE)" --backend dameng


.PHONY: three-mcp-validate
THREE_MCP_PYTHON ?= $(CURDIR)/.venv/bin/python
THREE_MCP_OUTPUT ?= runtime/validation/three-mcp-local/$(shell date +%Y%m%d-%H%M%S)
three-mcp-validate:
	"$(THREE_MCP_PYTHON)" scripts/validate_three_mcp_local.py --output "$(THREE_MCP_OUTPUT)"


.PHONY: business-sqlite-validate
BUSINESS_SQLITE_PYTHON ?= $(CURDIR)/.venv/bin/python
BUSINESS_SQLITE_CONFIG ?= config/gateway.database.sqlite.json
BUSINESS_SQLITE_OUTPUT ?= runtime/validation/business-sqlite-refactor/$(shell date +%Y%m%d-%H%M%S)
business-sqlite-validate:
	"$(BUSINESS_SQLITE_PYTHON)" scripts/validate_business_sqlite_refactor.py --config "$(BUSINESS_SQLITE_CONFIG)" --output "$(BUSINESS_SQLITE_OUTPUT)"

.PHONY: bus-investigation-check
BUS_INVESTIGATION_PYTHON ?= $(CURDIR)/.venv/bin/python
BUS_INVESTIGATION_OUTPUT ?= runtime/validation/bus-investigation/$(shell date +%Y%m%d-%H%M%S)/synthetic-mcp.json
bus-investigation-check:
	"$(BUS_INVESTIGATION_PYTHON)" scripts/validate_bus_investigation.py --output "$(BUS_INVESTIGATION_OUTPUT)"

# Fixed operator-owned JSON; reload uses validated applied checkpoints and preserves state.
INSTANCE_STATE ?= runtime/integration/service
INSTANCE_PYTHON ?= .venv/bin/python
.PHONY: config-init config-check config-reload
config-init:
	$(INSTANCE_PYTHON) scripts/instance_config.py init --state "$(INSTANCE_STATE)"
config-check:
	$(INSTANCE_PYTHON) scripts/instance_config.py check --state "$(INSTANCE_STATE)"
config-reload:
	$(INSTANCE_PYTHON) scripts/instance_config.py reload --state "$(INSTANCE_STATE)"

.PHONY: config-deploy config-release-check
config-release-check:
	@test -n "$(RELEASE)" || (echo 'RELEASE=/absolute/prepared/release is required'; exit 2)
	$(INSTANCE_PYTHON) scripts/instance_config.py check --state "$(INSTANCE_STATE)" --release "$(RELEASE)"
config-deploy:
	@test -n "$(RELEASE)" || (echo 'RELEASE=/absolute/prepared/release is required'; exit 2)
	$(INSTANCE_PYTHON) scripts/instance_config.py reload --state "$(INSTANCE_STATE)" --release "$(RELEASE)"

.PHONY: offline-check test-fast test-all
OFFLINE_REPORT ?= runtime/validation/offline-regression/summary.json
offline-check:
	$(INSTANCE_PYTHON) scripts/validate_offline_regression.py --output "$(OFFLINE_REPORT)"

.PHONY: test-packages test-wheel
test-wheel:
	$(UV) run --locked python scripts/verify_gateway_wheel.py

test-packages:
	$(UV) run --locked python -m pytest -q providers/epri-service-bus/tests
	$(UV) run --locked python -m pytest -q providers/grid-database/tests
	cd services/epri-catalog-mcp && $(UV) run --locked --group test python -m unittest discover -s tests -q
	cd services/epri-query-mcp && $(UV) run --locked --group test python -m unittest discover -s tests -q

ROOT_TEST = PYTHONPATH=examples/table-data-provider/src:tests:. $(UV) run --locked --extra models python -m pytest -p scripts.gateway_test_gate -q

test-fast: test-packages
	$(ROOT_TEST) \
		tests/test_atomic_files.py \
		tests/test_driver_parity.py tests/test_aggregate_cache.py tests/test_dameng_aggregate_cache.py tests/test_object_metrics.py \
		tests/test_credential_guard.py \
		tests/test_cache_operation_locks.py \
		tests/test_sqlite_temporal_index.py \
		tests/test_gateway_contracts.py \
		tests/test_dictionary_ooxml.py \
		tests/test_workbench_remote_catalog.py \
		tests/test_aggregate_management.py \
		tests/test_registered_catalog.py \
		tests/test_release_resources.py \
		tests/test_tool_profiles.py \
		tests/test_provider_catalog_visibility.py \
		tests/test_platform_diagnostics_contract.py \
		tests/test_measurement_discovery.py \
		tests/test_reviewed_defects.py \
		tests/test_bus_discovery_policy.py \
		tests/test_container_package.py \
		tests/test_p2_architecture.py \
		tests/test_derived_trial.py \
		tests/test_dynamic_slice.py \
		tests/test_national*.py tests/test_semantic_slice_v2.py tests/test_slice_*.py \
		tests/test_dictionary_batch_regression.py tests/test_progressive_discovery.py \
		tests/test_investigation*.py tests/test_instance_identity.py tests/test_table_digest.py \
		tests/test_debug_source_sync.py tests/test_platform_execution.py tests/test_controlled_read.py tests/test_series_analysis.py tests/test_series_months.py tests/test_series_tools.py tests/test_series_business.py tests/test_series_concurrency.py tests/test_agent_benchmark.py tests/test_monitor.py tests/test_publication_transaction.py tests/test_reconciliation_scope.py

test-all: test-packages test-wheel
	$(UV) sync --locked --inexact --project engines/pypsa --python "$(CURDIR)/.venv/bin/python"
	$(ROOT_TEST) tests

# Optional sibling projects. Neither is required for installation or test-all.
AKG ?= ../application-knowledge-gateway
CAPSTONE_SRC ?= ../capstone/packages/capstone-agent/src
.PHONY: test-akg evaluate-capstone
test-akg:
	$(MAKE) -C "$(AKG)" integration GATEWAY="$(CURDIR)" CAPSTONE_SRC="$(if $(wildcard $(CAPSTONE_SRC)/capstone_agent/data_gateway_mcp.py),$(abspath $(CAPSTONE_SRC)),)"

.PHONY: capstone-field-check
capstone-field-check:
	@$(INSTANCE_PYTHON) -m scripts.build_capstone_field_check

.PHONY: check-capstone-suite check-capstone-navigation
check-capstone-suite:
	@$(INSTANCE_PYTHON) -m scripts.check_capstone_suite --capstone-src "$(abspath $(CAPSTONE_SRC))"

check-capstone-navigation:
	PYTHONPATH="$(abspath $(CAPSTONE_SRC)):$(CURDIR)/services/epri-query-mcp/src" $(INSTANCE_PYTHON) -m scripts.check_capstone_navigation

evaluate-capstone:
	PYTHONPATH="$(abspath $(CAPSTONE_SRC))" $(INSTANCE_PYTHON) scripts/evaluate_capstone_gateway.py

.PHONY: test-akg-reads
test-akg-reads:
	@$(INSTANCE_PYTHON) scripts/validate_akg_reads.py --akg "$(AKG)"

.PHONY: check-p07-integration
check-p07-integration:
	$(MAKE) test-akg-reads
	$(MAKE) test-akg
	$(MAKE) evaluate-capstone
	$(MAKE) offline-check

.PHONY: test-bus-access release-bus-access
test-bus-access:
	$(UV) run --locked python -m pytest -q tests/test_bus_access_p10_contract.py tests/test_bus_access_p10_governance.py tests/test_bus_access_gateway_integration.py

release-bus-access:
	$(INSTANCE_PYTHON) scripts/build_bus_access_release.py --verify-isolated


# Model-in-the-loop checks are explicit. The fast suite verifies scoring without inference.
AGENT_RUN := $(or $(AGENT_RUN),runtime/validation/agent-$(shell date +%Y%m%d-%H%M%S))
AGENT_SEED ?= 8
.PHONY: agent-series-eval agent-dictionary-eval
agent-series-eval:
	$(INSTANCE_PYTHON) -m scripts.benchmark_series_agent --output "$(AGENT_RUN)/series" --seed $(AGENT_SEED)
	$(INSTANCE_PYTHON) -m scripts.agent_benchmark_report "$(AGENT_RUN)/series" --series-seed $(AGENT_SEED) --output "$(AGENT_RUN)/series-summary.json" --require-pass

agent-dictionary-eval:
	$(INSTANCE_PYTHON) -m scripts.benchmark_dictionary_agent --output "$(AGENT_RUN)/dictionary"
	$(INSTANCE_PYTHON) -m scripts.agent_benchmark_report "$(AGENT_RUN)/dictionary" --output "$(AGENT_RUN)/dictionary-summary.json" --require-pass

CAPSTONE_KERNEL_SRC ?= $(CAPSTONE_SRC)/../../capability-agent-kernel/src
.PHONY: check-capstone-offline-atlas
check-capstone-offline-atlas:
	@PYTHONPATH="$(abspath $(CAPSTONE_SRC)):$(abspath $(CAPSTONE_KERNEL_SRC))" $(INSTANCE_PYTHON) -m scripts.check_capstone_offline_atlas

.PHONY: check-gateway-verification check-gateway-release
check-gateway-verification check-gateway-release:
	PYTHONPATH=src:providers/epri-national-dispatch-bus/src:providers/grid-database/src .venv/bin/python tools/gateway_verification/check.py $(if $(filter check-gateway-release,$@),--gateway-only)
	.venv/bin/python -m pytest -q tests/test_gateway.py tests/test_companion_discovery.py tests/test_bus_usage_contracts.py tests/test_grid_database_p0_adaptation.py tests/test_grid_database_p1_p2_adaptation.py
	.venv/bin/python -m pytest -q tests/test_national_navigation_policy.py tests/test_national_business_navigation.py tests/test_national_atlas_navigation.py tests/test_national_atlas_groups.py tests/test_national_metric_defaults.py tests/test_national_offline_snapshot.py tests/test_progressive_knowledge_contracts.py tests/test_integration_release.py tests/test_container_package.py tests/test_gateway_verification_gate.py
	.venv/bin/python -m pytest -q tests/test_national_access_guard.py tests/test_national_daily_features.py tests/test_national_monthly_features.py tests/test_national_station_policy.py tests/test_national_job_transitions.py tests/test_national_delivery_runs.py tests/test_national_measurements.py tests/test_national_agent_guidance.py tests/test_national_bus_query_engine.py tests/test_national_bus_provider.py
	.venv/bin/python -m pytest -q tests/test_publication_transaction.py tests/test_instance_config.py tests/test_contract_publication.py tests/test_toolset_management.py tests/test_publication_and_upstream_session.py
