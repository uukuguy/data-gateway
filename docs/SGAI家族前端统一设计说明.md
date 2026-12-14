# SGAI 家族前端统一设计说明 — Data-Gateway 实施指南

> **主规范来源**：`application-knowledge-gateway/docs/design-system.md`（Precision Grid Instrument · 一底盘、一光点、四精密仪）
> **适用代码范围**：`src/data_gateway/assets/workbench.html`、`bus-catalog.html`、`database-catalog.html`、`monitor.html`、`diagnostics.html`、`mcp-services.html`、`aggregate-cache.html`、`toolset-management.html`

---

## 1. 现状诊断与核心改进点

经核查 `src/data_gateway/assets/` 现网静态资产，Data-Gateway 的信息密度与业务边界表达非常扎实，但存在 4 个影响家族一致性的突出问题：
1. **徽标与 AKG 撞车**：`workbench.html` 当前内联 SVG favicon 与侧栏 `.brand-mark` 使用三层等距堆叠图形，与 AKG 原 `mark.svg` 几乎完全相同，多开标签页极易混淆。
2. **导航使用 raw Unicode 符号**：侧栏大量使用 `◈ ▤ ▦ ⌘ ◷ ∿ ≋ ◫ ⓘ` 与 `↗`，跨 macOS / Windows / 内网 Linux 浏览器时基线错位、粗细不均。
3. **色板与侧栏独立于家族**：使用 `--nav: #142b3b`、`--bg: #f3f6f8`、218px 不可折叠侧栏，尚未对齐家族标准 `56px ↔ 220px` 双态深岩青轨。
4. **多 HTML 页面样式重复内联**：`workbench.html` 与 `/bus-catalog`、`/database-catalog`、`/monitor`、`/diagnostics`、`/mcp-services` 各自内联 `<style>`，维护成本高且容易漂移。

---

## 2. Data-Gateway 专属品牌资产

### 2.1 专属色板（Harbor Teal · 受控契约网关）

| 角色 | Token | 色值 | 说明 |
| --- | --- | --- | --- |
| 家族共享主画布 | `--sg-bg-canvas` | `#f5f6f3` | 替换 `#f3f6f8` |
| 面板主表面 | `--sg-bg-surface` | `#ffffff` | 卡片、工具集板、弹窗 |
| 家族共享深岩青侧栏 | `--sg-rail-bg` | `#101e26` | 替换 `#142b3b`，标准宽度 `224px ↔ 56px ↔ 0px` 三态可切换 |
| 家族共享光点 | `--sg-brand-pulse` | `#6ad7c3` | 激活左侧条、连接在线指示灯（替代 `#7cd5cb` / `#258374`） |
| **Data-Gateway 专属主色** | `--sg-accent` | **`#136b73`** | 港湾青（由现行 `#176b70` 校准对比度至 WCAG AA ≥ 5.5:1） |
| 主色 Hover / Deep | `--sg-accent-hover` | `#0d535a` | 主按钮悬停 |
| 主色柔和底 | `--sg-accent-soft` | `#e8f4f5` | 工具集标签、全局层卡片柔和底 |

### 2.2 专属徽标：**Conduit Gate（契约闸门）**

彻底替换原三层菱形堆叠图标，使用双轨数据总线 + 中央薄荷校验菱门，底板与四产品统一采用 **宝石青绿渐层（`#165965 → #16686B → #1B7D6E`、`rx="14"`、`#8BE5D4` 薄荷边）**：

```xml
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" fill="none">
  <defs>
    <linearGradient id="dg-bg" x1="4" y1="4" x2="60" y2="60" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#165965"/>
      <stop offset="52%" stop-color="#16686B"/>
      <stop offset="100%" stop-color="#1B7D6E"/>
    </linearGradient>
    <linearGradient id="dg-rim" x1="8" y1="6" x2="56" y2="58" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#8BE5D4" stop-opacity="0.62"/>
      <stop offset="100%" stop-color="#8BE5D4" stop-opacity="0.22"/>
    </linearGradient>
  </defs>
  <rect x="1" y="1" width="62" height="62" rx="14" fill="url(#dg-bg)"/>
  <rect x="1.25" y="1.25" width="61.5" height="61.5" rx="13.5" stroke="url(#dg-rim)" stroke-width="1.6"/>
  <path d="M15 23H49M15 41H49" stroke="#FFFEF9" stroke-width="2.7" stroke-linecap="round"/>
  <path d="M24 16V48M40 16V48" stroke="#8BE5D4" stroke-width="2.2" stroke-opacity="0.7" stroke-linecap="round"/>
  <path d="M32 21L41.5 32L32 43L22.5 32Z" fill="#165965" stroke="#7CEAD6" stroke-width="2.8" stroke-linejoin="round"/>
  <circle cx="32" cy="32" r="3" fill="#FFFEF9"/>
</svg>
```

