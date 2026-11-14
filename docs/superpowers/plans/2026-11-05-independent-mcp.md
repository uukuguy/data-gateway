# 独立目录与结构化查询 MCP Implementation Plan

**Goal:** 在三区部署两个无网关运行依赖的 MCP，验证总线组合路径并交付 Capstone 连接。

**Architecture:** `services/epri-catalog-mcp` 和 `services/epri-query-mcp` 是独立构建上下文。复制必要数据库逻辑，保留来源清单，不修改现用网关数据库实现。各项目拥有自己的配置、认证、服务入口和测试。

**Tech Stack:** Python 3.12、MCP Python SDK、Pydantic、uvicorn、dmPython、SQLite。

## Global Constraints

- 目录直读达梦，不全量导出；不依赖 `data_gateway`。
- 查询仅受控 DSL，独立授权，无任意 SQL。结果最多1000行、2MB；单SQL20秒及请求总预算。
- 真实载荷留内网。连接文件先交用户。现用网关提供方开关保留。
- 本会话顺序执行，不再为执行方式请求确认；已获设计及实施授权。

## Task 1：独立驱动、授权与测试基础

Files: 两项目 `pyproject.toml`、`src/epri_{catalog,query}/database/{drivers,backend}.py`、`errors.py`、`execution_budget.py`、`config.py`、`tests/test_service.py`。

- [x] 写合成 SQLite 夹具及失败测试：授权之外表不可见/不可读、恶意标识不执行、字段查询参数绑定。
- [x] 执行 `PYTHONPATH=services/epri-query-mcp/src .venv/bin/python -m unittest discover -s services/epri-query-mcp/tests -v`，记录缺实现失败。
- [x] 从现有驱动/后端复制必要逻辑，去诊断和网关契约耦合；`create_backend(config)` 统一返回带 allowlist 的后端。每个调用由 request_budget 限制。
- [x] 重跑独立测试；检查复制清单和禁止导入。

## Task 2：目录服务

Files: `services/epri-catalog-mcp/src/epri_catalog/{catalog,objects,regions,metrics,server}.py`、`tests/test_service.py`。

- [x] 用合成对象、父子电网、指标/单位、敏感字段写失败用例，验证分页与字段白名单。
- [x] 实现类型/对象/关系、区域、指标和语义结构查询。接口 `CatalogService.call(name, arguments) -> dict`；返回来源与读取时间。
- [x] 无通用读取工具、无后台导出；自描述所有工具与分类。
- [x] 用标准 MCP 客户端验证初始化、发现、资源和工具调用。

## Task 3：结构化查询服务

Files: `services/epri-query-mcp/src/epri_query/{query,server}.py`、`database/exploration.py`、`tests/test_service.py`。

- [x] 查询测试覆盖 join/group/filter、指纹变更、禁止属性、返回截断、SQL超时和权限。
- [x] 复用受控编译器；删除聚合缓存后台、画像和网关错误恢复链接。提供独立表发现、描述、prepare、execute。
- [x] 两服务返回严格结构的结果信封；认证失败返回401；请求校验失败和源端失败分开，不泄露凭据。
- [x] 跑测试并验证 query 的初始化和执行不需要 catalog 服务。

## Task 4：独立打包与三区部署

Files: 两项目 `Dockerfile`、`README.md`、`config.example.json`；`deploy/independent-mcp/compose.yaml`；脱敏验收报告。

- [x] 在无网关包的环境安装两 wheel，检查 tools/list 与完整 JSON Schema。
- [x] 检查66端口、达梦运行库、权限与只读账号事实；构建独立镜像并保留摘要。
- [x] 分别部署18021/18023，认证令牌与数据库凭据独立受限文件挂载。验证未认证401及真实只读调用。
- [x] 验证驱动SQL中止；停止一个新服务验证另一个仍可用，再恢复。

## Task 5：总线组合与 Capstone 交付

Files: 总线三区配置；`runtime/connections/capstone-epri-three-services.json`；`docs/integration/独立目录与查询MCP接入.md`。

- [x] 检查现有总线绑定及连接配置，配置精确路由/连接，按已授权范围开通所需工具。
- [x] 在66执行目录解析→总线有界量测→独立查询核查；保留内网原始证据，仅回传脱敏摘要。
- [x] 检查 Capstone 导入格式和工具筛选行为，生成三个真实入口的兼容 JSON，权限600，不打印令牌。
- [x] 区分标准客户端验证和 Capstone 应用验证；更新设计状态、计划勾选、JOURNAL、恢复检查点和交付报告。

## 结果与实际调整

- 目录/查询独立项目及镜像0.1.1已部署；各9项容器测试通过。
- 在线基础镜像下载超时，改为从已存镜像保留官方Python基础4层，剔除所有网关层；锁定依赖离线安装。两个新镜像均无data_gateway。
- 实测原账号权限较宽，服务每次连接设置只读事务，失败拒绝执行；不改变数据库账号权限。
- 按用户纠正，服务总线回到原18001网关/18787工作台。修复实例级backend与总线可用性错误耦合；保留原达梦provider，额外18025/18811实例已移除。
- 实际Capstone适配器发现/调用及3个连接和安装请求解析通过；连接先交用户，未安装到用户工作区，未执行完整智能体任务。
- 原始业务证据留66；本地只有docs/validation/independent-mcp-2026-11-05的脱敏结果。
