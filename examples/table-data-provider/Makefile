# 启动本数据方的 MCP 服务。默认监听 http://127.0.0.1:18009/mcp
HERE := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
ROOT := $(abspath $(HERE)/../..)
PYTHON ?= $(ROOT)/.venv/bin/python
export PYTHONPATH := $(HERE)/src:$(ROOT)/src

CONFIG ?= $(ROOT)/runtime/contract-lab/provider/native.json
HOST ?= 127.0.0.1
PORT ?= 18009

.PHONY: mcp
mcp:
	$(PYTHON) -m table_data_provider.server --config $(CONFIG) --host $(HOST) --port $(PORT)
