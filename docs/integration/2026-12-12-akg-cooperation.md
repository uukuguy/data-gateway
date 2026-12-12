# AKG 与 Data Gateway 首次协同验收

2026-12-12 · Data Gateway P07（实现 `fcc6bb9`） · AKG 0.1.0（仓库提交 `503fb8e`） · Capstone 客户端所在提交 `3f62f820`

**结论**　三个项目已通过隔离 MCP 的知识发现与只读调用演练。S07 的真实业务规则、历史清单及权限映射待取证。现有本机联调仍为 `20261212-p07-4368e1b`，没有安装 AKG 或测试提供方。

## 一、研发分工

| 项目 | 本次交付 | 变更时应复验 |
|---|---|---|
| application-knowledge-gateway | 独立仓库、wheel、S07 知识卡、注册适配器、离线比对与 Java 调用点定位 | 知识修订、契约、拒绝过期版本、样本对拍与未决项 |
| data-gateway | 注册入口复用、受控读取 v1、双仓测试入口、本机 Capstone 字典基线 | 发布可见性、收窄授权、依赖契约、执行预算、重启及原生调用 |
| capstone | 使用现有 DataGatewayMcp 验证渐进发现和真实客户端调用。未修改客户端 | 复测工具选择、授权目录和结果消费。完整智能体盲测需另行开展 |

两仓位于 SGAI 下，分别维护版本和工作包。网关的常规构建与测试无需检出 AKG，AKG 的运行包无需安装 Java 或导入网关源码。离线分析器、原始应用和演练夹具不进入网关。

## 二、复验入口

在 data-gateway 根目录执行。需要可用的网关开发环境和相邻 AKG 仓库。可设置 AKG 和 CAPSTONE_SRC 覆盖默认位置。

```sh
make test-akg
make evaluate-capstone
```

- `make test-akg` 在临时目录安装 AKG wheel，使用隔离网关与 MCP 内存会话。存在 Capstone 源码时，另开带临时凭据的回环端口，调用真实客户端。确认日志包含 `Capstone HTTP discovery` 才能认定这一步通过。未使用现场业务数据。
- `make evaluate-capstone` 使用本机原有私有连接文件，目标限定为 `http://127.0.0.1:18001/mcp`。只执行渐进发现与标准字典检索。输出不含凭据和原始行。此命令需本机联调运行和 Capstone 客户端源码。
- 独立验证在 application-knowledge-gateway 运行 `make check` 和 `make test-analyzer`。后者需要 JDK，仅编译合成示例并读取字节码。

## 三、知识与读取契约

正式 AKG 注册只提供 `describe_application_knowledge`，输入为 `{"unit":"S07"}`，可附带 `expected_revision`。返回候选对象、依赖、待核条件、证据引用及修订。成功读取时仍显式返回 `executable=false`。摘要变动后应重新发现，旧注册与新包不匹配时拒绝绑定。知识卡中的候选名称仅供导航。

[受控读取 v1](../../src/data_gateway/controlled_read.py)是提供给可信本地 Provider 的进程内接口。外部客户端没有新增通用转发工具。以下代码说明适配器如何绑定一个已审核的读取依赖。

```python
from data_gateway.controlled_read import ReadBinding, composed_read

def build_handler(approved):
    @composed_read(ReadBinding(approved.name, approved.provider_id, approved.revision))
    async def read_inventory(read, business_date):
        return await read({"business_date": business_date})
    return read_inventory
```

1. 依赖的完整工具名、Provider ID 和 tool_contract_revision 由受信任的版本配置给出。不得从用户参数接收或在每次调用时自动追随最新修订。示例中的参数需按实际子工具输入契约适配。
2. 网关在父请求中绑定运行代际和当前授权。子调用前校验发布范围、身份、契约修订及只读、无破坏、封闭世界声明。禁止调用另一个组合入口。请求结束后读取回调失效。
3. 父子调用共享截止时间、子调用次数及行数和字节预算。原生访问计数依赖底层提供方接入 `source_read`。行数和字节数按网关收到的结果核算，不能代替源端扫描限制。
4. 预算不足、权限或契约变化会停止执行并报告未完成原因。适配器仍需保留正常业务回执中的 partial、缺口、游标和任务引用。工具级授权不能自动证明与原应用的行级权限等价。本接口仅面向已审核的本地代码，不隔离任意 Python 代码。

