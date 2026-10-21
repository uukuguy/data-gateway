# 月度缓存离线验收

结果：passed；合成数据，不代表研发网或全国实际数据。

窗口92天；步长1分钟；源点数132480。
环境：macOS-26.3-arm64-arm-64bit; Python 3.12.12。耗时仅表示该本机运行，不作为远端性能承诺。

| 场景 | 耗时(ms) | 缓存状态 | 补取区间数 |
|---|---:|---|---:|
| cold | 726.89 | computed | 1 |
| overlap | 1100.24 | partial_hit | 1 |
| threshold | 396.41 | hit | 0 |
| bypass | 716.62 | bypassed | 1 |
| after_bypass | 695.75 | hit | 0 |
| refresh | 114.05 | computed | 1 |
| post_refresh | 1121.68 | partial_hit | 2 |
| summer | 1398.93 | partial_hit | 1 |
| restart | 1062.96 | hit | 0 |
| energy | 1454.78 | computed | 2 |
| pressure_june | 727.49 | computed | 1 |
| pressure_july | 731.71 | computed | 1 |
| pressure_evicted | 714.88 | computed | 1 |

检查项：62/62通过。

覆盖冷读、跨月补取、小时分组/阈值变更、绕过、刷新后其他窗口失效、整夏、进程重启、电量sum及LRU容量淘汰。
每个期间和每个分组均以独立计算的合成输入核对。月份长短不同，均值按有效样本计算。
输入、配置和SQLite使用临时目录，每次执行隔离，原始输入不写入仓库。
