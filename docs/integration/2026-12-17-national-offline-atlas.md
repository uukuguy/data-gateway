# 国调数据导图本机联调与快照交换契约

## 第一阶段 · 目录快照

本机 SQLite 业务后端继续提供原有查询。国调 Provider 独立读取标准字典库中的 `snapshot`、`national_manifest`、`national_entries`。每次请求在同一只读事务内读取。对象名录、量测数值和在线任务历史不进入本阶段。三项工具与线上使用同名参数。

| 工具 | 本机可用操作 | 限制 |
|---|---|---|
| `discover_national_bus` | 业务目标、组合分项、指标候选、口径选择 | 输入对象名称时保留候选，提示缺少对象名录 |
| `search_national_directory` | 类型、表族、字段、指标、分页和批量检索 | `access_mode` 只用 `auto` 或 `cache` |
| `discover_national_measurements` | 方法、默认指标、指定对象类型下的声明核对 | 不核实对象是否存在，禁止 `lookup_source=true` |

例如，向第一项工具传入以下参数。

```json
{
  "business_goals": ["负荷", "风电", "光伏", "新能源渗透率"],
  "object_name": "安徽电网",
  "business_scope": "含低压分布式口径",
  "start_time": "2026-06-01T00:00:00+08:00",
  "end_time": "2026-06-02T00:00:00+08:00"
}
```

检查 `business_resolutions`、`choice_points` 和 `gaps`。缺少对象名录时返回 `partial`。不得将缺口解释成安徽电网不存在。用第二项工具传入 `{"kind":"metrics","table":"SG_CON_PWRGRID_B","query":"51032001"}`，检查源登记表、`match_basis` 及 `recommended_measurement_method`。快照声明不能证明实际窗口有数。

### 部署及回退

1. 核对当前实例的快照清单和四类记录数。备份实例配置、当前版本及注册清单。仅对本机国调连接设置 `metadata_only=true`、`offline_catalog_path`（绝对路径）、`offline_catalog_revision`（从 `snapshot.revision` 读取）。保留原指标映射。禁止配置在线地址或凭据。
2. 使用 `scripts/prepare_integration_release.py` 准备发布包。依次运行 `make config-release-check RELEASE=...` 和 `make config-deploy RELEASE=...`。用同版本的 `scripts/national_snapshot_contracts.py` 生成离线注册包。核对只有上表三个工具。注册环境为 `historical_copy`，调用回执为 `offline_snapshot`。
3. 在本机工作台导入注册包，开通两个工具集和国调 Provider。此操作限定于本机离线实例。不要向在线实例导入此完整注册包，以免替换在线工具。验证 MCP 清单、标准字典查询权限和禁止回源回执。快照更换时重新核对并更新固定版本，版本不匹配时停止读取。
4. 回退时先停用国调 Provider，恢复原有注册修订和配置，核验后切回上一发行版。不得改变其他 Provider 的授权和发布策略。

## 第二阶段 · 导入导出契约草案

以下为接口设计，导入导出程序尚未实施。只接收经授权且已脱敏的离线制品。包格式为目录，包含 UTF-8 的 `manifest.json` 和按行存储的 JSON 文件。标识符均为字符串，保留前导零。时间为带时区的 ISO 8601，窗口左闭右开。

| 清单字段 | 约束 |
|---|---|
| `schema` | 固定为 `national-atlas-snapshot/1`，未知主版本拒绝 |
| `snapshot_id`、`created_at` | 不可复用的制品标识、导出完成时间 |
| `provider_id`、`origin_instance_id`、`source_fingerprint` | 国调 Provider、来源实例及来源版本，禁止跨来源拼接 |
| `catalog_revision`、`generations` | 对应本地目录版本和每个导出目标的活动代次 |
| `scope`、`redaction_profile` | 获准的对象类型、时间范围、可用字段和脱敏规则版本 |
| `files` | 各文件的固定相对文件名、字节数、记录数、SHA-256 和内容类型 |

| 文件 | 行级契约 |
|---|---|
| `objects.jsonl` | 必需。基础表、对象类型码、对象 ID、名称、别名及可选父对象引用。以表和对象 ID 为联合键。 |
| `bindings.jsonl` | 可选。方法、对象 ID、指标 ID、数据源 ID、验证状态、最近验证窗口、验证时间、有效点数和应有点数。仅保留已授权对象与指标。 |
| `usage.jsonl` | 可选。使用相同绑定键，记录聚合次数和最近使用时间。不得包含用户、会话或原始提示。 |

导出端只读已完成代次。导出前后核对代次，变化时舍弃此次导出。排除原始量测、任务载荷、密钥、连接地址、令牌和日志。清单哈希用于完整性检查，来源授权需另行核验。

导入端先校验来源、版本、范围、文件白名单、大小、行数、哈希、唯一键和引用。拒绝路径穿越、符号链接、重复项和跨来源引用。目录版本不一致时不激活。验证通过后在实例专属的暂存区构建索引，事务切换活动快照。相同制品重复导入不累加统计，失败时保留上一代。

外部画像以 `imported_history` 标明来源。与本机调试记录、合成回放及线上实证分开存储。历史非空只用于候选排序，不提升为当前窗口验证成功。缺少可选文件时继续提供目录检索，标明缺口，不回源。

## 本机验收 · 2026-12-17

本机 `20261217-national-offline-atlas` 使用 2026-12-07 的目录快照，版本前缀 `f6063e966615`。发布时核对了 577 种对象类型、4,244 张表、147,623 个字段及 1,240 条指标。主网关 18001 原 91 项工具完整保留，仅增加 3 项国调离线工具。独立目录和查询服务仍为 11 项及 5 项，工作台健康检查返回 200。

