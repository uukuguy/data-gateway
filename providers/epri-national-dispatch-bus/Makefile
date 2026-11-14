PYTHON ?= ../../.venv/bin/python
NATIONAL_JAVAC ?= javac
BRIDGE_OUTPUT ?= ../../runtime/validation/national-bus-engine/java

.PHONY: test validate bridge
test:
	cd ../.. && $(abspath $(PYTHON)) -m unittest discover -s tests -p 'test_national*.py' -v

validate:
	cd ../.. && $(abspath $(PYTHON)) scripts/validate_national_bus_engine.py

bridge:
	mkdir -p $(BRIDGE_OUTPUT)
	$(NATIONAL_JAVAC) --release 8 -encoding UTF-8 -d $(BRIDGE_OUTPUT) java/NationalBusReadBridge.java
