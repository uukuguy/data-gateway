# Next-Session Handoff

> Updated: 2026-12-07 17:25 CST end of session.

## TL;DR

- 已根治 Capstone 单任务内连续调用 `save_slice_view` 触发 `gateway_publication_changed`（`publication_changed`）的问题：将 `views_revision`、`verified_view_summary` 与动态 `view_terms` 从渐进发现 `Snapshot.revision` 及 `list_slice_views` 条目摘要中解耦，改由 `catalog` 顶层独立元数据字段暴露（`51d3e32`）。
- 修复已同步部署并验证至 **本机联调**（`127.0.0.1:18001/18787`，`20261207-decouple-pub-rev`，70 工具）和 **`192.168.72.66` 三区试用**（`18007/18793`，`1.1.0-20261207-sanqu-trial`，33 工具/4 已验证视图），双端在线校验通过且既有稳定实例未受影响。
- 下一会话优先动作：在 Capstone 侧直连本机 `18001` 或 `66:18007` 复验同一任务连续保存并运行多个切片视图，以及复跑 54 项指标台账窗口；待电科院内网服务总线 `192.168.40.32:20880` 恢复后再重启 `epri-service-bus` 与 `192.168.72.63` 部署。

## Where things stand

- **分支与工作区**：`main` 包含本轮收口提交（`61281f0` 及本交接与状态同步提交），工作区干净，领先 `origin/main`（未推送），无后台任务。
- **管理状态**：`Project route: managed`，[WORKLIST.md](../WORKLIST.md) 活动工作包 `P07` 保持 `active`（国调总线与渐进发布稳定性修复已闭环，`epri-service-bus` 与 `63` 仍暂缓，不强制关闭包）。
- **在线实例状态**：
  - **本机联调**（`127.0.0.1:18001` / `18787`）：`running`（`supervisor_pid=45527`），发布 `20261207-decouple-pub-rev`（`source_sha256=17e9265b...`），70 工具，`policy_preserved=true`，双 `/health` HTTP 200。
  - **`66` 三区试用**（`192.168.72.66:18007` / `18793`）：`healthy`，镜像 `data-gateway:1.1.0-20261207-sanqu-trial-amd64`（`source_sha256=f215be33eac03f38e7a28ae7e5675333022bc635b1f722041a680bc4224c8096`），实例 UUID 保持 `c05b4dbd-3a0d-44a8-b0fe-b9f1cc510da6`，33 工具仅发布 `epri-national-dispatch-bus`，`catalog` 返回 `views_revision`、`verified_view_summary`（`total_verified=4`）与 20 项 `view_search_aliases`，携带初始版本绑定调用 `contracts` / `list_slice_views` / `check`（`changed=false`）全通过。
- **已验证测试**：
  - 定向验收（`test_progressive_discovery.py`、`test_semantic_slice_v2.py`、`test_derived_trial.py`、`test_dynamic_slice.py`）：**47 passed**（74.45s），含单任务连续 `save_slice_view(A) -> save_slice_view(B) -> list_slice_views -> contracts -> run_slice_view -> check` 与新增平台工具仍触发 `publication_changed` 守卫验收。
  - 核心回归（`make test-fast`）：**246 OK**（5m45s）；容器构建期 `.venv/bin/python -I -m data_gateway.release_check` 通过（`registrations=23, tools=102, national_provider=6/26`）。

## What this session delivered

- **`51d3e32`**：
  - `src/data_gateway/progressive_discovery.py`：`Snapshot.revision` 移除 `verified_view_summary` 与 `views_revision`；`Snapshot.catalog()` 在保留 `verified_view_summary`（兼容 Capstone 键白名单）基础上，顶层独立附带 `views_revision` 与 `view_search_aliases`。
  - `src/data_gateway/server.py`：`progressive_snapshot()` 改用 `manager.platform_publications(())` 保持 `list_slice_views` 契约与 `summary_revision` 静态稳定，通过 `view_search_aliases=view_terms` 传入 `Snapshot`（保留 `list_tools()` 兼容旧路径）。
  - `tests/test_progressive_discovery.py`、`tests/test_semantic_slice_v2.py`：更新耦合断言并新增单任务连续保存验收用例 `test_save_slice_views_preserves_progressive_publication_revision_within_task`。
