export function createSplitPane({ root, notify }) {
  const tabsEl = root?.querySelector("#split-pane-tabs");
  const bodyEl = root?.querySelector("#split-pane-body");
  const expandBtn = root?.querySelector("#split-pane-expand");
  const closeBtn = root?.querySelector("#split-pane-close");

  let isOpen = false;
  let isExpanded = false;
  let sidebarWasCollapsed = false;
  let tabSeq = 1;
  let tabs = [];
  let activeTabId = null;

  function makeTab(overrides = {}) {
    return {
      id: "tab-" + tabSeq++,
      kind: "home",
      title: "新标签页",
      content: "",
      query: "",
      ...overrides,
    };
  }

  function ensureAtLeastOneTab() {
    if (!tabs.length) {
      const first = makeTab();
      tabs = [first];
      activeTabId = first.id;
    } else if (!tabs.some((tab) => tab.id === activeTabId)) {
      activeTabId = tabs[0].id;
    }
  }

  function activeTab() {
    ensureAtLeastOneTab();
    return tabs.find((tab) => tab.id === activeTabId) || tabs[0];
  }

  function syncBodyState() {
    if (!root) return;
    root.hidden = !isOpen;
    document.body.classList.toggle("split-pane-open", isOpen);
    document.body.classList.toggle("split-pane-expanded", isOpen && isExpanded);
    if (expandBtn) {
      expandBtn.setAttribute("aria-pressed", isExpanded ? "true" : "false");
      expandBtn.title = isExpanded ? "还原分屏" : "全屏展开";
      expandBtn.setAttribute("aria-label", expandBtn.title);
    }
  }

  function renderTabs() {
    if (!tabsEl) return;
    tabsEl.replaceChildren();

    const addBtn = document.createElement("button");
    addBtn.type = "button";
    addBtn.className = "split-tab-add";
    addBtn.title = "新建标签页";
    addBtn.setAttribute("aria-label", "新建标签页");
    addBtn.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>';
    addBtn.addEventListener("click", () => {
      const next = makeTab();
      tabs.push(next);
      activeTabId = next.id;
      render();
    });
    tabsEl.append(addBtn);

    tabs.forEach((tab, index) => {
      const item = document.createElement("div");
      item.className = "split-tab" + (tab.id === activeTabId ? " active" : "");
      item.setAttribute("role", "tab");
      item.setAttribute("aria-selected", tab.id === activeTabId ? "true" : "false");
      item.tabIndex = 0;

      const icon = document.createElement("span");
      icon.className = "split-tab-icon";
      icon.innerHTML = tab.kind === "page"
        ? '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="3.5" width="16" height="17" rx="3"/><path d="M8 9h8M8 13h8M8 17h5"/></svg>'
        : tab.kind === "slides"
          ? '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="5.5" width="17" height="13" rx="2.5"/><path d="M7.5 3.5h9"/></svg>'
          : '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>';

      const title = document.createElement("span");
      title.className = "split-tab-title";
      title.textContent = tab.title || "新标签页";

      const shortcut = document.createElement("kbd");
      shortcut.className = "split-tab-shortcut";
      shortcut.textContent = index < 9 ? `Ctrl+${index + 1}` : "";

      const close = document.createElement("button");
      close.type = "button";
      close.className = "split-tab-close";
      close.title = "关闭标签页";
      close.setAttribute("aria-label", "关闭标签页");
      close.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg>';
      close.addEventListener("click", (event) => {
        event.stopPropagation();
        closeTab(tab.id);
      });

      item.addEventListener("click", () => {
        activeTabId = tab.id;
        render();
      });
      item.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          activeTabId = tab.id;
          render();
        }
      });

      item.append(icon, title, shortcut, close);
      tabsEl.append(item);
    });
  }

  function closeTab(tabId) {
    const idx = tabs.findIndex((tab) => tab.id === tabId);
    if (idx < 0) return;
    tabs.splice(idx, 1);
    if (!tabs.length) {
      close();
      return;
    }
    if (activeTabId === tabId) {
      activeTabId = tabs[Math.max(0, idx - 1)].id;
    }
    render();
  }

  function renderHome(tab) {
    const wrap = document.createElement("div");
    wrap.className = "split-home";

    const form = document.createElement("form");
    form.className = "split-search-form";
    form.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.8"/><path d="m16.2 16.2 4 4"/></svg>';
    const input = document.createElement("input");
    input.type = "search";
    input.placeholder = "搜索文件或输入 URL";
    input.value = tab.query || "";
    input.setAttribute("aria-label", "搜索文件或输入 URL");
    form.append(input);

    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const raw = input.value.trim();
      if (!raw) return;
      if (/^(https?:\/\/|www\.)/i.test(raw)) {
        const targetUrl = raw.startsWith("http") ? raw : `https://${raw}`;
        window.open(targetUrl, "_blank", "noopener,noreferrer");
        tab.query = "";
        input.value = "";
        return;
      }
      tab.query = raw;
      tab.kind = "page";
      tab.title = raw.slice(0, 26);
      tab.content = "";
      render();
    });

    const section = document.createElement("section");
    section.className = "split-open-section";

    const heading = document.createElement("div");
    heading.className = "split-open-heading";
    const headingText = document.createElement("span");
    headingText.textContent = "打开";
    const moreBtn = document.createElement("button");
    moreBtn.type = "button";
    moreBtn.className = "split-open-more";
    moreBtn.title = "更多模板";
    moreBtn.setAttribute("aria-label", "更多模板");
    moreBtn.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6" cy="12" r="1.4"/><circle cx="12" cy="12" r="1.4"/><circle cx="18" cy="12" r="1.4"/></svg>';
    moreBtn.addEventListener("click", () => notify?.("目前支持创建空白页面与幻灯片"));
    heading.append(headingText, moreBtn);

    const grid = document.createElement("div");
    grid.className = "split-card-grid";

    const pageCard = document.createElement("button");
    pageCard.type = "button";
    pageCard.className = "split-action-card";
    pageCard.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="3.5" width="16" height="17" rx="3"/><path d="M8 9h8M8 13h8M8 17h5"/></svg><span>页面</span>';
    pageCard.addEventListener("click", () => {
      tab.kind = "page";
      tab.title = "未命名页面";
      tab.content = "";
      render();
    });

    const slideCard = document.createElement("button");
    slideCard.type = "button";
    slideCard.className = "split-action-card";
    slideCard.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="5.5" width="17" height="13" rx="2.5"/><path d="M7.5 3.5h9"/></svg><span>幻灯片</span>';
    slideCard.addEventListener("click", () => {
      tab.kind = "slides";
      tab.title = "未命名幻灯片";
      tab.content = "";
      render();
    });

    grid.append(pageCard, slideCard);
    section.append(heading, grid);
    wrap.append(form, section);
    return wrap;
  }

  function renderEditor(tab) {
    const editor = document.createElement("div");
    editor.className = "split-editor";

    const bar = document.createElement("div");
    bar.className = "split-editor-bar";

    const backBtn = document.createElement("button");
    backBtn.type = "button";
    backBtn.className = "split-back-btn";
    backBtn.textContent = "← 返回新标签页";
    backBtn.addEventListener("click", () => {
      tab.kind = "home";
      tab.title = "新标签页";
      render();
    });

    const badge = document.createElement("span");
    badge.className = "split-editor-badge";
    badge.textContent = tab.kind === "slides" ? "幻灯片草稿" : "空白页面";
    bar.append(backBtn, badge);
    editor.append(bar);

    if (tab.kind === "slides") {
      const stage = document.createElement("div");
      stage.className = "split-slide-stage";
      const titleInput = document.createElement("input");
      titleInput.type = "text";
      titleInput.className = "split-slide-title";
      titleInput.value = tab.title;
      titleInput.placeholder = "输入幻灯片标题…";
      titleInput.addEventListener("input", () => {
        tab.title = titleInput.value.trim() || "未命名幻灯片";
        renderTabs();
      });

      const bodyInput = document.createElement("textarea");
      bodyInput.className = "split-slide-body";
      bodyInput.value = tab.content;
      bodyInput.placeholder = "在此撰写要点、实验结论或汇报结构…";
      bodyInput.addEventListener("input", () => {
        tab.content = bodyInput.value;
      });

      stage.append(titleInput, bodyInput);
      editor.append(stage);
      return editor;
    }

    const titleInput = document.createElement("input");
    titleInput.type = "text";
    titleInput.className = "split-doc-title";
    titleInput.value = tab.title;
    titleInput.placeholder = "输入页面标题…";
    titleInput.addEventListener("input", () => {
      tab.title = titleInput.value.trim() || "未命名页面";
      renderTabs();
    });

    const bodyInput = document.createElement("textarea");
    bodyInput.className = "split-doc-body";
    bodyInput.value = tab.content;
    bodyInput.placeholder = "开始记录实验笔记、论文大纲或草稿内容…";
    bodyInput.addEventListener("input", () => {
      tab.content = bodyInput.value;
    });

    editor.append(titleInput, bodyInput);
    return editor;
  }

  function render() {
    ensureAtLeastOneTab();
    renderTabs();
    if (!bodyEl) return;
    bodyEl.replaceChildren();
    const current = activeTab();
    bodyEl.append(current.kind === "home" ? renderHome(current) : renderEditor(current));
  }

  function open() {
    if (isOpen) return;
    sidebarWasCollapsed = document.body.classList.contains("sidebar-collapsed");
    document.body.classList.add("sidebar-collapsed");
    isOpen = true;
    isExpanded = false;
    ensureAtLeastOneTab();
    syncBodyState();
    render();
  }

  function close() {
    if (!isOpen) return;
    isOpen = false;
    isExpanded = false;
    syncBodyState();
    if (!sidebarWasCollapsed) {
      document.body.classList.remove("sidebar-collapsed");
    }
  }

  function toggle() {
    if (isOpen) close();
    else open();
  }

  expandBtn?.addEventListener("click", () => {
    if (!isOpen) return;
    isExpanded = !isExpanded;
    syncBodyState();
  });

  closeBtn?.addEventListener("click", close);

  document.addEventListener("keydown", (event) => {
    if (!isOpen) return;
    if ((event.ctrlKey || event.metaKey) && /^[1-9]$/.test(event.key)) {
      const idx = Number(event.key) - 1;
      if (tabs[idx]) {
        event.preventDefault();
        activeTabId = tabs[idx].id;
        render();
      }
    }
  });

  function openWithPage(title, content) {
    const pageTab = makeTab({
      kind: "page",
      title: (title || "回复笔记").slice(0, 26),
      content: content || "",
    });
    if (!isOpen) {
      tabs = [pageTab];
      activeTabId = pageTab.id;
      open();
    } else {
      tabs.push(pageTab);
      activeTabId = pageTab.id;
      render();
    }
  }

  return {
    open,
    openWithPage,
    close,
    toggle,
    isOpen: () => isOpen,
  };
}
