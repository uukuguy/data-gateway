# Live Session Checkpoint

> Updated: 2026-12-08 18:03 CST. **Session remains active.**

## Capstone 执行链优化

- P07 网关侧已接入短窗口同步执行、长轮询、结果内联、本地大分页、同步导出、批量目录检索、联合元数据与一步切片保存。国调生成契约与源码已核对。
- 执行链扩展回归 248 项通过，末轮指导及切片回归 51 项通过。当前为本地验证。
- 单任务大 IN 分片适用于一个明细筛选条件。模型列表过滤支持字符串等值条件，省略 domain 时按已登记表映射。
- 这些改动与上一轮未提交字典实现共用工作树。联合检索依赖该字典实现。下次发布前先划定提交范围，再用同一组 Capstone 指令复测工具往返和耗时。

## 字典交付基线

- 网关字典已按约定范围验收。八册 Markdown 逐单元格核对了 69,059 行表格，并确认 6,483 段非空正文的顺序。
- **三区试用 `192.168.72.66:18007`** 运行 r13。线上核对了 1,240 条国调指标声明、54 项业务证据和 97 条物理表导航。Capstone 抽蓄与降温负荷回放通过。
- **本机联调 `127.0.0.1:18001`** 运行 `20261207-gateway-dictionary`，与三区试用使用同一字典修订。原有 70 个工具保留，新增 5 个字典入口。标准字典已实测，本机国调目录入口返回 `dictionary_source_unavailable`。达梦中文检索已在隔离的 `SG_DATACENTER` 配置验收。

## 字典交接时的工作树与部署范围

- `main` 当前 HEAD 为 `a7ea07c`。审阅草稿前，工作树有 8 个已修改文件、21 个未跟踪文件，包含字典实现、校验脚本和交付资料。本轮变更尚未提交。
- `docs/WORKLIST.md` 中 P07 仍为 `active`。字典交付已收口，源数据与正式业务口径的缺口按 54 项对照表保留。`epri-service-bus` 与 63 新实例仍暂缓。
- 下次先核对工作树并划定字典交付的提交范围。若继续 Capstone 验收，本机 `18001` 用于标准字典，三区试用 `18007` 用于国调指标导航和源端取数。

## 证据与复核入口

- `docs/design/国调与达梦数据字典检索导航设计.md`
- `docs/design/国调字典54项业务验收对照.md`
- `docs/releases/2026-12-05-sanqu-trial-18007.md`
- `runtime/dictionary/sanqu-trial-all-metric-publication-r13.json`
- `runtime/dictionary/local-integration-dictionary-acceptance.json`

```sh
git status --short
git log --oneline -5
.venv/bin/python runtime/dictionary/check-local-integration-dictionary.py
```
