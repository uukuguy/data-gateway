# 研发网重连复测

2026-10-23。经本机 Streamable HTTP MCP 实际访问研发量测服务。

- 源键：sg_con_pwrgrid_b / 0101110000；指标 (0101,11012001)，北京电网、电网发电有功。
- 窗口：[2021-01-05 00:00, 01:15)，北京时间。
- 原始序列返回75个有效点；min 7488.3926，max 7598.187，mean 7522.169589333334。
- 原始序列、bypass统计、refresh统计均记录 succeeded，分别实际请求源1次。
- 随后use命中缓存，源请求0次，source_access为not_attempted。
- 三次统计的count/min/max/mean均与原始序列独立计算一致。
- 单位缺失仍为partial；本次仅证明所选历史键和窗口可访问，不证明2026年有数或正式业务验收完成。

原始证据：series.json、bypass.json、refresh.json、use.json、mcp-trace.jsonl。
