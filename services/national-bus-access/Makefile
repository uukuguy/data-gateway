PYTHON ?= ../../.venv/bin/python
OUTPUT ?= ../../runtime/releases/bus-access-p10-v0.2.0

.PHONY: test release verify-isolated
test:
	cd ../.. && $(abspath $(PYTHON)) -m pytest -q tests/test_bus_access_p10_contract.py tests/test_bus_access_p10_governance.py

release:
	cd ../.. && $(abspath $(PYTHON)) scripts/build_bus_access_release.py --output "$(abspath $(OUTPUT))"

verify-isolated:
	cd ../.. && $(abspath $(PYTHON)) scripts/build_bus_access_release.py --output "$(abspath $(OUTPUT))" --verify-isolated
