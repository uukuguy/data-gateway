(() => {
  'use strict';

  const RAIL_KEY = 'sgai.dg.rail';
  const RAIL_OPEN_KEY = 'sgai.dg.rail.open';
  const THEME_KEY = 'sgai.dg.theme';
  const TOOLS_CACHE_KEY = 'sgai.dg.tools';

  const SVG_NS = 'http://www.w3.org/2000/svg';

  const ICONS = {
    panelClose: '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M9 3v18M15 10l-2 2 2 2"/>',
    panelOpen: '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M9 3v18M13 10l2 2-2 2"/>',
    moon: '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  };

  function makeSvg(markup) {
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '1.75');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');
    svg.innerHTML = markup;
    return svg;
  }

  function safeStorageGet(storage, key, fallback) {
    try {
      const value = storage.getItem(key);
      return value === null ? fallback : value;
    } catch {
      return fallback;
    }
  }

  function safeStorageSet(storage, key, value) {
    try {
      storage.setItem(key, value);
    } catch {
      // Ignore storage quota/private-mode errors
    }
  }

  function isDesktop() {
    return window.innerWidth > 1100;
  }

  function initRail() {
    const body = document.body;
    const compactBtn = document.getElementById('rail-compact-btn');
    const closeBtn = document.getElementById('rail-close-btn');
    const menuBtn = document.getElementById('nav-menu-btn');
    const shade = document.getElementById('rail-shade');

    let state = safeStorageGet(localStorage, RAIL_KEY, 'expanded');
    if (!['expanded', 'compact', 'closed'].includes(state)) state = 'expanded';
    let lastOpen = safeStorageGet(localStorage, RAIL_OPEN_KEY, 'expanded');
    if (!['expanded', 'compact'].includes(lastOpen)) lastOpen = 'expanded';

    function applyState(next) {
      state = next;
      if (next === 'expanded' || next === 'compact') {
        lastOpen = next;
        safeStorageSet(localStorage, RAIL_OPEN_KEY, lastOpen);
      }
      safeStorageSet(localStorage, RAIL_KEY, state);
      body.classList.toggle('rail-compact', state === 'compact');
      body.classList.toggle('rail-closed', state === 'closed');
      if (compactBtn) {
        const isCompact = state === 'compact';
        compactBtn.setAttribute('aria-pressed', String(isCompact));
        compactBtn.title = isCompact ? '展开导航栏 (224px)' : '切换紧凑图标栏 (56px)';
        compactBtn.setAttribute('aria-label', compactBtn.title);
        compactBtn.replaceChildren(makeSvg(isCompact ? ICONS.panelOpen : ICONS.panelClose));
      }
      if (menuBtn && isDesktop()) {
        menuBtn.setAttribute('aria-expanded', String(state !== 'closed'));
      }
    }

    function closeMobileDrawer() {
      body.classList.remove('rail-drawer-open');
      if (menuBtn && !isDesktop()) {
        menuBtn.setAttribute('aria-expanded', 'false');
      }
    }

    applyState(state);

    if (compactBtn) {
      compactBtn.addEventListener('click', () => {
        applyState(state === 'compact' ? 'expanded' : 'compact');
      });
    }

    if (closeBtn) {
      closeBtn.addEventListener('click', () => {
        if (isDesktop()) {
          applyState('closed');
        } else {
          closeMobileDrawer();
        }
      });
    }

    if (menuBtn) {
      menuBtn.addEventListener('click', () => {
        if (isDesktop()) {
          applyState(state === 'closed' ? lastOpen : 'closed');
        } else {
          const opening = !body.classList.contains('rail-drawer-open');
          body.classList.toggle('rail-drawer-open', opening);
          menuBtn.setAttribute('aria-expanded', String(opening));
        }
      });
    }

    if (shade) {
      shade.addEventListener('click', closeMobileDrawer);
    }

    const side = document.getElementById('side');
    if (side) {
      side.addEventListener('click', (event) => {
        if (!isDesktop() && event.target.closest('.nav-item, .brand, .side-bottom a')) {
          closeMobileDrawer();
        }
      });
    }

    window.addEventListener('resize', () => {
      if (isDesktop()) {
        body.classList.remove('rail-drawer-open');
        if (menuBtn) menuBtn.setAttribute('aria-expanded', String(state !== 'closed'));
      } else if (menuBtn) {
        menuBtn.setAttribute('aria-expanded', String(body.classList.contains('rail-drawer-open')));
      }
    });

    window.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && body.classList.contains('rail-drawer-open')) {
        closeMobileDrawer();
      }
    });
  }

  function initTheme() {
    const toggleBtn = document.getElementById('theme-toggle');
    let theme = safeStorageGet(localStorage, THEME_KEY, 'light');
    if (theme !== 'dark' && theme !== 'light') theme = 'light';

    function applyTheme(next) {
      theme = next;
      if (theme === 'dark') {
        document.documentElement.dataset.theme = 'dark';
      } else {
        delete document.documentElement.dataset.theme;
      }
      safeStorageSet(localStorage, THEME_KEY, theme);
      if (toggleBtn) {
        const isDark = theme === 'dark';
        const label = isDark ? '切换为浅色主题' : '切换为调度室暗色主题';
        toggleBtn.setAttribute('aria-label', label);
        toggleBtn.title = label;
        toggleBtn.setAttribute('aria-pressed', String(isDark));
        toggleBtn.replaceChildren(makeSvg(isDark ? ICONS.sun : ICONS.moon));
      }
    }

    applyTheme(theme);

    if (toggleBtn) {
      toggleBtn.addEventListener('click', () => {
        applyTheme(theme === 'dark' ? 'light' : 'dark');
      });
    }
  }

  const STATIC_NAV_ITEMS = [
    { group: '页面导航', title: '网关能力总览', sub: '/#overview · 提供方与工具集看板', page: 'overview', href: '/#overview', tag: '总览', keywords: 'overview home 工具集 提供方' },
    { group: '页面导航', title: '服务总线目录', sub: '/bus-catalog · 国调与内网总线目录', href: '/bus-catalog', tag: '目录', keywords: 'bus catalog 总线 国调 内网' },
    { group: '页面导航', title: '数据库目录', sub: '/database-catalog · 达梦与 SQLite 表和对象名录', href: '/database-catalog', tag: '目录', keywords: 'database db dameng sqlite 达梦 表 对象' },
    { group: '页面导航', title: '工具调用验证', sub: '/#tools · MCP 参数表单与结果证据校验', page: 'tools', href: '/#tools', tag: '验证', keywords: 'tools mcp 调用 验证' },
    { group: '页面导航', title: '历史验证记录', sub: '/#history · 已保存案例与调用证据回溯', page: 'history', href: '/#history', tag: '记录', keywords: 'history cases 案例 历史' },
    { group: '页面导航', title: '网关运行监视', sub: '/monitor · 时序性能与后台任务预算', href: '/monitor', tag: '监视', keywords: 'monitor metrics jobs 监视' },
    { group: '页面导航', title: '调用任务诊断', sub: '/diagnostics · task_id 与 run_id 阶段耗时追踪', href: '/diagnostics', tag: '诊断', keywords: 'diagnostics trace task_id 诊断' },
    { group: '页面导航', title: '接入服务管理', sub: '/mcp-services · 上游 MCP 服务与 provider 登记', href: '/mcp-services', tag: '服务', keywords: 'mcp services 上游 服务管理' },
    { group: '页面导航', title: '网关使用指引', sub: '/#guide · MCP 工具规则与数据契约说明', page: 'guide', href: '/#guide', tag: '指引', keywords: 'guide contract 指引 契约' },
    { group: '页面导航', title: '预处理缓存', sub: '/cache · 达梦统计与聚合缓存管理', href: '/cache', tag: '缓存', keywords: 'cache aggregate 缓存' },
    { group: '页面导航', title: '智能体分析', sub: '/analysis · 自主验证客户端与任务预设', href: '/analysis', tag: '分析', keywords: 'analysis task agent 智能体' },
  ];

  function loadCachedTools() {
    try {
      const raw = sessionStorage.getItem(TOOLS_CACHE_KEY);
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  }

  function initCommandPalette() {
    const trigger = document.getElementById('cmdk-trigger');
    let dialog = document.getElementById('sgai-cmdk');
    if (!dialog) {
      dialog = document.createElement('dialog');
      dialog.id = 'sgai-cmdk';
      dialog.className = 'sgai-cmdk';
      dialog.setAttribute('aria-label', '全局命令与工具搜索');

      const head = document.createElement('div');
      head.className = 'cmdk-head';
      head.appendChild(makeSvg(ICONS.search));

      const input = document.createElement('input');
      input.type = 'search';
      input.className = 'cmdk-input';
      input.id = 'sgai-cmdk-input';
      input.placeholder = '搜索页面、MCP 工具名或服务总线代码…';
      input.autocomplete = 'off';
      input.setAttribute('aria-label', '搜索页面或工具');

      const escBadge = document.createElement('kbd');
      escBadge.className = 'cmdk-esc';
      escBadge.textContent = 'Esc';

      head.append(input, escBadge);

      const list = document.createElement('div');
      list.className = 'cmdk-list';
      list.id = 'sgai-cmdk-list';
      list.setAttribute('role', 'listbox');

      const foot = document.createElement('div');
      foot.className = 'cmdk-foot';
      const footLeft = document.createElement('span');
      footLeft.textContent = '↑↓ 选择 · Enter 打开 · Esc 关闭';
      const footRight = document.createElement('span');
      footRight.id = 'sgai-cmdk-count';
      foot.append(footLeft, footRight);

      dialog.append(head, list, foot);
      document.body.appendChild(dialog);
    }

    const input = document.getElementById('sgai-cmdk-input');
    const listEl = document.getElementById('sgai-cmdk-list');
    const countEl = document.getElementById('sgai-cmdk-count');

    let activeIndex = 0;
    let renderedItems = [];
    let lazyFetched = false;

    function collectItems() {
      const bridge = window.__sgaiWorkbench;
      const items = [...STATIC_NAV_ITEMS];

      if (bridge && typeof bridge.getProviders === 'function') {
        const seenProviders = new Set();
        for (const group of bridge.getProviders() || []) {
          const pid = group.metadata?.provider_id || group.provider;
          if (!pid || seenProviders.has(pid)) continue;
          seenProviders.add(pid);
          const name = group.provider || pid;
          const href = pid === 'grid-default' ? '/database-catalog' : '/bus-catalog?provider=' + encodeURIComponent(pid);
          items.push({
            group: '数据提供方',
            title: name,
            sub: pid + (group.provider_enabled === false ? ' · 已下线' : ' · 已上线'),
            href,
            tag: '提供方',
            keywords: `${pid} ${name}`,
          });
        }
      }

      const rawTools = bridge && typeof bridge.getTools === 'function'
        ? bridge.getTools()
        : loadCachedTools();
      for (const tool of rawTools || []) {
        if (!tool || !tool.name) continue;
        items.push({
          group: 'MCP 工具',
          title: tool.title || tool.name,
          sub: tool.name + (tool.description ? ' · ' + tool.description : ''),
          toolName: tool.name,
          tag: '工具',
          keywords: `${tool.name} ${tool.title || ''} ${tool.description || ''}`,
        });
      }
      return items;
    }

    function executeItem(item) {
      if (!item) return;
      dialog.close();
      const bridge = window.__sgaiWorkbench;
      if (item.toolName) {
        if (bridge && typeof bridge.openTool === 'function') {
          bridge.openTool(item.toolName);
        } else {
          window.location.href = '/#tool=' + encodeURIComponent(item.toolName);
        }
        return;
      }
      if (item.page && bridge && typeof bridge.navigate === 'function') {
        bridge.navigate(item.page);
        return;
      }
      if (item.href) {
        window.location.href = item.href;
      }
    }

    function renderResults() {
      const query = (input.value || '').trim().toLowerCase();
      const tokens = query ? query.split(/\s+/).filter(Boolean) : [];
      const all = collectItems();
      const filtered = tokens.length
        ? all.filter((item) => {
            const haystack = `${item.title} ${item.sub} ${item.keywords || ''}`.toLowerCase();
            return tokens.every((tok) => haystack.includes(tok));
          })
        : all;

      renderedItems = filtered.slice(0, 60);
      if (activeIndex >= renderedItems.length) activeIndex = 0;

      listEl.replaceChildren();
      if (!renderedItems.length) {
        const empty = document.createElement('div');
        empty.className = 'cmdk-empty';
        empty.textContent = '未找到匹配的页面、提供方或 MCP 工具';
        listEl.appendChild(empty);
        if (countEl) countEl.textContent = '0 项结果';
        return;
      }

      let currentGroup = '';
      renderedItems.forEach((item, index) => {
        if (item.group !== currentGroup) {
          currentGroup = item.group;
          const groupTitle = document.createElement('div');
          groupTitle.className = 'cmdk-group-title';
          groupTitle.textContent = currentGroup;
          listEl.appendChild(groupTitle);
        }
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'cmdk-item';
        btn.setAttribute('role', 'option');
        btn.setAttribute('aria-selected', String(index === activeIndex));
        btn.dataset.cmdkIndex = String(index);

        const main = document.createElement('div');
        main.className = 'cmdk-item-main';
        const titleEl = document.createElement('span');
        titleEl.className = 'cmdk-item-title';
        titleEl.textContent = item.title;
        const subEl = document.createElement('span');
        subEl.className = 'cmdk-item-sub';
        subEl.textContent = item.sub;
        main.append(titleEl, subEl);

        const tagEl = document.createElement('span');
        tagEl.className = 'cmdk-item-tag';
        tagEl.textContent = item.tag;

        btn.append(main, tagEl);
        btn.addEventListener('click', () => executeItem(item));
        listEl.appendChild(btn);
      });

      if (countEl) {
        countEl.textContent = renderedItems.length + ' 项可用' + (filtered.length > renderedItems.length ? '（已截断）' : '');
      }
    }

    function updateSelection(nextIndex) {
      if (!renderedItems.length) return;
      activeIndex = (nextIndex + renderedItems.length) % renderedItems.length;
      const nodes = listEl.querySelectorAll('.cmdk-item');
      nodes.forEach((node, idx) => {
        const selected = idx === activeIndex;
        node.setAttribute('aria-selected', String(selected));
        if (selected) node.scrollIntoView({ block: 'nearest' });
      });
    }

    async function ensureToolsLoaded() {
      const bridge = window.__sgaiWorkbench;
      if (bridge || lazyFetched || loadCachedTools().length) return;
      lazyFetched = true;
      try {
        const response = await fetch('/api/mcp/discover', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ query: '' }),
        });
        if (!response.ok) return;
        const payload = await response.json();
        const mapped = (payload.tools || []).map((t) => ({
          name: t.name,
          title: t.name,
          description: t.description || '',
        }));
        safeStorageSet(sessionStorage, TOOLS_CACHE_KEY, JSON.stringify(mapped));
        if (dialog.open) renderResults();
      } catch {
        // Ignore silent discovery failure on protected/offline auxiliary routes
      }
    }

    function openPalette() {
      activeIndex = 0;
      input.value = '';
      renderResults();
      if (!dialog.open) {
        if (typeof dialog.showModal === 'function') {
          dialog.showModal();
        } else {
          dialog.setAttribute('open', '');
        }
      }
      input.focus();
      ensureToolsLoaded();
    }

    if (trigger) {
      trigger.addEventListener('click', openPalette);
    }

    input.addEventListener('input', () => {
      activeIndex = 0;
      renderResults();
    });

    input.addEventListener('keydown', (event) => {
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        updateSelection(activeIndex + 1);
      } else if (event.key === 'ArrowUp') {
        event.preventDefault();
        updateSelection(activeIndex - 1);
      } else if (event.key === 'Enter') {
        event.preventDefault();
        executeItem(renderedItems[activeIndex]);
      } else if (event.key === 'Escape') {
        event.preventDefault();
        dialog.close();
      }
    });

    dialog.addEventListener('click', (event) => {
      if (event.target === dialog) {
        dialog.close();
      }
    });

    window.addEventListener('keydown', (event) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        if (dialog.open) {
          dialog.close();
        } else {
          openPalette();
        }
      }
    });
  }

  function bootstrap() {
    initRail();
    initTheme();
    initCommandPalette();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootstrap);
  } else {
    bootstrap();
  }
})();