## 四、验收记录

| 观察点 | 实测 |
|---|---|
| 原联调基线 | Capstone 接纳 76 个工具，断面、直流系统和交流线路三个表名的字典命中分别为 1、1、2。1 次批查与 3 次逐词查询的内容和续页位置一致 |
| 知识卡 | 隔离实例能够发现 S07，旧知识修订被拒绝。只读取知识卡不触发底层数据读取 |
| 正向合成对拍 | 固定两条虚构线路，独立计算方向和有效期，得到 sample_match。该规则仅存在于 AKG 测试目录 |
| 反向合成对拍 | 两份清单条数相同，识别出 X1 状态差异、X2 缺失和 X3 新增 |
| 授权及依赖 | 仅有 AKG 权限时停止读取。仅有合成源权限时知识卡不可见，原生查询可用。更改依赖描述并重建实例后，旧绑定在取数前停止 |
| Java 定位 | 精确匹配合成方法、直接调用者及上游两层封装，排除不同参数重载与字符串假命中。尚未提取真实应用规则 |

这里测试的是客户端协议与确定性实现。尚未测量模型选择正确率、Token 消耗或端到端任务成功率。两种工具路径都使用合成样例，不能据此估计生产收益。

### 构建复现

网关实现文件在干净目录执行 `make test-all`，根测试 1,431 项、另有 173 个子测试通过。执行清单中包含 14 项受控读取测试。测试客户端出现一条已有的 Starlette 弃用提示。两个独立服务、提供方及三个网关相关发行包验证均通过。

对 AKG 提交做干净导出后，11 项知识与演练测试、2 项离线分析器测试通过。另建空环境，按 Data Gateway 锁文件同步依赖，安装网关 wheel，用该环境的隔离解释器加载 AKG wheel。两份非可编辑安装包通过同一套跨仓验证。AKG wheel 内容经核对只含 akg 包、知识卡及发行元数据。

## 五、下一阶段

原应用资料稍后提供。AKG A03 将登记应用和配置摘要，定位总线调用，核对取数与结果组装分支。网关 P07 同时核对候选来源、版本和访问范围。取得同日清单后逐字段比较，再使用保留日期和区域盲测。真实执行入口仍须经过权限映射、无未解释核心差异和业务签认三项检查。详见[产品演进路线](../architecture/2026-12-12-data-gateway-product-roadmap.md)。

## 六、P07 网关侧扩展　多步只读调用

网关提供可选的 `composed_reads`。已有 AKG 适配器仍可使用 `composed_read`。两个接口都限于经过审核的本地 Provider。此次扩展没有新增公开 MCP 工具，也没有改动常驻实例。

以下示例使用合成工具。发布配置须给出两项经审核的精确修订。客户端不传工具名、依赖别名、版本或凭据。

```python
from data_gateway.controlled_read import ReadBinding, composed_reads


def build_report(directory_revision, inventory_revision):
    @composed_reads(
        lookup=ReadBinding("directory", "catalog", directory_revision),
        items=ReadBinding("inventory", "fixture", inventory_revision),
    )
    async def report(read):
        directory = await read("lookup", {})
        if directory["status"] != "ok":
            return directory
        return await read("items", {})

    return report
```

| 阶段 | 网关行为 |
|---|---|
| 发现 | 父工具修订包含依赖别名、工具名、Provider 和契约修订。更换固定依赖后，客户端应重新发现并绑定。 |
| 预检 | 进入适配器前、每次读取前和返回前，检查全部依赖的可见性、授权、只读声明、来源身份及修订。第二个来源不符合要求时，首个来源也不会开始读取。 |
| 执行 | 按顺序调用，可重复使用别名续页。每次调用共用请求截止时间、次数、行数和字节预算。禁止并发读取、组合嵌套和请求外复用。原生调用计数仍要求源适配器接入 `source_read`。 |
| 返回 | 适配器返回结构化字典，输出契约须允许 `provenance.controlled_reads`。只有每个别名至少成功调用一次且所有步骤均为 `ok` 时，父工具才能返回 `ok`。适配器应主动保留缺口、游标和任务引用。 |
| 停止 | 授权、修订或预算检查失败时，平台返回 `partial`，读取 `gaps[].reason` 和 `data.usage`。停止回执不携带先前的业务行。重新发现后须核对依赖，禁止自动追随新修订。 |

