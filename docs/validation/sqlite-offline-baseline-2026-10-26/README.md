# SQLite 当前业务范围离线开发基线

2026-10-26，收口通过。源达梦是电科院构建的业务汇集库，并非完整实时运行数据源；验收目标是支持现有网关业务的离线开发和验证，不是全库镜像或计算工况完整。

## 基线

- 路径：runtime/sqlite/offline-baseline-20261026。
- 1,131表、301,118,547行；身份见manifest.json。
- 最后补齐SG_ORG_MAINTORG_B共583行，六业务字段ID/NAME/NAME_ABBREVIATION/PARENT_ID/OWNER/DISPINDEX。不导出地址、电话、邮箱等非必要字段。
- 原快照均保留；只读输入、独立合并；跨批次不保证同一事务时刻。

## 有限验收

1. 静态提取当前实现51项字面表引用：具体表或年度族均有对应表。年度族存在不等于所有年度均覆盖，具体窗口仍由工具返回覆盖缺口。
2. 这些表在SG_META_PROPERTY_DIC中的221条字典/身份绑定均有目标表；不宣称所有任意目录表的关系已经完整，也不保证每个引用ID都存在。
3. 8张关键字典（状态、断面符号、SR逻辑/属性/公式/限额类别、量测类型）的完整业务字段内容与当前达梦一致，共465行。
4. 电网目录、线路R/X参数、断面成员、断面限额、检修机构各抽5行，两后端统一查询路径结果一致。抽样不是全表逐值校验；新增表另有导出SHA及实际行数验证。
5. 独立SQLite HTTP MCP启动、50工具发现、7范围模型列表及真实表查询通过。未运行重CI。

对应证据：implementation-dependencies.json、binding-closure.json、dictionary-parity.json、business-parity.json、http-smoke.json、supplement-verification.json。

## 运行与发布

源码SQLite配置和本机联调发布20261026-04引用此基线。本机联调正常联网保持达梦，断网使用`make integration-offline`；自身研发使用`make development-offline`。连接JSON不变，应用切换后重新连接并刷新工具。

远程联调仍为达梦，未上传SQLite数据，未因本轮本地基线更新自动发布远程版本。

## 不阻塞收口的边界

实际运行列缺失、事件仅单日且存在冲突/设备映射缺失、部分断面条件缺失与公式占位，属于源端覆盖/数据质量或待适配问题，见../live-operating-inputs-2026-10-26/README.md。七范围注册不表示七个可计算模型。

后续仅在新增业务需求、依赖变化、实际查询发现遗漏或源侧约定刷新时增量核查补导，不再泛查全部未导入声明。
