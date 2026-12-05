# 设计与代码评审及修复交接文档

> 日期：2026-11-30  
> 基线：`main` (`8c869f7`) + P07 工作树增量 + 本次评审 P0/P1/P2 修复改动  
> 说明：本文记录本次对 `data-gateway` 全仓设计与代码实现的评审结论、三阶段已落地修复、实测验证结果及待推进事项；原 P07 Capstone 联调交接仍保留在 [RESUME-NEXT-SESSION.md](RESUME-NEXT-SESSION.md)。

---

## 一、交接概览

本次评审覆盖核心主机（`src/data_gateway/`，约 2.0 万行）、三大提供方（`providers/grid-database`、`providers/epri-service-bus`、`providers/epri-national-dispatch-bus`，约 1.59 万行）、独立微服务（`services/epri-catalog-mcp`、`services/epri-query-mcp`，约 3,300 行）、测试体系（约 2.12 万行）及构建部署配置（`Dockerfile`、`deploy/`、`Makefile`、`config/`）。

已按分阶段计划完整落地 **P0（安全止血与高危缺陷）→ P1（并发安全、驱动一致性、缓存锁优化与回归测试基线恢复）→ P2（架构拆分、性能优化、安全响应头与文档同步）**。当前所有改动保留在工作树中（**尚未执行 `git commit`**，且与原本已存在于工作树中的 P07 切片/诊断增量共存，提交前建议按主题拆分）。

---

## 二、设计及代码评审核心结论

### 1. 值得保留的架构亮点
- **语义与可信证据契约**：统一 `status(ok/partial/unavailable/error) / data / gaps / provenance / calculation` 封套（[contracts.py](../../src/data_gateway/contracts.py)），显式隔离工具发布、源端连通与数据覆盖，拒绝缺测补零、拒绝未确认单位猜测，并在 `agent_runner.py` 阻断未授权的合成样本暴露。
- **只读查询纵深防御**：SQLite 原生查询（[readonly_query.py](../../src/data_gateway/readonly_query.py)）综合运用 `mode=ro`、`PRAGMA query_only=ON`、`set_authorizer` 表列白名单、`SQLITE_LIMIT_*`、进度中断超时与 `EXPLAIN QUERY PLAN`；生产服务总线查询（[bus_query.py](../../providers/epri-service-bus/src/epri_service_bus/bus_query.py)）基于 `sqlglot` AST 做白名单函数与大表扫描预算守卫。
- **依赖与请求代际隔离**：`pandapower` 与 `pypsa` 经由独立环境与子进程隔离执行（[model_engines.py](../../src/data_gateway/model_engines.py)）；请求级 `ContextVar` 绑定捕获（[instance_data_sources.py](../../src/data_gateway/instance_data_sources.py)）保证单次工具调用不因后台绑定切换而漂移；`MCPSessionPool` 通过 `call.sent` 避免断连后对非幂等请求盲重放。
- **容器发布安全基线**：[Dockerfile](../../Dockerfile) 锁定基础镜像 SHA256 digest、非 root UID `10001` 运行、构建期内置 `release_check` 门禁；[deploy/compose.yaml](../../deploy/compose.yaml) 配置 `no-new-privileges:true` 与 `cap_drop: ALL`。

### 2. 评审发现与处置总表

