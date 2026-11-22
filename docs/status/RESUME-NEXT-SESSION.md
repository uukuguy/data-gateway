# Next-Session Handoff

> Updated: 2026-11-22 18:50. End of session.

## TL;DR

- 评审确认的代码缺陷已在工作区修正，未提交、未推送、未部署。
- 相关测试 88 项通过，另有 8 个子测试。完整回归未跑，不能声明全量通过。
- 本地 tag v1.1.0 仍指向 60ab29f。P07 整体、真实团队接入和 Capstone 联合验收仍开放。

## 当前状态

- 分支 main。HEAD 60ab29f，与 tag v1.1.0 相同。本次没有新提交。
- 已部署实例保持原版本。源码版本不是运行实例版本。
- 路线仍为 managed。工作清单是 docs/WORKLIST.md。P07-R1–R4 已完成。P07 整体未关闭。
- 架构文档仍写 serverInfo.version 0.1.0。CURRENT-STATE 仍把国调提供方写成 7 日上限和 split_long_range。这两处文档漂移本次未改。

## 本次交付

工作区修正，没有提交：

- 无时区文本按北京时间比较：providers/grid-database/src/grid_database/database/drivers.py。
- 未知映射字段继续作为参数错误抛出：providers/grid-database/src/grid_database/database/access.py。
- 绑定不可用在时间解析阶段返回 unavailable：src/data_gateway/default_toolsets/shared.py。
- 记录查询钉住进入时的绑定。能力发现报告当前绑定：providers/grid-database/src/grid_database/toolsets/table_access/operations.py。
- 模型任务保存进程启动标记。PID 复用时旧任务中断。关闭不等待正在运行的构建。其他绑定目录中的任务仍可读取：src/data_gateway/network_models.py。
- 总线 SQL 的 tablenameeng 使用 FROM 表：providers/epri-service-bus/src/epri_service_bus/bus_query.py。
- 一次锁定的统计缓存读取不再丢弃 SQLite 文件。月缓存年龄不随系统时钟回拨变小：src/data_gateway/cache.py、src/data_gateway/monthly_cache.py。
- 目录数值条件拒绝不能精确往返的整数：src/data_gateway/assets/database-catalog.html。
- 新增 tests/test_reviewed_defects.py。绑定、总线和模型测试有对应调整。

## 验证

通过：

`.venv/bin/python -m pytest tests/test_reviewed_defects.py tests/test_database_binding.py tests/test_network_models.py tests/test_database_series.py tests/test_cache_operation_locks.py providers/epri-service-bus/tests/test_bus_query.py`

结果：88 项通过，8 个子测试通过。

未跑完整回归。v1.1.0 的完整回归仍是中止状态。

## 下一步

1. 等待用户决定是否提交这些修正。未获授权不提交、不推送、不部署、不移动 tag。
2. 若继续测试治理，用详细输出重跑完整回归，保留失败明细。不要把本次专项通过当成全量通过。
3. P07 整体验收继续按 docs/WORKLIST.md 独立管理。

## 不要再走的路径

- 无时区墙钟不是 UTC。北京时间 20:00 应落在当日半开窗口内。前一日 20:00 应落在窗口外。
- 总线 tablenameeng 不能取绑定字典第一项。产物 JSON 会按键排序，别名顺序不能当 FROM 表。
- 一次 SQLite 锁定不能把统计缓存永久切到内存。否则新值写不回旧行。
- NetworkModels.close() 不能等待正在运行的构建。测试清理要在 close() 之后再 executor.shutdown(wait=True)。
- 资源、只读 SQL 和 find_business_objects 本次没有改成调用级绑定钉住。不要把它们算进这批修复。

## 恢复命令

```bash
git status --short
git log -3 --oneline
git rev-parse 'v1.1.0^{}'
.venv/bin/python -m pytest tests/test_reviewed_defects.py tests/test_database_binding.py tests/test_network_models.py tests/test_database_series.py tests/test_cache_operation_locks.py providers/epri-service-bus/tests/test_bus_query.py
```