本机 MCP 实测按电网基础表召回 595 条指标。使用上文示例，负荷候选为 `51032001`，风电和光伏提示口径消歧，渗透率提示选择分项。对象名录及来源绑定缺失均返回部分结果。强制回源与在线键查找返回 `provider_source_access_disabled`，三项工具实测回执均为零源请求。原有 `search_gateway_national_catalog` 通过现有权限检查并返回指标声明。未对 66 执行验证。

### Capstone 只读计划复验

在网关仓库运行 `make check-capstone-offline-atlas`。命令默认从相邻的 `../capstone` 加载客户端和执行器，在临时目录建立连接注册表，只接受本机 18001 和已启用的国调只读快照。可用 `CAPSTONE_SRC` 和 `CAPSTONE_KERNEL_SRC` 指定两个包的源码目录。验收使用固定计划，不调用大模型，也不写入日常使用的 Capstone 工作区。

本机发行版 `20261217-national-atlas-projection` 与 Capstone `442508e4a` 验收通过。三项工具的完整契约可获取。分三页读取的 595 个电网指标在 Capstone 导图中均标为电网。指标按对象码确定类型，保留原登记表供追溯。例如 `51032001` 登记在发电机表，量测对象仍为电网。

| 固定计划 | 应观察到的结果 |
|---|---|
| 安徽四目标，含低压分布式口径 | 导图收录负荷指标 `51032001`。风电、光伏保留候选，新能源渗透率待选分项 |
| 安徽四目标，全社会口径 | 快照中未匹配电网对应声明，不借用全口径发受电力 |
| 安徽四目标，全口径优先 | 负荷、风电、光伏依次命中 `21032001`、`23052001`、`23062001`，渗透率需选择分项 |
| 安徽四目标，直调口径 | 负荷命中 `44032001`，不自动替换风光口径 |
| 按厂展开机组、多对象直流和省间通道 | 快照不含对象名录和拓扑记录，停止且不发出在线动作 |
| 明确指定含低压分布式口径光伏有功功率 | 解析到 `51112001`，仍缺对象名录 |
| 指定电网对象编码与负荷指标 | 缺少绑定实证，停止后续步骤 |

这四个计划均预期在缺口处停止。网关返回 `partial`，Capstone 将该步骤标为 `unverified`，计划状态为 `failed`。此前成功的目录步骤可保留句柄，缺证步骤不生成句柄。

### 2026-12-18 · 安徽电网手工测试复验

本机发行版 `20261218-national-offline-guidance-r2` 使用 `1.2-offline.2` 注册。工具说明、参数提示、配套工具和业务地图仅描述本机可用的目录操作。在线注册仍使用原契约。

用 `make check-capstone-offline-atlas` 复验上面的四个场景和第五个场景。第五个场景采用手工测试中客户端实际传入的业务目标，窗口为北京时间 2026-12-01 全天。

| 业务目标 | 目录 MEAS_ID |
|---|---|
| 调度口径风电有功功率 | `16012001` |
| 含低压分布式口径光伏有功功率 | `51112001` |
| 含低压分布发受电电力 | `51032001` |

国调 Provider 仅对电网、兼容口径的明确别名做归一化，保留原始 `business_goal`，在 `normalized_goal` 给出目录名称。缺少对象名录时，当前计划仍停在 `partial`。如需核对同版目录声明，客户端可单独执行 `provenance.next_actions` 中的 `search_national_directory`，按 `queries` 一次查询三个编码。核对后不再重复建议。已有同版声明可跳过此步。不能将 SQLite 的对象编码直接当作国调已确认的对象。

该版验收命令输出 `plans_stopped=5`、上述三个 `component_ids` 和 `source_requests=0`。脚本显式执行目录建议，不能据此估计模型自主选择工具的次数。SQLite 历史副本缺少该日电网量测分区，无法计算当日渗透率峰值。

### 2026-12-18 · 离线响应摘要与分区缺口

本机 `20261218-offline-atlas-summary` 将带目标的离线发现响应与无参地图分开。无参调用 `discover_national_bus` 查看完整业务地图。带目标时，先读 `data.business_resolution_summary.items`，再按需读取原始单项或批量解析明细。同一候选列表只保留一份，嵌套重复的 `choice_points` 和 `atlas_metric_candidates` 分别改用 `choice_point_refs` 和 `atlas_metric_candidates_ref`。这些 JSON Pointer 均相对原始结构化结果根节点，指向 `/data/choice_points` 下的内容。没有重复的候选列表仍保留原字段。在线国调接口不变。

安装 Node.js 并在网关仓库执行 `make check-capstone-offline-atlas`。加入[第二次会话的原始参数](./2026-12-18-capstone-offline-atlas-handoff.md)后，预期 `plans_stopped=6`。以同样的紧凑 JSON 序列化方式计量，第二次请求的完整结构化结果由 41,684 字符降至 22,214 字符。实测 Capstone `ec2e8eaf7` 在 24,000 与 6,000 字符预算下均保留三项完整摘要与操作参数。字符数随诊断字段变化，验收以可见内容为准。

SQLite 本机实测中，安徽电网 `grid.minute` 可读年份为 2024、2025。风电、光伏分别核对 2026-12-01，均指向同一缺失表 `SG_DATACENTER.SG_CON_PWRGRID_H1_MEA_2026`。两次核对用于复验跨指标的缺口证据，实际编排可复用同一副本、版本、映射和时间范围的分区结论。只查缺失年份时，年度可用性结果不再推荐查来源。跨年部分缺失仍返回其他年份的数据，不能据此认定整窗无记录。