| 编号 | 级别 | 问题摘要 | 当前状态 | 关联文件 / 产物 |
|---|---|---|---|---|
| F-01 | **Critical** | 工作台默认放行远程管理、代理注入管理令牌，且 `POST /api/database-bindings` 无远程校验 | **已修复 (P0.1)** | [task_ui.py](../../src/data_gateway/task_ui.py), [compose.yaml](../../deploy/compose.yaml), [deploy/.env.example](../../deploy/.env.example) |
| F-02 | **Critical** | `headers_env` 未限制环境变量名，可外泄宿主/控制面密钥并配合链路本地 SSRF | **已修复 (P0.2)** | [connection_secrets.py](../../src/data_gateway/connection_secrets.py), [toolset_import.py](../../src/data_gateway/toolset_import.py), [toolset_transports.py](../../src/data_gateway/toolset_transports.py), [contracts.py](../../src/data_gateway/contracts.py) |
| F-03 | **High** | 三份 `drivers.py` 复制漂移导致主网关达梦缺失 `SET TRANSACTION READ ONLY`；Linux `dmPython` 缺语句超时与连接池 | **部分修复 (P0.3/P1.2)** | [grid_database drivers.py](../../providers/grid-database/src/grid_database/database/drivers.py), [epri-catalog drivers.py](../../services/epri-catalog-mcp/src/epri_catalog/database/drivers.py), [epri-query drivers.py](../../services/epri-query-mcp/src/epri_query/database/drivers.py)（只读事务、白名单、时区与凭据缓存已修复；连接池与 Linux 语句超时待推进） |
| F-04 | **High** | `GatewayContracts.guidance` 允许源记录 `data.next_action` 穿透提升任意查询/SQL 工具 | **已修复 (P0.4)** | [gateway_contracts.py](../../src/data_gateway/gateway_contracts.py) |
| F-05 | **High** | `ResultCache._store(entries=0)` 触发无限循环；`effective_now()` 与 `time.time()` 混用；全操作持写锁 | **已修复 (P0.5/P1.3)** | [cache.py](../../src/data_gateway/cache.py) |
| F-06 | **High** | `connection_secrets` / `BindingStore` / `ToolsetManagement` 存在并发写盘竞态与 `0644 -> 0600` 权限窗口；`allowed_tables` 静默丢弃 | **已修复 (P0.6/P1.1)** | [atomic_files.py](../../src/data_gateway/atomic_files.py), [connection_secrets.py](../../src/data_gateway/connection_secrets.py), [binding.py](../../providers/grid-database/src/grid_database/binding.py), [toolset_management.py](../../src/data_gateway/toolset_management.py), [bus_query.py](../../providers/epri-service-bus/src/epri_service_bus/bus_query.py) |
| F-07 | **Medium** | `server.py` 膨胀至 2,167 行；44 个重导出 shim 残留；跨模块私有属性 monkey-patch | **部分修复 (P2.1/P2.3)** | [server.py](../../src/data_gateway/server.py), [slice_tools.py](../../src/data_gateway/slice_tools.py), [admin_routes.py](../../src/data_gateway/admin_routes.py), [http_middleware.py](../../src/data_gateway/http_middleware.py), [instance_context.py](../../src/data_gateway/instance_context.py)（44 个 shim 及 `slice_tools.py` 内部细分待后续推进） |
| F-08 | **Medium** | `MCPSessionPool` 无上限与停机清理；`BearerMiddleware` 每请求同步读盘；Schema 校验器每请求重编译 | **已修复 (P2.2/P2.4)** | [mcp_session_pool.py](../../src/data_gateway/mcp_session_pool.py), [http_middleware.py](../../src/data_gateway/http_middleware.py), [toolset_runtime.py](../../src/data_gateway/toolset_runtime.py) |
| F-09 | **Medium** | `MonthlySamples` 按字符串排序分片导致跨时区计算错误 | **已修复 (P1.3)** | [monthly_cache.py](../../src/data_gateway/monthly_cache.py) |
| F-10 | **Medium** | `HEAD` 存在多处非网络单测回归失败、全量单测耗时 ~26 分钟且遗漏子包；`README.md` 滞后 | **已修复 (P1.4/P2.5)** | [Makefile](../../Makefile), [README.md](../../README.md), [analysis_store.py](../../src/data_gateway/analysis_store.py) 及多份测试（含真实网络监听的 `test-all` 需在非沙箱环境复验） |
| F-11 | **Low** | 前端大面积手工 `innerHTML`（虽已用 `esc()`）；Git 仓跟踪大体积历史转储与 96 个脚本 | **部分缓解 (P2.5)** | [task_ui.py](../../src/data_gateway/task_ui.py) 已加安全响应头；DOM API 改写与仓库资产瘦身待推进 |

