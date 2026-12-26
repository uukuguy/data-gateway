# 国调历史单线潮流实验

这批文件只用于离线功能试验。每个算例含一条实际线路和两个端点，取自同一来源、同一分钟的国调量测与冻结 Atlas 关联的总线参数。无演示负荷或典型线路参数。未核定参数单位、接线版本、开关状态和量测质量，不用于运行决策。未进入网关已核验算例目录。

## 打开

在解压目录使用项目 pandapower 环境运行以下代码。文件名中的省网表示线路所属范围。历史日期为 2026-12-20，北京时间。

```python
import pandapower as pp

net = pp.from_json("安徽电网-单线-2359.json")
pp.runpp(net, numba=False)
print(net.converged, net.res_bus, net.res_impedance)
print(net.gateway_quality)
```

使用 impedance 表表达总支路阻抗，避免给缺失的长度赋默认值。送端 ext_grid 只给局部电压参考，受端 load 表达线路端口向外交换的功率。两者都不是实际厂站设备。不能拼接这些线路来推断省网拓扑。原始数据和设备标识只在本机私有包保留。

## 可复核范围

- 文件服务开发手册 v3.3 示例给出 dcloud.common.File 的目录、信息和下载接口，未证明某个目录已提供全网历史文件。文件开通后还需核实格式、模型版本、时区、量测质量和结果类型。
- Atlas 中 SG_CON_SECTION_B 的 8,553 个对象和 SG_CON_SECTION_R_CONSTITUTE 的 14,561 条关系表达输电监视断面。SG_CON_SECTION_H1_MEA_2026 指标 00002001 定义为断面各成员有功功率之和。23 时有 1,537 条该指标记录。section_checks.json 保留 12 个多成员、连续三分钟有变化且成员直接求和与总线差值均小于 0.01 原始单位的例子。仅测试系数 1、方向代码 1001 的同源关联，不依此推定通用符号字典或完整接线。
- 实验选江苏、浙江、安徽、山东、河南、湖北，每省初筛 30 条。23:57 至 23:59 三分钟筛选每省一条，保留全部 18 个算例。index.json 记录测量任务、观测包摘要、原始参数和误差。measured 数组先送端后受端，各项依次为有功、无功、电流和推算线电压。
- 工作假设为平衡三相对称 π 型支路，P/Q 按 MW/Mvar，电流按 A，全线 R/X 按 Ω，B 按 μS。原始参数来自 SG_DEV_ACLINE_P。电流指标 00002401，P/Q 指标 00002001/00002002。两端电压幅值由各端的 1000 × hypot(P,Q) / (√3 × I) 推得，单位按 kV。送端电压幅值及受端实测负 P/Q 进入求解，送端相角仅作局部参考。额定电压来自 Atlas，标幺功率基准取送端视在功率幅值。未把未知开关设为闭合。
- 误差为送端复功率差的模除以实测复功率幅值、受端电流和推算电压的相对偏差。送端 P/Q 也参与输入电压推算，电流和推算电压相关，不能当作独立的状态估计验证。两端量测可能有时差。2% 是功能实验筛选门槛。
- 固定线路和来源，用 22:50 至 22:59 做时间外复验。holdout.json 保留全部 60 项，47 项求解且上述三项偏差最大 1.53%。13 项测得的有功损耗非正，求解前排除。江苏和安徽各通过 10 项，浙江和河南各 8 项，山东 4 项，湖北 7 项。筛选样本不能代表省网整体精度。

## 在项目根目录复现

基于本机 r37 观测库与对应 snapshot.json。采集和复验命令使用已配置的三区总线，只读查询。原始测量批次按查询条件缓存。仅适用于此批次，在其他日期请使用隔离目录。

```sh
.venv/bin/python -m scripts.collect_national_branch_experiment
.venv/bin/python -m scripts.national_branch_experiment
.venv/bin/python -m scripts.check_national_branch_holdout
CHECK_PRIVATE_BRANCHES=1 .venv/bin/python -m pytest -q tests/test_national_branch_experiment.py
```
