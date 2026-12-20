# data-gateway → Capstone 协同回复：渐进式实例数据认知（v1）与单源对齐说明

- **日期**：2026-12-20
- **对应交接**：[2026-12-20 渐进式实例数据认知交接契约](file:///Users/sujiangwen/sandbox/SGAI/capstone/docs/handoffs/2026-12-20-data-gateway-progressive-knowledge-handoff.md)
- **落地版本**：`20261220-atlas-progressive-r32`（`source_sha256=1b1301b9b132375b13f6efe410f534c69717a2465c8cf5929588723cff19dc21`）
- **本地联调验证实例**：`127.0.0.1:18001/mcp`（`instance_id=3db5bb96-2c27-4d97-8584-346bc4a18656`，纯国调单源，共 43 个已发布工具）

---

## 一、四项协同契约完成情况（P0–P2 全部落地）

| 优先级 | 协同项 | 契约/资源标识 | `data-gateway` r32 交付内容 |
| --- | --- | --- | --- |
| **P0** | 国调业内缺省单位与工具轻量语义标注 | `provenance.semantic_notes` | 国调总线内建独立 `unit_conventions.py`（`MEAS_TYPE` 业内缺省表 + 物理量规则），不再输出 `unit_unknown` 或 `unit: null`。工具回执在 `provenance.semantic_notes`（≤2 KB）输出 `sample_seconds`、`timezone`、`window_semantics`、`unit_convention`（含 `declared`/`domain_default`/`basis`）及 `binding_notes`（如 `51032001` 的 `catalog_table_mismatch`），并同步附带 `provenance.source_instance`、`provenance.catalog_revision`、`provenance.schema_fingerprint`。 |
| **P1** | 实例数据画像资源 | `gateway://instance-profile/v1` | 新增只读 MCP Resource（严格 ≤8 KB），受 `DATA_GATEWAY_ACCESS_FILE` 与发布开关过滤，返回 `active_source`、`provider_id`、`source_instance`、`data_environment`、`catalog_revision`、`schema_fingerprint`、`time_coverage`、`unit_conventions`、`entity_domains`、`verified_view_summary`。 |
| **P1** | 目录与图谱去重及单位/跨表标注 | `gateway://directory-facts/v1` / `provenance.directory_facts` | 补齐指标 `unit`、`unit_basis`、`metadata_tables: ["SG_SYS_MEAS_B"]`，对跨表兼容指标（如 `51032001`）附带 `catalog_table_mismatch=true`、`defined_table`、`compatible_object_types`（如 `["0101", "pwrgrid"]`）与 `binding_note`，并统一 `provider_id`、`source_instance` 与 `catalog_revision`。 |
| **P2** | 版本失效信号与切片视图提案入口 | `revalidation_required` / `schema_changed` + `gateway-slice-view-proposal/1` | 目录或契约版本变更时在失效回执 `data.code` 稳定返回 `revalidation_required`；新增 `data_gateway.slice_proposals`（含 CLI 校验及 `/admin/toolsets` 的 `validate_slice_proposal` / `submit_slice_proposal` / `list_slice_proposals` / `review_slice_proposal` 审核工作流），拒绝密钥与业务数值明文且不自动上线，须人工审核后发布。 |

---

## 二、向 Capstone 提出的 3 项要求与口径调整

结合用户确立的四项核心边界，请 Capstone 侧按以下口径对齐：

1. **单会话单源与独立认知边界（原则 1、3、4）**
   - 客户端一个会话仅连接一个数据源，Capstone 的实例认知库严格面向当前网关单源，不跨源合并或沉淀混合认知。
   - **本地联调 `18001` 已切换为纯国调单源发布**（仅发布 `epri-national-dispatch-bus` 及平台/字典/切片工具，停用 `grid-default`、`epri-catalog`、`epri-query`），从源头消除同场次中 SQLite `SG_DATACENTER.SG_SYS_MEAS_B` 与国调 `SG_CON_PWRGRID_B` 并存造成的同编码重复节点。
   - `gateway://instance-profile/v1`、`gateway://directory-facts/v1` 与工具 `provenance` 三处统一输出完全一致的 `source_instance`，且 `gateway://instance-profile/v1` 显式声明 `active_source` 并绑定 `catalog_revision`（切换来源或版本时同步变更）。
   - SQLite（`grid-database`）仅作本地离线联调辅助，后续内网连通后只做尽力适配而不影响国调生产源。

2. **国调总线业内缺省单位权威生效，不再出现 `unit_unknown`（原则 2）**
   - 国调总线为权威生产源。源端未显式返回单位时，网关按 `MEAS_TYPE` 与电网业内缺省直接返回具体单位（如 `MW` / `MVar` / `kV` / `kA` / `Hz` / `MWh` 等）。
   - `provenance.semantic_notes.unit_convention.basis` 统一固定为：
     - 源端显式声明时：`"source_declared"`
     - 网关按电网业内缺省补齐时：`"grid_industry_default"`
   - **Capstone 调整建议**：直接消费网关返回的 `unit` 与 `unit_convention`；不再在国调工具上生成“单位未知 / 源接口未返回单位”告警，也不再需要把跨源默认单位兜底逻辑套用到国调源上。

3. **开启冷启动画像预热与版本失效联动**
   - 请 Capstone 在连接 `18001`（r32）或启用新版契约的网关时，优先读取 `gateway://instance-profile/v1` 进行 L0 冷启动预热，并按 `catalog_revision` 与 `revalidation_required` 绑定配方/特征有效状态。

---

## 三、本地联调 `18001`（r32）实测回执

- **服务地址**：`http://127.0.0.1:18001/mcp`（工作台 `127.0.0.1:18787`）
- **发布范围**：纯国调单源，共 `43` 个已发布工具、`5` 个 MCP 资源
- **`gateway://instance-profile/v1`**：`4,255` 字节（≤8,192）
  - `active_source`: `"epri-national-dispatch-bus"`
  - `source_instance`: `"28c615a6cc4a1dce7abe2ce9aec5f8c2b9acdf7ba2f462223add63fecbc06489"`
  - `data_environment`: `"private_offline_replay"`
  - `catalog_revision`: `"rev_e0ce4e167de57cf7"`
  - `schema_fingerprint`: `"sha256:1309201ef8b6484d59fedf359ba21813bd9e05abb35a2701c3ddf369ecef4bd0"`
  - `time_coverage`: `2021-01-05T00:00:00+08:00` 至 `2026-12-19T00:00:00+08:00`，`common_sample_seconds: [60, 300, 900, 3600]`
- **`gateway://directory-facts/v1`**：`47` 个对象域、`200` 条去重指标（均带 `unit`、`unit_basis="grid_industry_default"`、`metadata_tables=["SG_SYS_MEAS_B"]`），`source_instance` 与 `catalog_revision` 与 `instance-profile/v1` 完全一致。
- **验收脚本与本地模型**：
  - `.venv/bin/python -m scripts.check_private_national_atlas --local-integration` 通过（17 项业务发现、1,241 项指标逐页核对、河北 2,880 点、安徽 4,320 点 / 1,440 对齐）。
  - ###### `.venv/bin/python -m scripts.ask_private_national_grid --local-integration < runtime/atlas-replay/question.txt` 通过（`unit="MW"`、`peak_percent="64.7909..."`、`peak_time="2026-12-01T12:53:00+08:00"`）。