---

## 三、已完成修复明细

### 阶段一：P0（安全加固与高危缺陷）
1. **工作台默认安全收敛（[task_ui.py](../../src/data_gateway/task_ui.py)、[compose.yaml](../../deploy/compose.yaml)、[deploy/.env.example](../../deploy/.env.example)）**
   - 新增 `_is_local_request()` 与 `_remote_management_enabled()`，将远程管理由 `== '0'` 黑名单改为 `== '1'` 显式白名单默认拒绝，保护 `/api/toolsets/manage`、`/api/mcp-services/manage`（非 `list`）及 `POST /api/database-bindings`。
   - 新增 `DATA_GATEWAY_WORKBENCH_TOKEN` 校验（`hmac.compare_digest` 校验 `/api/*` 与 `/runs/*`，放行 `/api/config` 与新增 `/health` 供健康检查）。
   - 容器编排与示例配置默认 `DATA_GATEWAY_WORKBENCH_BIND=127.0.0.1`。
2. **`headers_env` 与 SSRF 防护（[connection_secrets.py](../../src/data_gateway/connection_secrets.py)、[toolset_import.py](../../src/data_gateway/toolset_import.py)、[toolset_transports.py](../../src/data_gateway/toolset_transports.py)、[contracts.py](../../src/data_gateway/contracts.py)）**
   - 新增 `validate_credential_variable()`，拒绝 `DATA_GATEWAY_*`、`GRID_AGENT_*`、`DEEPSEEK_*`、`OPENAI_*`、`ANTHROPIC_*`、`AWS_*`、`AZURE_*`、`GCP_*`、`GOOGLE_*`、`PYTHON*`、`LD_*`、`DYLD_*`、`SSH_*`、`KUBE*`、`DOCKER_*` 及 `PATH`/`HOME`/`HTTP_PROXY` 等变量。
   - `toolset_transports` 的 `http` 与 `mcp` 路径统一使用 `lookup()` 与变量校验；`normalize_mcp_url()` 拦截链路本地 IP（如 `169.254.169.254`、`fe80::/10`）。
   - 新增回归测试 [test_credential_guard.py](../../tests/test_credential_guard.py)。
3. **达梦驱动只读事务与配置白名单（[drivers.py](../../providers/grid-database/src/grid_database/database/drivers.py)）**
   - `DamengDriver` 新增 `_ALLOWED_CONFIG_KEYS` 与 `_load_credentials()`，阻止外部凭据 JSON 注入/覆盖 `autoCommit=False` 等连接参数；macOS JDBC 与 Linux `dmPython` 两条建连路径在交出会话前均强制执行 `SET TRANSACTION READ ONLY`。
   - 新增 [test_readonly_transaction.py](../../providers/grid-database/tests/test_readonly_transaction.py)。
4. **`next_action` 穿透修复（[gateway_contracts.py](../../src/data_gateway/gateway_contracts.py)）**
   - 完善 `GatewayContracts.tool_selection()` 的 `provider_fallback` / `provider_global` / `business` 判定，并在 `guidance()` 中禁止源记录与查询类工具的结果载荷通过 `data.next_action` 提升任何动作。
5. **`ResultCache` 边界与时钟修复（[cache.py](../../src/data_gateway/cache.py)）**
   - `_store()` 与 `_read()` 入口防御 `entries <= 0`，`_trim_database()` 钳位 `max(0, entries)` 杜绝 `count <= -1` 死循环；统一改用 `self.effective_now()`。
6. **废弃权限字段显式告警（[bus_query.py](../../providers/epri-service-bus/src/epri_service_bus/bus_query.py)）**
   - 配置存在 `allowed_tables` 时记录 `WARNING` 日志提醒运维不再作为表级限制生效，避免静默失效。

