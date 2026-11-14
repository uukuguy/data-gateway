# Standalone project: no gateway environment or shared Makefile required.
.DEFAULT_GOAL := help
HERE := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
UV ?= uv
UV_FLAGS ?=
PYTHON ?= $(HERE)/.venv/bin/python
CONFIG ?=
HOST ?= 127.0.0.1
PORT ?= 18021
IMAGE ?= epri-catalog-mcp:0.1.2
PLATFORM ?= linux/amd64
export PYTHONPATH := $(HERE)/src

.PHONY: help install install-dameng test check build run mcp image
help:
	@printf '%s\n' \
	  'install         Install locked runtime and test dependencies' \
	  'install-dameng  Also install the platform-specific Dameng driver' \
	  'test / check    Run local synthetic tests; no intranet required' \
	  'build           Build wheel and source distribution in dist/' \
	  'run / mcp       Start MCP: make run CONFIG=/absolute/path/config.json' \
	  'image           Build container image (may download dependencies)' \
	  'Offline cache: make install UV_FLAGS=--offline' \
	  'Overrides: PYTHON, CONFIG, HOST, PORT, IMAGE, PLATFORM'

install:
	cd "$(HERE)" && $(UV) sync $(UV_FLAGS) --locked --group test

install-dameng:
	cd "$(HERE)" && $(UV) sync $(UV_FLAGS) --locked --group test --extra dameng

test:
	cd "$(HERE)" && "$(PYTHON)" -m unittest discover -s tests -v

check: test

build:
	cd "$(HERE)" && $(UV) build $(UV_FLAGS)

run:
	@test -n "$(CONFIG)" || { printf '%s\n' 'CONFIG is required; use an explicit service configuration.' >&2; exit 2; }
	@test -f "$(CONFIG)" || { printf '%s\n' 'CONFIG file does not exist.' >&2; exit 2; }
	"$(PYTHON)" -m epri_catalog.server --config "$(CONFIG)" --host "$(HOST)" --port "$(PORT)"

mcp: run

image:
	docker build --platform "$(PLATFORM)" -t "$(IMAGE)" "$(HERE)"
