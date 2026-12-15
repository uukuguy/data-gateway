# P10.3 内网国调 SDK 取数与双语言访问服务实测对照（2026-12-15）

2026-12-15 · 主机 `192.168.72.66`（`worker-6`） · 需求基线 [2026-12-14-bus-access-service-v0.2.md](../integration/2026-12-14-bus-access-service-v0.2.md)

**结论**：已在 `192.168.72.66` 现场主机使用真实国调总线 SDK 完成 **P10.3（内网取数）** 只读对照验证。实测暴露并修复了 `ReflectionSdkInvoker` 两项真实 SDK 差异（Fastjson 非严格 `JSONObject` 键字符串解析、`ServiceResponse.getErr_info()` 错误码提取），修复后通过真实 `BusAccessServer --mode sdk`（Java 客户端与 Python 客户端）与原生 Java 直调逐字段对拍，双端载荷规范 SHA-256 完全一致。**所有真实业务样本、对象标识与请求日志均留存于现场授权目录 `/opt/data-gateway/validation/p10.3-20261215/`（权限 `0700`/`0600`），本仓库仅保留脱敏技术摘要。**

## 一、现场环境与制品版本清单

| 组件 / 制品 | 版本 / 路径 | SHA-256 |
|---|---|---|
| 现场 JRE | OpenJDK `1.8.0_262-b10`（`/usr/lib/jvm/java-1.8.0-openjdk-1.8.0.262.b10-1.el7.x86_64/jre/bin/java`） | — |
| 现场 SDK 主包 | `/root/data-service/measure-data-service/measure-data-service.jar`（204,254 B） | `c0b056c73ed999c60660aafb1ab8cb35578c297bd1109ee3700f8dbc8c7d5a84` |
| ServiceBus / 代理依赖 | `lib/zeus-core-noZookeeper-2.0.4.jar` | `ae11ebfe9c189cee29e5a403d89e17f3b898ac04529f83160cdc5acb6941f8b3` |
| Fastjson 依赖 | `lib/fastjson-1.2.30.jar` | `a8d60b43d571da6b5284e1aa809d4a8950c0eb00fc6056d58cb2ed0de96b6b62` |
| Python 隔离运行环境 | 容器镜像 `data-gateway:1.1.0-20261213-sanqu-trial-r2-amd64`（Python 3.12） | — |
| `bus-access-service-0.2.0.jar` | 76,474 B | `b3ff007d1b8d6bd0403134984b988538fcbd4f68032b2cfbcbffce95a3490366` |
| `bus-access-client-0.2.0.jar` | 36,562 B | `75b0db59b95a5893d802347b0a65e3ba79eef885333f6de668ffaa0086e4cc89` |
| `sgai_bus_access_client-0.2.0-py3-none-any.whl` | 14,980 B | `4ee13601512556488be335f835d0103ea85a05f69e5d9652f7ab204c98669426` |
| 合成操作描述 | `descriptors/acline-dev-measure-synthetic-v1.json`（`0.2.0-synthetic.1`） | 规范 `descriptor_sha256`：`e2ad4f3e02789403070f10633b1edfe1c2d0d7b38697c065289e51b978135a1f` |

## 二、现场 SDK 实测签名与协议发现

1. **实际方法签名**（经现场 `SiteP10Probe --inspect-sdk` 反射核对）：
   - `dcloud.common.proxy.DCloudOutProxy.invoke(ServiceHead, String) -> ServiceResponse`
   - `dcloud.common.api.ServiceResponse` 仅暴露 `isIs_success() -> boolean`、`getRet_body() -> String`、`getErr_info() -> String`（无 `getRet_code()` 方法）。
   - `dcloud.bigdata.measure.DevMeasureHis.AclineDevMeasure(MeasDataRequest) -> com.alibaba.fastjson.JSONObject`。
2. **`ret_body` 非严格 Fastjson 语法与 `getErr_info()` 错误码**：
   - 正常返回（`isIs_success() == true`）时，`getRet_body()` 返回 `java.lang.String`，且 `result` 字段采用 Fastjson 非严格对象键语法（`{"result":{{"sgDevId":"..."}:[]},"code":200,"message":...}`），顶层包含 `result`、`code`（`Integer`）、`message`，**不含完整度协议信号**（服务按约定保持 `completeness="unknown"`）。
   - 无效参数反例（`dataType=99`）实测返回 `isIs_success() == false`、`getRet_body() == null`、`getErr_info()` 以 `"4004:com.alibaba.dubbo.rpc.service.GenericException: ..."` 开头（ServiceBus init `820 ms`、调用 `291 ms`）。
   - 据此加固 [SourceInvoker.java](../../services/national-bus-access/java/service/src/com/sgai/busaccess/service/SourceInvoker.java) `ReflectionSdkInvoker`：严格 JSON 解析失败时反射回退 `com.alibaba.fastjson.JSON.parse(..., Feature.OrderedField)` 并无损采集 `Map`/`BigDecimal`/`BigInteger`/`Long`；从 `getErr_info()` 提取冒号前错误码前缀（如 `4004`）及检查内层非 `200` `code`；在本地 `tests/test_bus_access_p10_governance.py` 增补合成复现用例。

## 三、原生直调 vs `BusAccessServer --mode sdk` 实测对拍结果