### 阶段二：P1（并发安全、驱动一致性、缓存优化与测试基线恢复）
1. **原子安全写盘与文件锁（新增 [atomic_files.py](../../src/data_gateway/atomic_files.py)）**
   - 提供 `file_lock`、`atomic_write_text`、`atomic_write_json`、`write_exclusive_json`、`sync_directory`，以 `os.open(..., O_CREAT | O_EXCL, 0o600)` 消除权限 TOCTOU 窗口；落地至 [connection_secrets.py](../../src/data_gateway/connection_secrets.py)、[binding.py](../../providers/grid-database/src/grid_database/binding.py) 与 [toolset_management.py](../../src/data_gateway/toolset_management.py)。
   - 新增 8 线程并发测试 [test_atomic_files.py](../../tests/test_atomic_files.py)。
2. **三份数据库驱动安全与时区同步 + 漂移守卫**
   - 同步更新 [grid-database](../../providers/grid-database/src/grid_database/database/drivers.py)、[epri-catalog-mcp](../../services/epri-catalog-mcp/src/epri_catalog/database/drivers.py)、[epri-query-mcp](../../services/epri-query-mcp/src/epri_query/database/drivers.py) 的 `ZoneInfo('Asia/Shanghai')`、`_ALLOWED_CONFIG_KEYS`、按文件 stat 缓存的 `_load_credentials()` 与 `SET TRANSACTION READ ONLY`。
   - 新增 [test_driver_parity.py](../../tests/test_driver_parity.py) 锁定跨副本一致性。
3. **`MonthlySamples` 排序与 `ResultCache` 减锁**
   - [monthly_cache.py](../../src/data_gateway/monthly_cache.py)：改为 `parse_time(s['start'])` 排序并规范存储分片为 `CHINA`（`+08:00`）。
   - [cache.py](../../src/data_gateway/cache.py)：使用 `_initialized_paths` 跳过重复建表与 PRAGMA，`info()` 使用只读连接避免抢占 `BEGIN IMMEDIATE` 写锁。
4. **修复 `HEAD` 非环境回归测试与分层测试入口**
   - [analysis_store.py](../../src/data_gateway/analysis_store.py)：macOS `_token()` 优先调用 `libc.dylib` `sysctl` 获取内核进程启动时间（`ps` 作为回退）。
   - 同步/修复 [test_sqlite_temporal_index.py](../../tests/test_sqlite_temporal_index.py)、[test_synthetic_suite.py](../../tests/test_synthetic_suite.py)、[test_tool_profiles.py](../../tests/test_tool_profiles.py)、[test_measurement_discovery.py](../../tests/test_measurement_discovery.py)、[test_registered_catalog.py](../../tests/test_registered_catalog.py)、[test_release_resources.py](../../tests/test_release_resources.py)、[test_default_toolset_extension.py](../../tests/test_default_toolset_extension.py)、[test_provider_catalog_visibility.py](../../tests/test_provider_catalog_visibility.py)、[test_platform_diagnostics_contract.py](../../tests/test_platform_diagnostics_contract.py)。
   - [Makefile](../../Makefile) 新增 `make test-fast` 与 `make test-all`。

