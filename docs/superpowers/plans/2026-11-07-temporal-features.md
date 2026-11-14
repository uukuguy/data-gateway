# 时间特征：滚动、持续时间与积分

用户批准的下一切片。客户端负责研究，provider只实现有口径、有预算、可恢复的确定性数据算子。

## 接口与口径

新增calculate_measurement_features(dataset_refs,options)，options为rolling/duration/integral判别联合。新增prepare_measurement_features(dataset_refs,options,max_total_rows)，沿用start/advance/get/cancel任务。六组30工具，不另建provider。直接计算最多5万输入行；检查点任务最多128不重叠制品/100万行，每页保存结果和状态，最终返回页引用索引与对象摘要，不拼全量原始数据。

- rolling：window_seconds须为采样步长整数倍，最多10000槽；窗口含当前样本，完整连续且全有效时才输出mean/min/max/人口标准差。缺口清空跨缺口缓冲。总缓冲最多10万槽、对象最多5000。
- duration：阈值比较gt/gte/lt/lte，必须显式sample_semantics=left_hold；仅有效样本代表[t,t+step)且不得超出所属请求窗口。缺测终止事件，保留左/右删失边界，不以未知当正常。
- integral：必须显式left_hold或trapezoid；已知功率单位W/kW/MW/GW对应Wh/kWh/MWh/GWh。梯形只连接相邻有效点，不跨缺口，不推最后一个端点；left_hold只覆盖有样本的槽。返回已观测积分、已覆盖秒数及未知秒数，部分覆盖不冒充完整电量。

相同来源/指标/单位/步长/原始周期，不重叠窗口；重复坐标拒绝。输入已有缺口继续披露，缺测不补0，不插值。任务每步一个制品，可在分片边界延续连续窗口/事件/积分；状态与输出页引用/指针一并提交，中断前未提交的分片只重算本地，不双计。每片受原Store/时间/输出预算约束。

## 验收

先写失败测试，覆盖手算、未知单位拒绝、缺口/非法值/重复、跨时区/右开窗口、拆分等价、分片后恢复/取消、不重复累计、超预算、schema及MCP调用。先完成源码及安装包验收，再沿固定配置部署入口更新本机；不访问内网，不更改提供方开关，不重建缓存。
