# 启动本数据方的 MCP 服务。默认监听 http://127.0.0.1:18009/mcp
# 只依赖本目录。仓库里若有 .venv 就用它，单独拷走后用 python3。
# 研发机没有外网，也没有 Python 3。在能联网的机器上 make deploy。
HERE := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
ROOT := $(abspath $(HERE)/../..)
DEFAULT_PYTHON := $(ROOT)/.venv/bin/python
PYTHON ?= $(shell if test -x "$(HERE)/.venv/bin/python"; then printf '%s' "$(HERE)/.venv/bin/python"; elif test -x "$(DEFAULT_PYTHON)"; then printf '%s' "$(DEFAULT_PYTHON)"; else printf '%s' python3; fi)
export PYTHONPATH := $(HERE)/src

UV ?= uv
UV_FLAGS ?=

CONFIG ?= $(HERE)/provider.json
SAMPLE ?= $(HERE)/sample.sqlite
HOST ?= 127.0.0.1
PORT ?= 18009

IMAGE ?= table-data-provider:1.1.0-amd64
PLATFORM ?= linux/amd64
SSH ?= root@192.168.72.63
SSH_OPTS ?= -o BatchMode=yes -o ConnectTimeout=8
CONTAINER ?= table-data-provider
REMOTE_DIR ?= /opt/table-data-provider
NETWORK ?= data-gateway-rd_default
PUBLISH ?= 127.0.0.1:$(PORT):$(PORT)
REMOTE_DATA ?=

define REMOTE_UP
set -eu
umask 077
mkdir -p "$$REMOTE_DIR"
env_file="$$REMOTE_DIR/provider.env"
if [ ! -s "$$env_file" ]; then
  printf "TABLE_PROVIDER_TOKEN=%s\n" "$$(openssl rand -hex 32)" > "$$env_file"
fi
chmod 600 "$$env_file"
if [ -n "$$REMOTE_DATA" ] && [ ! -f "$$REMOTE_DATA" ]; then
  printf "sqlite 文件不存在: %s\n" "$$REMOTE_DATA" >&2
  exit 1
fi
docker rm -f "$$CONTAINER" >/dev/null 2>&1 || true
set -- docker run -d --name "$$CONTAINER" --restart unless-stopped --network "$$NETWORK" -p "$$PUBLISH" --env-file "$$env_file"
if [ -n "$$REMOTE_DATA" ]; then
  set -- "$$@" -v "$$REMOTE_DATA:/opt/table-data-provider/sample.sqlite:ro"
fi
set -- "$$@" "$$IMAGE"
"$$@"
endef

define REMOTE_STATUS
set -eu
ok=0
i=0
while [ "$$i" -lt 20 ]; do
  if curl -fsS --max-time 2 "http://127.0.0.1:$$PORT/health" 2>/dev/null; then
    printf "\n"
    ok=1
    break
  fi
  i=$$((i + 1))
  sleep 1
done
[ "$$ok" -eq 1 ]
code=$$(curl -sS -o /dev/null -w "%{http_code}" --max-time 3 \
  -X POST "http://127.0.0.1:$$PORT/mcp" \
  -H "content-type: application/json" \
  -H "accept: application/json, text/event-stream" \
  -d "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\"}")
printf "mcp_without_token:%s\n" "$$code"
[ "$$code" = 401 ]
docker ps --filter "name=^/$$CONTAINER\$$" --format "{{.Names}} {{.Image}} {{.Status}} {{.Ports}}"
stat -c "%a %n" "$$REMOTE_DIR/provider.env"
endef

.DEFAULT_GOAL := help
.PHONY: help install test check build run mcp image load up deploy status

help:
	@printf '%s\n' \
		'install  安装本项目依赖到项目 .venv' \
		'test     运行仓库内合成集成测试（需要网关测试环境）' \
		'build    构建 wheel 和源码包' \
		'run/mcp  本机启动 MCP，默认 http://127.0.0.1:$(PORT)/mcp' \
		'image    打包 $(PLATFORM) 镜像 $(IMAGE)' \
		'load     把本机镜像载入研发机，研发机不拉取' \
		'up       在研发机启动容器；已有令牌文件不覆盖' \
		'deploy   打包、载入、启动、检查' \
		'status   在研发机上检查健康、未授权访问和容器' \
		'' \
		'默认 SSH=$(SSH)  NETWORK=$(NETWORK)  端口 $(PUBLISH)' \
		'换 sqlite：make up REMOTE_DATA=/opt/table-data-provider/data.sqlite' \
		'换机器：make deploy SSH=root@机器'

image:
	docker build --platform $(PLATFORM) -t $(IMAGE) $(HERE)

load:
	docker save '$(IMAGE)' | ssh $(SSH_OPTS) '$(SSH)' 'docker load'

up:
	printf '%s\n' '$(REMOTE_UP)' | ssh $(SSH_OPTS) '$(SSH)' "IMAGE='$(IMAGE)' CONTAINER='$(CONTAINER)' REMOTE_DIR='$(REMOTE_DIR)' PUBLISH='$(PUBLISH)' NETWORK='$(NETWORK)' REMOTE_DATA='$(REMOTE_DATA)' bash -s"

deploy: image
	@$(MAKE) --no-print-directory load
	@$(MAKE) --no-print-directory up
	@$(MAKE) --no-print-directory status

status:
	printf '%s\n' '$(REMOTE_STATUS)' | ssh $(SSH_OPTS) '$(SSH)' "CONTAINER='$(CONTAINER)' REMOTE_DIR='$(REMOTE_DIR)' PORT='$(PORT)' bash -s"

mcp: $(SAMPLE)
	$(PYTHON) -m table_data_provider.server --config $(CONFIG) --host $(HOST) --port $(PORT)

$(SAMPLE):
	$(PYTHON) -c 'import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute("CREATE TABLE SYN_GRID(ID TEXT PRIMARY KEY, NAME TEXT)"); c.execute("INSERT INTO SYN_GRID VALUES (?,?)", ("SYN-1","\u5408\u6210\u7535\u7f51")); c.execute("CREATE TABLE SYN_LOAD(GRID_ID TEXT, NAME TEXT)"); c.execute("INSERT INTO SYN_LOAD VALUES (?,?)", ("SYN-1","\u8d1f\u8377\u7532")); c.commit()' "$(SAMPLE)"

# Integration tests belong to the gateway repository; standalone usage does not need it.
install:
	cd "$(HERE)" && $(UV) sync $(UV_FLAGS)

test:
	@test -f "$(ROOT)/tests/test_independent_table_provider.py" || { printf '%s\n' 'This integration test requires the gateway repository.' >&2; exit 2; }
	cd "$(ROOT)" && PYTHONPATH="$(HERE)/src:$(ROOT)/src" "$(PYTHON)" -m unittest discover -s tests -p test_independent_table_provider.py -v

check: test

build:
	cd "$(HERE)" && $(UV) build $(UV_FLAGS)

run: mcp