### 阶段三：P2（模块化拆分、性能优化、安全响应头与文档）
1. **`InstanceContext` 显式接口**：[instance_context.py](../../src/data_gateway/instance_context.py) 新增 `reset_tool_contexts()` 与 `set_access_policy()`，移除 [toolset_runtime.py](../../src/data_gateway/toolset_runtime.py) 与 [toolset_management.py](../../src/data_gateway/toolset_management.py) 的直接 `__dict__` 操作与私有属性注入。
2. **`server.py` 拆分**：从 2,167 行拆分为 [server.py](../../src/data_gateway/server.py)（504 行）、[slice_tools.py](../../src/data_gateway/slice_tools.py)（1,482 行）、[admin_routes.py](../../src/data_gateway/admin_routes.py)（355 行）、[http_middleware.py](../../src/data_gateway/http_middleware.py)（78 行），保留对外导入兼容。
3. **运行时优化**：`RegisteredTool.input_validator()` / `output_validator()` 预编译缓存 `Draft202012Validator`；`BearerMiddleware` 按 `(st_ino, st_size, st_mtime_ns)` 缓存 `DATA_GATEWAY_ACCESS_FILE`；[mcp_session_pool.py](../../src/data_gateway/mcp_session_pool.py) 增加 `max_lanes=64` 硬上限（全忙时对新连接返回容量错误）与 LRU 驱逐、`idle_ttl=600.0` 空闲清理、可选 `DATA_GATEWAY_UPSTREAM_CATALOG_CACHE_SECONDS` 及停机 `POOL.aclose()`。
4. **安全响应头与文档**：[task_ui.py](../../src/data_gateway/task_ui.py) 添加 `X-Content-Type-Options`、`X-Frame-Options`、`Referrer-Policy` 与 `Content-Security-Policy`；[README.md](../../README.md) 补充 v1.1.0 架构与安全基线；新增 [test_p2_architecture.py](../../tests/test_p2_architecture.py)。

---

## 四、实测验证结果

所有以下结果均为最后一次对应编辑后在本机环境实测观察：
- `providers/epri-service-bus/tests`：**129 tests OK**（`0.956s`）
- `providers/grid-database/tests`：**10 tests OK**（`5.105s`）
- `services/epri-catalog-mcp/tests`：**9 tests OK**（`0.199s`）
- `services/epri-query-mcp/tests`：**9 tests OK**（`0.192s`）
- `data_gateway.release_check`（`check_resources()` + `check_runtime()`）：**passed**（`registrations: 23, tools: 102, national_provider: 6/26`）
- P1 全量 `make test-fast`（覆盖 17 个核心测试模块 + 全部 provider/service 测试）：**82 核心测试 + 157 子包测试全部 OK**
- `tests.test_synthetic_suite.SuiteTests`：**4 tests OK**（`27.026s`）
- `tests.test_default_toolset_extension.DefaultToolsetExtensionTests.test_every_installed_toolset_keeps_one_contract_across_three_bindings`：**1 test OK**（`27.294s`）
- P2 核心与拆分验证批跑（`test_derived_trial.py`、`test_dynamic_slice.py`、`test_provider_access.py`、`test_toolset_management.py`、`test_workbench_remote_catalog.py`、`test_task_ui.py`、`test_mcp_provider_api.py`、`test_atomic_files.py`、`test_driver_parity.py`、`test_credential_guard.py`）：**32 项全部通过**；修正时钟 mock 后的 [test_p2_architecture.py](../../tests/test_p2_architecture.py) 复测：**5 tests OK**（`0.056s`）

**未在当前沙箱覆盖的验证项**：
- 需绑定本地 TCP 端口的端到端 HTTP/socket 集成测试（如 `test_service_manifest`、`test_toolset_admission`、`test_validation` 等）：受当前执行沙箱禁用本地端口绑定限制，未做完备复跑。
- `python -I -m data_gateway.release_check` 完整模式（包含 `check_distribution()`）：需在非可编辑 wheel 构建环境（如 `Dockerfile` 构建阶段）运行验证。

---

## 五、待修复项与后续推进清单

### 高优先（建议下一工作窗口优先处理）
1. **在非沙箱宿主/CI 环境执行全量验收**
   - 运行 `make test-all` 验证含本地端口监听与进程通信的完整集成测试集。
   - 运行容器镜像构建验证 `Dockerfile` 中的 `.venv/bin/python -I -m data_gateway.release_check`。
