.DEFAULT_GOAL := help
HERE := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
ROOT := $(abspath $(HERE)/../..)
UV ?= uv
UV_FLAGS ?=
PYTHON ?= $(ROOT)/.venv/bin/python
export PYTHONPATH := $(HERE)/src:$(ROOT)/providers/grid-database/src:$(ROOT)/src

.PHONY: help install test check build investigation-check
help:
	@printf '%s\n' 'install     Install the gateway host with this bundled provider' 'test/check  Run provider and gateway compatibility tests offline' 'build       Build gateway wheel/sdist including this plugin' 'investigation-check  Run synthetic MCP investigation acceptance' 'No standalone run: this provider is loaded by the gateway.' 'Overrides: UV_FLAGS=--offline, PYTHON=/absolute/path/python'
install:
	cd "$(ROOT)" && $(UV) sync $(UV_FLAGS) --locked
test:
	cd "$(ROOT)" && "$(PYTHON)" -m unittest discover -s "$(HERE)/tests" -v
	cd "$(ROOT)" && "$(PYTHON)" -m unittest discover -s tests -p 'test_measurement*.py' -v
	cd "$(ROOT)" && "$(PYTHON)" -m unittest discover -s tests -p 'test_bus_*.py' -v
	cd "$(ROOT)" && "$(PYTHON)" -m unittest discover -s tests -p test_provider_catalog_visibility.py -v
	cd "$(ROOT)" && "$(PYTHON)" -m unittest discover -s tests -p test_provider_lifecycle.py -v
	cd "$(ROOT)" && "$(PYTHON)" -m unittest discover -s tests -p test_provider_readiness.py -v
	cd "$(ROOT)" && "$(PYTHON)" -m unittest discover -s tests -p test_service_manifest.py -v
	cd "$(ROOT)" && "$(PYTHON)" -m unittest discover -s tests -p test_service_scan.py -v
	cd "$(ROOT)" && "$(PYTHON)" -m unittest discover -s tests -p test_service_bus_coexistence.py -v
	cd "$(ROOT)" && "$(PYTHON)" -m unittest discover -s tests -p test_default_contract_installation.py -v
	cd "$(ROOT)" && "$(PYTHON)" -m unittest discover -s tests -p test_source_metadata.py -v
	cd "$(ROOT)" && "$(PYTHON)" -m unittest discover -s tests -p test_metadata.py -v
check: test
build:
	cd "$(ROOT)" && $(UV) build $(UV_FLAGS)

INVESTIGATION_OUTPUT ?= $(ROOT)/runtime/validation/bus-investigation/$(shell date +%Y%m%d-%H%M%S)/synthetic-mcp.json
investigation-check:
	cd "$(ROOT)" && "$(PYTHON)" scripts/validate_bus_investigation.py --output "$(INVESTIGATION_OUTPUT)"
