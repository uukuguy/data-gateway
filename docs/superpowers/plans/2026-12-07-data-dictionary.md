# 数据字典实施计划

设计依据见 [国调与达梦数据字典检索导航设计](../../design/国调与达梦数据字典检索导航设计.md)。

- [x] 从八册 OOXML 原件生成可追溯的 JSONL 标准底库。保存文档 SHA256、正文顺序、表行坐标、原始单元格和空值。用合成回归和八册实际行数验证。
- [x] 为标准表分类，建立对象、表、字段、枚举、约束和关系的结构化清单。为未识别部分生成对账报告。
- [x] 以只读接口生成国调与达梦独立快照，记录分页、身份与采集缺口。建立源内键及标准对照。
- [x] 建立可检索的业务绑定索引。提供可用取数路径并标明多源、冲突和验证窗口。派生规则以源侧声明和实测范围为准，缺少口径的业务保留缺口。
- [x] 接入现有 MCP 渐进发现，验证权限过滤、独立修订及检索到取数的链路。
- [x] 对账全部标准类别、已发布指标与 54 项业务核对项。用 Capstone 回放抽蓄和降温负荷案例，并由源端回执独立核对。

## 本机验证入口

复核八册可读 Markdown 时直接使用原件与文本目录。命令对照单元格边界、前导零、空单元格及非空正文段落。图像和 Visio 图形仍应回到 Word 原件核对。

```sh
.venv/bin/python -m scripts.validate_dictionary_markdown \
  'data/元数据、字典20261207' 'data/元数据、字典20261207/纯文本' \
  > runtime/dictionary/markdown-cell-reconciliation.json
```

使用同一索引构建器加载标准和达梦快照。

```sh
.venv/bin/python scripts/build_dictionary_index.py \
  runtime/dictionary/standards.jsonl runtime/dictionary/standards.sqlite \
  --dameng runtime/dictionary/dameng.jsonl
```

网关启动时通过 `DATA_GATEWAY_STANDARD_DICTIONARY` 指定索引路径。公开达梦快照还需将 `DATA_GATEWAY_DICTIONARY_DAMENG_PROVIDER` 指定为当前实例中与该快照对应的提供方 ID。部署者核对快照所用账号与该提供方开放的 schema 范围。调用使用 `search_gateway_dameng_catalog` 并给出 schema；返回仅代表目录采集时可见。三区试用国调目录已采集。已按发布范围完成目录、绑定和业务用例验收，业务缺口见逐项对照。

三区试用的只读客户端配置为 `runtime/connections/sanqu-trial-18007.json`，对应 `192.168.72.66:18007/mcp`。已核对实例身份并验证国调目录真实源回执。配置保存在本机忽略目录。

```sh
PYTHONPATH=src .venv/bin/python scripts/snapshot_dictionary_national.py \
  runtime/connections/sanqu-trial-18007.json runtime/dictionary/national.jsonl
.venv/bin/python scripts/build_dictionary_index.py \
  runtime/dictionary/standards.jsonl runtime/dictionary/standards.sqlite \
  --dameng runtime/dictionary/dameng.jsonl --national runtime/dictionary/national.jsonl \
  --business-evidence runtime/dictionary/business-evidence.json
.venv/bin/python scripts/compare_dictionary_national.py \
  runtime/dictionary/standards.sqlite runtime/dictionary/national-comparison.jsonl --schema SG_DATACENTER
```


## 实测回执

- 三区试用的字典与取数入口已由 Capstone 回放三个用例。吉林风电历史宽表、山西受阻电力历史宽表和吉林发电有功原生量测各核对 60 个有效分钟值。保留各自的来源、时窗和质量边界。
- 达梦使用本机隔离的 MCP 网关和采集的真实快照，完成 `SG_DATACENTER.SG_CON_PWRGRID_B.ID` 标准与实际字段对照。三区试用仅发布国调提供方。
- 1,240 条国调声明均有逐条对照结果。319 条可提供原生预检，419 条对象与表冲突，459 条缺少范围绑定，43 条表没有对应原生方法。预检候选的实际取数按对象、来源和时窗核验。

- 三区试用逐页复核 1,240 条国调指标声明，并按用例编号逐条比对 54 项历史证据。该检查验证发布内容，实时取数由各用例的源端回执证明。
