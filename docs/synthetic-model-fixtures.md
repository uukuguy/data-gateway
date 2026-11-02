# 合成研究库与业务专项

本库完全从规则生成，不读取、复制或脱敏真实数据。研发服务器离线时也可构建。当前保留原SQLite联调服务，合成研究服务使用独立端口18005（MCP）/18791（工作台），不修改Capstone现有连接。

## 模型目录

统一SQLite含1全国经营区、6区域、6完整核心省、12配套骨干等值省、8独立专项，共33个可发现模型入口。研究模型设备共享身份；专项位于经营区树外。配套省是直接构造的假设骨干等值，不宣称真实降阶等值。

| 核心省网 | 等级 | 变电站 | 母线设备 | 基准计算母线 |
|---|---|---:|---:|---:|
| 青岚 | 小型 | 800 | 4800 | 2400 |
| 澄江 | 小型 | 1000 | 6000 | 3000 |
| 星屿 | 小型 | 1200 | 7200 | 3600 |
| 云岭 | 中型 | 2800 | 16800 | 8400 |
| 锦川 | 中型 | 3200 | 19200 | 9600 |
| 天衡 | 大型 | 5000 | 30000 | 15000 |

研究范围连同配套省共14096站、84576母线设备、42288基准计算母线、37466交流线路。枢纽500/220/110kV，普通站220/110/35kV；区域内部交流互联，全国六个同步区以明确有功传输及损耗等值连接。直流不是换流器动态模型。省级internal_only工况明确切断外部联络，不声称保持原互联运行方式。

八专项：基础潮流9母线、辐射36、多环72、多电压49（含三绕组星形节点）、多岛60、新能源储能120、交直流180、夏季保供360。每套有正常基准、具名变体与可测业务变化。储能SOC独立96步积分，不能以一次AC潮流替代时序验收。均为独立创作模型，不冒称IEEE/CIGRE算例。

旧scripts/build_model_fixture.py六套微型网络仅用于回归，不再作为正式省网规模。

## 业务数据和工具一致性

2026年夏季92天基准、7月15—21日四类变体：高温、检修/通道/新能源受限、储能与需求响应干预、新能源大发低负荷。提供预测、机组可用容量/出力、气象、交换计划/实绩、储能功率/SOC、需求响应、告警等。季节规划数据是声明假设，并非全季逐点AC求解。

原有SG分钟宽表V00..V59、气象、市场输电计划、对象/指标字典使用已有生产适配器；分钟样本由15分钟假设信号零阶保持。设备ID与模型关联，区域/全国逐时汇总不重复计算父子。

通用预测发布时间、输电检修等尚无生产专用适配器，SYN扩展表经原有通用SQL查询，并明确其结构不是已验证的达梦表契约。生产与合成共用MCP工具签名和返回Schema；不替换discover方法，通用scope_catalog_path提供源模型目录。可选synthetic resources只用于开发场景说明和工况分页，正常对象/指标/来源查询无需这些资源。

## 位置与运行

- 完整构建产物：runtime/synthetic-grid-library/suite-v1/data.sqlite。
- metadata.sqlite：逻辑SG_DATACENTER表映射与结构目录，不是另一份业务数据。
- catalog.json：33个模型入口及来源引用；cases/和variants/：显式运行工况。
- business-manifest.json：窗口、字段语义、覆盖边界及离线验收oracle；oracle不经普通MCP业务结果暴露。
- 独立运行实例：runtime/synthetic-grid-library/service-v*/fixture/，缓存、诊断及日志放实例目录，连接发布到runtime/connections/synthetic-local.json。

```sh
# 必须新的空输出目录；quick为CI小规模，research为正式规模。
.venv/bin/python scripts/build_synthetic_suite.py --output-dir /tmp/synthetic-research --profile research
.venv/bin/python scripts/validate_synthetic_suite.py --root /tmp/synthetic-research
# 独立服务；不占用18001/18787联调端口
make synthetic-serve
```

生成与启动采用确定性规范重建校验，不能用自报origin/hash引入非合成数据。数据、参数、工况、缓存版本彼此绑定；禁止复用真实缓存。

## 已有证据与边界

研究6省+6区域+全国×2引擎的26次严格潮流通过；专项基准与变体36次数值和业务效应断言通过。历史报告在model-v1/.cache/calculations/report.json和specialists-v2/.cache/specialist-validation/report.json。报告附输入指纹；后续仅同步区元数据/目录计数/来源校验修订未修改电气输入。历史PyPSA负载率只检查端0，不宣称所有端点热限额均已验证；后续验证器已检查两端。

统一库验收生成.cache/acceptance/business-report.json和summer-analysis.md，经正常Gateway接口核对分钟样本、统计、指标发现、气象和计划；只是确定性研发报告，不是Capstone PPTX端到端验收。

当前缺少2024/2025对照、真实变化的降水和台风事件，不能声称已完成用户最新的三年负荷/天气/台风报告用例。对应调整见superpowers/specs/2026-10-28-research-report-data-contract.md。真实达梦与Capstone报告验收需在获授权的内网环境执行，不上传真实数据或外网模型。
