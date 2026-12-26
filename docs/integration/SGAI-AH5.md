# SGAI-AH5 · 安徽五站 500 kV 交流潮流实验

C 级站级等值，2026-12-18 12:38 北京时间，来源 0021990100。敬亭、河沥、官山、广德、鼎盛五座变电所按站合并母线，保留 8 回线路和 28 个实测定功率端口。古泉换流站位于范围外，跨界线取本侧量测。主变仅取高压侧端口。负负荷表示向网内注入。敬亭以实测母线电压均值定压，承担剩余不平衡。该平衡功率是求解结果，不能当成实测发电量。

解压后使用 pandapower 3.4.0 打开 SGAI-AH5.json。ah5.json 是证据和参考结果，包含设备原码、实测值和逐端误差。

```python
import pandapower as pp
net = pp.from_json("SGAI-AH5.json")
pp.runpp(net)
print(net.converged, net.res_ext_grid)
print(net.res_line[["p_from_mw", "q_from_mvar", "pl_mw"]])
```

用于基准潮流复算、潮流方向及固定边界下的灵敏度实验。开关初态、分母、并联补偿、热限和外网响应未核实。无独立机组调度模型。禁止据此判定实际过载、N-1 安全或调度可行性。模型收敛不代表历史状态已还原。未对原始量测作平差。逐端误差为计算值减实测值。

## 复算基线及网关接入

参考潮流的最大端点有功绝对误差为 18.64 MW，最大无功绝对误差为 169.87 Mvar，最大站电压绝对误差为 8.70 kV。敬亭平衡点为 −79.43 MW、−253.73 Mvar。无功偏差较大，不适用于无功补偿配置或电压越限判定。

网关挂载匹配的观测库后，用 list_national_grid_cases 查询 case_kind=station_equivalent、grid=SGAI-AH5。用 get_national_grid_case 指定同一系列、purpose=open、engine=pandapower 和目录中的 expected_case_id，再用 read_national_grid_case 读取 native.artifact。power_flow_ready 为 true，real_power_flow_ready、injection_verified 和 thermal_rating_verified 均为 false。

本地重建命令为 `.venv/bin/python -m scripts.build_ah5`。需要同一 Atlas、AH16 第二版候选及私有量测归档。原始生产数据与生成文件只保留在受控目录。

## v2 五个历史断面

v2 压缩包使用 SGAI-AH5-HHMM.json 文件名。上方示例中的文件名请替换为 SGAI-AH5-1238.json 或以下任一时刻。ah5-day.json 包含五组证据和参考结果，comparison.csv 为复算对比表。省网负荷仅用于选时，线路损耗为模型内 8 条线路的求解结果。

|北京时间|场景|省网负荷 MW|网内有功损耗 MW|平衡点 MW|最大端点有功误差 MW|最大端点无功误差 Mvar|
|---|---|---:|---:|---:|---:|---:|
|06:03|日谷|41980.37|18.57|−51.13|12.71|157.15|
|08:28|早间爬坡|52377.58|18.43|−57.74|12.78|164.25|
|12:38|午间日峰|59559.06|21.51|−79.43|18.64|169.87|
|14:14|午后回落|54101.10|23.06|−40.49|18.42|168.78|
|18:47|晚峰|54806.56|15.82|−53.09|23.24|167.10|

每个新增时刻使用 35 个线路端和 9 个主变高压侧端口的 P/Q，以及 10 个母线电压，按同源同分钟逐项核对。网关返回 row_identity_unverified，本地检查设备、指标、来源、时标和唯一性。未独立验证遥测物理身份。固定同一站级网架比较，不据此推断当日开关无变化。日峰基线的误差只适用于 12:38。

挂载 ah5-day.json 后，按 history_at 指定带时区时刻，例如 2026-12-18T18:47:00+08:00。未指定时刻和 case_id 时仍打开日峰。使用本地缓存执行 `.venv/bin/python -m scripts.build_ah5_day` 重建 v2。
