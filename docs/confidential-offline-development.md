# 保密环境外的离线研发

本地开发、联调只能使用确定性生成的虚构数据。不能复制真实数据库、快照、缓存、报表或接口返回值作为测试样本。既有真实文件不由本方案删除；启动器也不会读取或复用它们。

## 启动

```sh
.venv/bin/python scripts/serve_offline.py --fixture database --profile medium \
  --state /tmp/new-synthetic-development --port 18003 --workbench-port 18789 \
  --environment local_development
```

联调使用另一新目录、18001/18787 端口和 `--environment local_integration`。`--state` 必须尚不存在，创建权限为 0700；省略时使用独立临时目录，正常退出清理该目录。显式目录保留合成日志、缓存和测试记录，便于调试。不要将状态目录指向既有真实运行目录。

设置 `DATA_GATEWAY_TOKEN` 可以保留原鉴权；成对启动未提供 token 时自动生成。连接配置为 `connection.json`，权限 0600，token 不打印。默认只监听 127.0.0.1。只需要 MCP 时省略 `--workbench-port`，默认 stdio；HTTP 使用 `--transport streamable-http`。

## 数据集和规模

- `--fixture series`：两个虚构省份和合成全国，2025/2026 年夏季完整、2024 年局部历史；包括缺测、口径/单位冲突、未知元数据、重复值冲突以及故意缺失源文件。manifest 保存哈希及夏季计数、最大/最小值和电量 oracle。
- `--fixture database`：生产 SQLite 适配器、源表发现、结构化/SQL 查询和宽表时序路径。所有对象使用 SYN 标识，数据完全按公式生成；数据库与配置存放在独立 `fixture/`，启动前按参数重新生成核对，不能通过仅改 manifest 哈希引入真实来源。
- 数据库 small 为 3 对象 × 2 天，medium 为 100 对象 × 31 天，large 为 100 对象 × 90 天。默认 medium。`--objects`、`--days`、`--seed` 可在生成器允许范围内覆盖，manifest 包含实际行数、采样量和文件大小。规模验证覆盖当前表结构，并不等同生产全库压力测试。

`--delay-ms 100` 为运行时序/统计调用增加 100 毫秒延迟，范围 0–30000；用于验证客户端等待和超时策略，不声称模拟完整网络故障。故障和缺测应保留明确状态，不能回落真实来源。

## 隔离措施与边界

子进程只保留最少环境变量，移除继承的真实配置、代理、LLM 凭据和缓存设置。诊断、运行记录和统计缓存固定在新状态目录；数据库 fixture 配置不可变，启动器单独设置其状态目录缓存。所有数据标注 synthetic，工作台环境标识显示“合成数据 / 离线”。`POST /api/runs` 返回 403，外部模型分析默认关闭；不允许绕到本机 LLM 代理。

Python socket 审计拒绝外部 DNS 与连接。网关禁止出站连接；工作台只允许连接自身网关端口。此措施不是 OS 安全沙箱，不能防御恶意 native 库、任意子进程或本机管理员修改。需要对不可信代码提供硬隔离时，应另行使用禁网容器/操作系统沙箱。当前启动器不接受任意源配置，也不提供真实数据回退。

启动器只管理其自身子进程；现有真实源服务必须由运维确认归属、保留鉴权后停止，再以新状态目录替换。不可将仍在运行的真实源服务称为离线研发。

## 验证与内部验收

```sh
.venv/bin/python -m unittest discover -s tests -p test_confidential_offline.py
.venv/bin/python -m unittest discover -s tests -p test_synthetic_database_fixture.py
.venv/bin/python -m unittest discover -s tests -p test_agent_fixture.py
```

测试包含真实 stdio MCP 发现→统计 oracle→缓存、注入延迟、DNS/连接拒绝、数据库成对 HTTP 启动、token 鉴权、工作台发现及分析禁用。数据库测试补充分页、SQL 和时序行为。上述验证不读取真实数据库或 MCP。

达梦验收只能在保密环境内部由授权人员完成：只读连接、目录/字段契约、参数绑定、分页、日期时区、NULL/重复冲突、超时取消、来源失败及缓存隔离。对外只记录通过/失败、工具名称、软件版本和脱敏结构诊断；不导出记录、标识、源路径、查询结果或业务结论。SQLite 合成测试不能证明达梦方言、生产规模或真实业务口径正确。

## 合成模型场景

模型单独启动，避免把不同场景的缓存混在同一目录：

```sh
.venv/bin/python scripts/serve_offline.py --fixture model --scenario small_radial \
  --state /tmp/new-synthetic-model --port 18005 --workbench-port 18791
```

预置 3 个小场景 `small_radial`、`small_loop`、`small_islands`；2 个中场景 `medium_partitioned`、`medium_multivoltage`；1 个大场景 `large_stress`。默认分别为 4、6、8、60、80、600 站；`--stations` 可用于有界规模调整。`--case missing_parameters` 或 `--case missing_topology` 注入结构/参数缺口。模型源、规则、运行工况均来自合成生成器与仓库规则代码，不读取实际模型。

模型启动前重新生成校验源文件，拒绝 fixture 中预存的模型缓存。启动器将模型缓存重定向到独立状态目录 `.cache/models`，场景使用独立 synthetic 缓存身份。模型来源、结构提取、准备度检查、工况与求解测试的覆盖，以 `tests/test_synthetic_model_fixture.py` 实际通过的断言为准；不能将拓扑可提取直接当作潮流可计算，也不能将合成求解成功当作真实电网验收。

## 默认入口与本机迁移记录

`make network-serve`、`make workbench-database`、`make development-offline`、`make integration-offline` 现默认生成合成数据库；`make workbench-stdio` 默认启动 small 合成 MCP。这些入口不执行依赖同步或联网安装。原 `serve_network.py` / `integration_gateway.py` 在接触配置前要求明确 `--allow-real-source`；只在内部保密环境使用 `internal-network-serve` / `internal-development-online` / `internal-integration-online`。

2026-10-28：根协调任务已确认原本机进程归属、停止真实源开发/联调服务，保留既有凭据及数据文件，并在 `runtime/synthetic-development/` 下建立独立开发/联调合成状态。端口保持 18003/18789、18001/18787，使用 medium 规模。实际运行版本与路径以该目录中由协调任务生成的 `services.json` 为准；本文件不包含任何业务输出或 token。
