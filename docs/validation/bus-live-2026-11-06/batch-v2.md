# 真实批量与特征验证

66 gateway 上单并发执行 3 次源 fetch，两个设备批次各使用两个历史成功对象、同一方法和指标，窗口均为 15 分钟；特征请求保留历史成功的原窗口。请求、引用及结果仅保留在内网卷。

- 母线和变压器批次均在单次源请求返回两个对象各 15 行，无失败分片。质量结果每对象 count/expected 均为 15/15，coverage 1，invalid、duplicate、offgrid、conflict 均为 0。
- 特征请求返回 31 行；质量结果为 row_count 31、coverage null，数据集标识 `source_features`，没有按标准序列计算时间覆盖率。
- 三次 fetch 均为 partial，数据集元数据均记录 `source_unit_not_provided`；不能据此确定业务单位。
- `max_chunks=1` 三次均一次完成，`next_offset` 均为空，因此没有实际续取，不能声称续取已通过。两个对象的 15 分钟窗口未触发分页；本次没有扩大窗口或对象规模来强造分页。

## 隔离进程真实源续取

使用当前配置建立独立 Investigation + Store 进程和独立状态目录，仅将该进程的 `max_output_points` 从生产配置 5000 降至 20；未重启网关或更改生产配置。复用上述两个母线对象和 15 分钟窗口，真实源共请求两次。

计划生成两个分片：第一页 20 行、`next_offset=1`；以第一页 `dataset_ref` 续取后得到 30 行、`next_offset=null`，无失败分片。30 行均有效，两个对象的质量结果均为 15/15、coverage 1，invalid、duplicate、conflict、offgrid 均为 0。续取前后读取第一页工件内容相同，第二页工件包含第一页引用作为父节点。读取与质量分析未发起新源请求。

该结果验证的是隔离进程的 Investigation 和 Store 续取路径，使用真实源数据；分页由验证专用的较低限额触发，不表示生产限额下该窗口会分页。