- **`61281f0`**：更新 [2026-12-05-sanqu-trial-18007.md](../releases/2026-12-05-sanqu-trial-18007.md) 与 [JOURNAL.md](JOURNAL.md) 的 2026-12-07 升级与验收记录。
- **双端部署**：完成本机联调 `20261207-decouple-pub-rev` 冻结部署与 `66:18007/18793` `1.1.0-20261207-sanqu-trial` 升级（原 `compose.yaml` 备份为 `compose.yaml.20261206.bak`）。
- **外围性能诊断（只读实测，未改代码）**：
  - 实测 `192.168.72.69` 四端口：`16804`/`8012`（`dsv4`）底层前缀 KV 缓存已生效（39.5K 改首字符对照 `7.53s -> 2.41s -> 7.26s`，158K `24.6s -> 4.9s`），仅 `usage.cached_tokens` 误报 `0`，瓶颈在 Decode `21–33 tok/s` 与 `~1.4s` 固定开销；`18804` 未监听；`8011`（`qwen3.8-27b`）单副本 Mamba Radix Cache 命中率 99.9%–100%（131K 加速 `223.7×` 至 `0.59s`），但被 nginx 7 副本无状态轮询拉低至 10 轮累计命中率 `10.2%`。
  - 在 `commercial-deepseek-flash` 与本机 `127.0.0.1:19090`（`qwen4-35b-a3b`）完成 A/B 实测：同会话中途将 reasoning 从 `low/none/disabled` 切到 `high/enabled` 会 100% 击穿 KV 缓存并诱发总结轮代偿性暴思考，总耗时反慢 15%–65%。

## Next steps (immediate, action-level)

1. **Capstone 端到端复验**：连接本机 `http://127.0.0.1:18001/mcp` 或三区试用 `http://192.168.72.66:18007/mcp`，验证单任务内连续 `save_slice_view` + `list_slice_views` + `run_slice_view` + 合约加载不再报 `gateway_publication_changed`，并按[指标核对台账](../integration/2026-12-02-capstone-metric-audit-checklist.md)复跑业务窗口。
2. **待电科院内网服务总线恢复后**：探测 `192.168.40.32:20880` 的 `ConModel`/`OrgModel` RPC 恢复响应后，补齐 `epri-service-bus` 真实取数、切片视图 V2 适配与 `192.168.72.63` 新端口实例部署。
3. **中长期工程清理（可选）**：Linux `dmPython` 语句级超时与连接池、三份数据库驱动抽取共享包、`slice_tools.py` 细分、44 个重导出 shim 下线、工作台前端 DOM 改造，以及主仓 P07 前旧测试清理。
4. **状态目录维护（可选）**：[INDEX.md](INDEX.md) 当前 428 行（超 100 行阈值），可择机运行 `/project-state harvest`。

## Don't go down these paths again (ruled out)

- **勿将运行时切片视图状态重新混入 `publication_revision`**：不要把 `views_revision`、`verified_view_summary` 或动态 `view_terms` 编入 `Snapshot.revision` 或 `list_slice_views` 契约摘要；也不要向 `verified_view_summary` 内塞入新键（Capstone 校验要求键集 `<= {'version', 'total_verified', 'coverage_by_entity'}`）。
- **勿在同一主会话中途切换 reasoning 档位**：`deepseek-flash` 忽略 `reasoning_effort=low/high`（只认 `thinking.type`），且 `disabled->enabled` 与 `qwen4` `low/none->high` 均会 100% 击穿 KV 缓存并引起代偿性暴思考；高低配仅适合用于独立子任务上下文之间。
- **勿触碰既有稳定实例**：不要改动或重启 `192.168.72.66:18001/18787`、`18005`、`national-bus-sdk-bridge` 或 `192.168.72.63`；不再执行 `66` 升级/回退演练。
- **国调口径与宿主机注意**：抽蓄 `30022001`/`00002001` 为双向有符号（正发电/负抽水），`42192001`/`13302001` 实时接口为空；`13052001`/`11032024`/`11032101` 须走 `prepare_national_query` 而非 `PwrgridConMeasure`；`66` 宿主机使用 `docker-compose`（v1）、镜像包内归档名为 `images/data-gateway-linux-amd64.tar`（非 `.tar.gz`）、PATH 无 `python3`。

## Ready-to-paste commands / configs

```bash
# 1. 检查本机联调与 66 三区试用健康与版本
curl -s http://127.0.0.1:18001/health && echo ""
curl -s http://127.0.0.1:18787/api/config | head -c 300 && echo ""
curl -s http://192.168.72.66:18007/health && echo ""
curl -s http://192.168.72.66:18793/api/config | head -c 350 && echo ""

# 2. 复测电科院内网服务总线 192.168.40.32:20880
printf 'status -l\ninvoke com.sgcc.sgsb.service.ConModel.getDataSize("SG_CON_PWRGRID_B", "")\nexit\n' \
  | nc -w 15 192.168.40.32 20880

# 3. 渐进发现与切片核心定向回归
PYTHONPATH=src:tests .venv/bin/python -m pytest \
  tests/test_progressive_discovery.py tests/test_semantic_slice_v2.py \
  tests/test_derived_trial.py tests/test_dynamic_slice.py -q
```
