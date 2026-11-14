# 工作台：上线provider展开，下线provider集中选择

> 后续澄清：本轮将上线provider内工具集全部展开是误解，现已[恢复各provider内部独立分页](2026-11-06-provider-paging.md)。本页保留当时发布记录。

本机联调已部署 `0.1.0-20261106-provider-layout-b624abfa40b6`，地址仍为 http://127.0.0.1:18787/ 。

## 页面组织

- 已上线provider按登记顺序逐个展示，各自全部工具集展开，不再通过下拉切换或分页隐藏；已停用工具集仍保留在所属provider内。
- 未上线provider集中到下方一个区域，下拉框仅列出这些provider，选择后显示其全部登记工具集；数量较多时保留该区域的分页，灰底及全局/补充入口边框规则不变。
- Provider上下线只改变所属区域，保留工具集开通选择；刚下线的provider自动选中到下方区域。
- 没有上线provider时给出空态，全部上线时不保留空的下线选择框。工具集停用不会改变provider顺序。
- 窄屏下操作按钮换行，窗口尺寸变化后重算下线分页；上线工具集仍完整展开。

发布权限、源连接配置与实际发布数没有改变。本次部署保留现场操作后的策略：不依据旧manifest中bus_enabled字段覆盖用户选择。连接未配置不等于provider下线，也不因其上线而宣称有可调用数据。

## 验证

浏览器在隔离候选实例验证：当前多个上线provider完整展开、上线区停用卡片不消失、下拉框仅列下线项、增加上线provider时保持顺序、上下线在两个区域间移动、全上线/全下线空态、桌面/390px窄屏、无横向溢出和无页面JS异常。候选中操作后恢复原选择；正式实例只做只读页面检查。

最终安装包MCP48次调用通过；本次只调整工作台HTML/JS/CSS，后端规则沿用上一版150项测试通过的基线，没有把旧测试计作本轮重跑。脚本语法与定向diff检查通过。

候选及正式实例精确读取原业务SQLite1行通过，对外仍57工具，管理目录bus六组28工具。实例配置、身份、读/管理凭据及provider策略保留，无全量缓存重建，未访问或部署内网。

wheel SHA256：`b624abfa40b6d2b6a603e56c556ba86b14349bbea37c071a8e8bdd2d14dd6ab9`。证据runtime/validation/provider-layout-20261106/；截图output/playwright/provider-layout-main.png、provider-layout-desktop.png、provider-layout-mobile.png。

设计依据：[工作台管理目录与发布状态](../architecture/工作台管理目录与发布状态.md)。