**证据核对**　对正常返回的每个子回执，网关在适配器处理前计算 SHA-256。输入为完整结构化回执按键排序、无多余空白、UTF-8 编码的 JSON，可用 `data_gateway.progressive_discovery.fingerprint` 复算。父回执按调用顺序记录 `step`、`alias`、`name`、`provider_id`、`tool_contract_revision`、`status` 和 `response_sha256`。摘要包含回执中的时间和请求标识，不能用来比较不同请求的业务值。证据列表不复制入参和业务行。该接口提供随响应交付的证据，不提供持久化回放或跨源事务快照。

**网关独立验收**　执行 `.venv/bin/python -m pytest -q tests/test_controlled_read.py tests/test_platform_execution.py`。隔离 MCP 客户端先发现工具，再按顺序读取两个合成来源。以新来源契约重建网关后，旧绑定在首读前停止。更新绑定后父工具修订变化，收窄授权仍会阻止首读。另测跨步骤预算、失败被捕获、部分结果和游标保留。真实应用对拍、行级权限等价性、AKG 对多步接口的采用及现场部署均需另验。

## 七、受控读取工具的发布准入与回执

**范围**　网关检查已注册的本地适配器与候选实例的工具契约是否兼容。支持单依赖 `composed_read` 和多步 `composed_reads`。只有按当前策略启用、配置就绪且提供方已上线的组合工具才进入检查。知识卡、普通数据工具和手动停用的工具保留原有发布规则。注册文档的语法预览不执行此检查。

### 发布流程

1. 启动、导入、回滚或调整开关时，网关根据候选配置构建运行目录。准入检查只读取注册声明和契约快照，不调用来源。
2. 父工具必须在本地执行。父工具和每个子工具都须声明只读、无破坏、封闭世界。子工具必须已经发布且不能再调用组合工具。网关逐项比较完整工具名、提供方和精确契约修订。
3. 网关从候选发布目录移除不兼容的组合工具，保留注册和启用策略。可见工具集合的变化可能改变其他来源的候选引用，网关会重新检查剩余组合工具。管理员可以正常停用来源。恢复来源或更新绑定后，下一次构建会重新检查。
4. 普通客户端通过发现目录确认可用工具。旧调用若命中被暂缓的工具，网关在派发前停止，返回未执行和原因。带旧版本绑定的请求可能更早被版本检查拒绝。每次执行时仍按当前调用方权限、运行代际和预算检查。

### 管理端核查

在已有管理连接上向 `POST /admin/toolsets` 发送 `{"action":"catalog"}`。查看 `published_tools` 和 `read_admission.tools[工具名]`。开关变更或导入成功表示管理操作已生效，具体组合工具能否调用取决于准入结果和当前授权。无候选组合工具时省略 `read_admission`。

| 字段 | 解释 |
|---|---|
| `schema`、`revision` | 格式为 `controlled-read-admission/1`。修订为 `tools` 的规范 JSON SHA-256。 |
| `source_accessed` | 准入检查固定为 `false`。 |
| `registration_id`、`registration_version`、`provider_id`、`parent_revision` | 候选组合工具的注册身份、声明版本、提供方和工具契约修订。 |
| `status`、`reason` | `admitted` 表示允许发布，`held` 表示暂缓。原因包括 `invalid_composition`、`source_not_published`、`invalid_read_dependency`、`source_contract_changed`。 |
| `dependencies` | 每项含别名、工具名、预期与实际的提供方和修订、失败原因。未发布来源的实际值为空。 |

管理端 `verify_tool` 对已准入组合工具走同一受控执行路径，**会读取数据**。未发布组合工具拒绝验证。只核查兼容性时使用 `catalog`。

实例的 `contract-publication.json` 保存当前准入回执。回执与契约时间戳共用原有发布事务，激活失败时一并恢复。仅暂缓工具的私有回执变化会保留公开契约时间戳。运行目录和回执均从候选配置重新计算，历史回执不授予访问权限。

**验收边界**　合成实例覆盖新旧两种适配器、依赖换版、停用和恢复、管理验证、受限调用及写盘失败后的恢复。准入回执只能证明声明兼容，不能证明软件制品签名、业务规则签认、来源在线、行级权限等价或历史结果一致。S07 仍需按第五节验收。