2. **拆分工作树提交**
   - 当前工作树同时包含 P07 业务开发增量与本次评审修复改动，建议按功能边界拆分为独立可审查提交（例如：`security/workbench-and-credentials`、`fix/driver-cache-atomic-io`、`refactor/server-decomposition`、`test/baseline-recovery`）。
3. **Linux 达梦生产路径加固与共享库抽取**
   - 为 `DBAPISession.read()` 补齐 Linux `dmPython` 语句级执行超时（或驱动支持参数）与有界只读连接池，降低每次会话重新建连的开销。
   - 中长期可将三份 `drivers.py`/`backend.py` 抽离为独立共享包，以包依赖替代文件同步。
4. **重打独立微服务镜像（如现场启用）**
   - `services/epri-catalog-mcp` 与 `services/epri-query-mcp` 的 `drivers.py` 已同步时区与凭据字段白名单修复，如现场通过 Docker 部署独立微服务，需重新执行其 `uv build` / 镜像打包，避免线上运行旧包。

### 中优先
1. **继续细分 `slice_tools.py`**：待 `DATA_GATEWAY_ENABLE_DERIVED_PREVIEW` 相关能力由实验转正后，可将 1,482 行的 [slice_tools.py](../../src/data_gateway/slice_tools.py) 进一步拆为动态切片、视图生命周期与省网分窗三个内聚模块。
2. **下线 44 个历史重导出 shim 文件**：梳理仓库内所有 `<=10` 行的兼容重导出模块（如 `measurement.py`、`network.py`、`regions.py`、`database/*.py` 等），先统一内部导入至真实归属包，再分阶段退场。
3. **工作台前端 DOM 安全改造**：将 [workbench.html](../../src/data_gateway/assets/workbench.html)、[workbench-parameters.js](../../src/data_gateway/assets/workbench-parameters.js)、[database-catalog.html](../../src/data_gateway/assets/database-catalog.html) 等页面中的拼接式 `innerHTML` 逐步替换为 `createElement` / `textContent` DOM API，并收紧 CSP 移除 `'unsafe-inline'`。

### 低优先
1. **仓库资产瘦身**：将 `docs/` 下数 MB 级历史 PDF/DOCX 原始资料与 `mcp-trace.jsonl` / `evidence.json` 大体积验证转储归档外移；对 `scripts/` 下 96 个脚本做正式运维入口与历史一次性脚本归类。

---

## 六、部署与运维变更提醒

升级包含本轮修复的版本时，请运维人员重点核对以下默认行为变化：
1. **工作台监听与远程管理默认收紧**：
   - 容器编排与示例配置默认 `DATA_GATEWAY_WORKBENCH_BIND=127.0.0.1`。
   - 若确实需要远程通过浏览器操作工作台工具集/服务绑定/MCP 服务管理，必须显式设置 `DATA_GATEWAY_ALLOW_REMOTE_MANAGEMENT=1`，并强烈建议同时配置 `DATA_GATEWAY_WORKBENCH_TOKEN`（开启 `/api/*` 与 `/runs/*` Bearer 鉴权，`/api/config` 与 `/health` 保持开放用于探针）。
2. **外部连接凭据环境变量限制**：
   - `headers_env` 不再允许引用 `DATA_GATEWAY_*`、`DEEPSEEK_*`、`AWS_*`、`PATH` 等控制面与宿主敏感环境变量；宿主环境仅开放 `MCP_AUTH_*` 和两个兼容名 `TABLE_MCP_AUTH`、`API_EXAMPLE_AUTH`。其他合法名称从实例凭据库读取。
3. **遗留 `allowed_tables` 配置提醒**：
   - 若服务总线策略中仍写有 `allowed_tables`，启动时将输出 `WARNING` 日志明确提示该字段已忽略，需确认数据侧权限边界是否满足要求。

### 复核修正验证

凭据、连接池、HTTP 绑定、MCP 导入、原子写盘与驱动一致性共 16 项定向测试通过。Compose 渲染验证确认 workbench 接收远程管理开关的 0 和 1 两种值。
