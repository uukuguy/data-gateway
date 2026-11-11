.DEFAULT_GOAL := help
HERE := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
ROOT := $(abspath $(HERE)/../..)
UV ?= uv
UV_FLAGS ?=
PYTHON ?= $(ROOT)/.venv/bin/python
export PYTHONPATH := $(HERE)/src:$(ROOT)/providers/epri-service-bus/src:$(ROOT)/src
PATTERNS := test_database_*.py test_exploration_query.py test_readonly_sql.py test_aggregate_cache.py test_dameng_aggregate_cache.py test_argument_rejection.py test_business_objects.py test_semantic_exploration.py test_region*.py test_weather_services.py test_outage_summary.py test_resource_services.py test_object_metrics.py test_metric_alignment.py test_coverage_report.py test_coverage_index.py test_metric_availability.py test_network_connectivity.py test_source_semantics.py test_default_contract_installation.py

.PHONY: help install test check build
help:
	@printf '%s\n' 'install     Install the gateway host with bundled providers' 'test/check  Run synthetic database and compatibility tests offline' 'build       Build gateway wheel/sdist including this plugin' 'No standalone run: the gateway hosts this provider.' 'Overrides: UV_FLAGS=--offline, PYTHON=/absolute/path/python'
install:
	cd "$(ROOT)" && $(UV) sync $(UV_FLAGS) --locked
test:
	cd "$(ROOT)" && "$(PYTHON)" -m unittest discover -s "$(HERE)/tests" -v
	@cd "$(ROOT)" && for pattern in $(PATTERNS); do "$(PYTHON)" -m unittest discover -s tests -p "$$pattern" -v || exit $$?; done
check: test
build:
	cd "$(ROOT)" && $(UV) build $(UV_FLAGS)