---

## 3. 壳层、图标与业务语义迁移清单

1. **抽离共享静态资源（零构建依然可行）**：
   - 在 `src/data_gateway/assets/` 新增 `sgai-tokens.css` 与 `sgai-shell.css`，由 `workbench.html` 及 `/bus-catalog`、`/database-catalog`、`/monitor`、`/diagnostics`、`/mcp-services` 等多页统一引用，立即消除跨页顶栏/侧栏样式分裂。
2. **用线性 SVG 替换全部 Unicode 导航符**：
   - 为以下 9 个主导航与 1 个外链统一配置 `24×24` (`stroke-width: 1.75`) SVG 图标：
     - 网关能力总览 / 服务总线目录 / 数据库目录 / 工具调用验证 / 历史验证记录 / 网关运行监视 / 调用任务诊断 / 接入服务管理 / 网关使用指引 / 智能体分析。
3. **三态可折叠侧栏、统一品牌锁标 + 粘性 48px 顶栏**：
   - 顶栏统一收至 `48px`（含常驻 **三横 `≡` 汉堡按钮** 随时完整展开/收起侧栏），`.mcp-endpoint-bar` 紧贴其下保持紧凑 `40px`；
   - 侧栏对齐全家族标准宽度 **`224px` 展开 ↔ `56px` 紧凑 ↔ `0px` 收起**，采用全家族统一的**三段分层品牌头**（通栏 `1px` 底线）：第 1 行左 `SGAI` 眉标（`10px; letter-spacing: 0.22em`）+ 右 `26×26px` 双控钮（`PanelLeftClose/Open` + `×`）；第 2 行全宽 `28×28px` 徽标 + 中文主标题 **`业务数据网关`**（`15.5px; font-weight: 800; font-synthesis-weight: auto; letter-spacing: 0.04em; white-space: nowrap; color: #ffffff; -webkit-text-stroke: 0.38px currentColor`）；第 3 行满宽英文副标 **`BUSINESS DATA GATEWAY`**（`10px; font-weight: 600; letter-spacing: 0.08em`），与兄弟产品（智能体工作台 / 应用知识网关 / 调度监管智能体）像素级齐平并记忆至 `localStorage`。
4. **将现有 `.pill` 映射至家族五态认知安全语义**：

| 现网类 | 映射家族语义类 | 用途 |
| --- | --- | --- |
| `.pill.ok` | `.badge.is-verified` | 在线、完整可用、MCP 初始化正常 |
| `.pill`（默认）/ 只读声明 | `.badge.is-knowledge` | 元数据仅参考、能力契约声明 |
| 本地测试 / 预检演练 | `.badge.is-synthetic` | 沙箱测试、演练环境 |
| `.pill.partial` / `.pill.publication-blocked` | `.badge.is-gap` | 部分可用、发布待核、缺口提示 |
| `.pill.error` / `.pill.unavailable` | `.badge.is-blocked` | 服务不可用、鉴权或参数失败 |

5. **补充 `⌘K` 全局命令面板**：
   - 支持在总览、目录与工具调用页之间快速跳转，并支持按工具名/服务总线编码直接定位到 `page-tools` 并选中对应工具。
6. **触控热区补全**：
   - 将 `.icon-button`（当前 `28×28px`）桌面提至 `32×32px`，并在 `@media (pointer: coarse)` 下统一扩至 `44×44px`。

---

## 4. 建议执行顺序

1. **阶段 1（低风险外观统一）**：提取 `sgai-tokens.css`，替换 `workbench.html` 与子页面 `<link rel="icon">` 为 `Conduit Gate` SVG，将侧栏底色与主色切换为 `--sg-rail-bg` + `#136b73`。
2. **阶段 2（图标与壳层升级）**：全量替换导航 Unicode 符号为线性 SVG，上线 `224px ↔ 56px ↔ 0px` 三态侧栏（含顶栏常驻 `≡` 开关与右上双控钮）及 `48px` 粘性顶栏。
3. **阶段 3（交互增强）**：统一 5 态 `.badge` 语义类并接入 `⌘K` 快捷工具与目录搜索面板，保持所有 `tests/` 路由与离线契约校验零回归。