在 `192.168.72.66` 使用临时隔离 `BusAccessServer --mode sdk`（`127.0.0.1` 随机端口，启用 HMAC 委托与脱敏 `audit.jsonl`）对两条 `AclineDevMeasure` 用例（15 分钟历史窗 `1781452800000`–`1781453700000`，`dataType=0, interval=1, timeSpace=1`）执行原生直调、Java 客户端与 Python 客户端三方对照：

| 用例 | 原生直调（`call_ms` / `raw_bytes`） | Java 客户端（`elapsed_ms` / `wire_bytes`） | Python 客户端（`elapsed_ms` / `wire_bytes`） | 规范载荷 SHA-256（双端一致） | 结果状态与完整度 |
|---|---|---|---|---|---|
| Case A（实网 `SG_DEV_ACLINE_B` 对象，`00002001`） | `431 ms` / `84 B` | `420 ms` / `657 B` | `85.91 ms` / `656 B` | `ce7f6cc22ae74db35fdfba2cd14b66519f9cd6183848668b08e82fbd3de61b9e` | `ok_empty` / `unknown`（`no_completeness_signal`） |
| Case B（未映射对象反例，`99999999`） | `246 ms` / `87 B` | `220 ms` / `658 B` | `87.38 ms` / `659 B` | `e123e07d7b8c227ff9fdffee3b848075dfb86a05d63f22d748baf3649bc9ad61` | `ok_empty` / `unknown`（`no_completeness_signal`） |

- **逐字段一致性**：Case A 与 Case B 中 Java 客户端和 Python 客户端解包后的类型化载荷完全相等（`code` 保留 `int64: "200"`，`result` 保留条目结构与空数组），与原生直调原始 `ret_body` 语义一致。
- **审计与隔离核查**：`audit.jsonl` 记录 4 条条目（`status=["ok_empty"]*4`、`completeness=["unknown"]*4`、`source_calls=[1]*4`），不含任何令牌、委托密钥或业务载荷；测试结束后临时 `BusAccessServer` 已停止，既有 `national-bus-sdk-bridge`、`18001`/`18787` 与 `18007`/`18793` 全程健康未受影响。

## 四、尚待条件（不超前宣称）

1. **生产操作描述冻结**：本次实测的 `SG_DEV_ACLINE_B` 样本与未映射反例在所测 15 分钟窗内均返回空集（与先前 [指标台账](../integration/2026-12-02-capstone-metric-audit-checklist.md#2026-12-06-国调全量实测核对与-54-项逐项回填s01s10--q01q44) 记录一致）。待取得 AKG 选定生效业务程序的真实调用样本及非空对象/窗口后，再核准 `dataType`/`interval`/`timeSpace` 合法组合、非空返回点结构、`4004` 等现场错误映射，并冻结 `maturity="production"` 操作描述。
2. **AKG 联合验收**：待 AKG 基于交付包移除原应用 JAR 完成独立业务对拍、盲测、权限等价与 S07 签认。

## 五、AKG 联合复验反馈与 66 清单补充归档（2026-12-15）

1. **AKG 本轮联合复验已打通合成工程链路**：
   - AKG 核对 `bus-access-p10-v0.2.0` 11 项文件大小及 SHA-256 全部一致；Python、Java 独立客户端各完成 3 个回放与 8 个模拟场景验证。
   - 基于增强版 GOAS 五个 JAR（保留全部原类，新增 `LineReport.window -> LineAnalysis.returned -> LineRepository.records -> LineReader.read -> DevMeasureHis.AclineDevMeasure` 调用链，业务入口由 10 增至 11），在移除原应用及厂商 JAR 后通过独立客户端与 Data Gateway MCP 完成“线路窗口返回记录数”调用链验证：正常调用自动签发委托并返回 5 条合成记录，越权与运行中撤权均拒绝且零新增源调用。
   - 对 66 现场留存的两组 8 参数样本回放一致，均返回 0 条且 `completeness="unknown"`。
2. **明确保留的未关闭边界（生产等值性仍待非空样本）**：
   - 增强 GOAS 业务逻辑复用合成应用源码且适配器由实验代码实现，**尚未验证 AKG 从任意业务 JAR 自动转写的能力**。
   - 当前最大缺口仍为**非空真实业务样本**（两轮空返回无法确认量测点结构、窗口端点语义与实际业务计算）。操作描述继续保持 `synthetic`；待取得真实业务应用及非空窗口后，再执行原应用同窗对拍、盲测、授权审计等价验证与 S07 签认。
3. **66 现场新版清单补充归档（保留原取证目录不动）**：
   - 响应 AKG 反馈，原始取证目录 `/opt/data-gateway/validation/p10.3-20261215/`（及其内首次上传预构建 `manifest.json`，SHA-256 `7150859093d885e080a6003ec0fb052636977d1f693a9ba5b97394070744b4fa`）保持原样未修改。
   - 已在 `192.168.72.66` 同级新增受保护补充目录 `/opt/data-gateway/validation/p10.3-20261215-manifest-supplement/`（`0700`/`0600`），写入新版 `manifest.json`（SHA-256 `9ec7c9b0feee4b8e1347c7a808e41eb1e4c890ace6604ab0ae8079948c1e9323`）及 `README.txt`，并已逐项校验原目录内全部 11 份实际留存交付物与新版 `manifest.json` `11/11 MATCHED`。
