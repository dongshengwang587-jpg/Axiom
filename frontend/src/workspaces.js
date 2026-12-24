// Browser-local organization only: these IDs are never sent as backend project IDs.
const STORAGE_KEY = "trainpilot.local-projects.v1";

export function createWorkspaces({ changeScope, notify }) {
  let saved = { projects: [], assignments: {} };
  try {
    const value = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
    if (value && Array.isArray(value.projects)) {
      saved.projects = value.projects.filter(p => typeof p.id === "string" && typeof p.name === "string");
      const entries = Object.entries(value.assignments || {}).filter(([, id]) => saved.projects.some(p => p.id === id));
      saved.assignments = Object.fromEntries(entries);
    }
  } catch { queueMicrotask(() => notify("无法读取本地项目分组，当前会话仍可使用。")); }
  let mode = "general";
  let projectId = saved.projects[0]?.id || null;
  let flipping = false;
  const shell = document.querySelector(".app-shell");
  const selector = document.querySelector("#project-selector");
  const dialog = document.querySelector("#project-dialog");
  const form = document.querySelector("#project-form");
  const input = document.querySelector("#project-name");

  function persist() {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(saved)); }
    catch { notify("浏览器无法保存项目分组；本次分组仅在当前页面有效。"); }
  }
  function render() {
    document.body.dataset.mode = mode;
    selector.replaceChildren();
    const placeholder = new Option("选择项目", "");
    placeholder.disabled = true;
    selector.add(placeholder);
    saved.projects.forEach(p => selector.add(new Option(p.name, p.id)));
    selector.value = projectId || "";
    document.querySelectorAll("[data-mode-switch]").forEach(button => {
      button.textContent = mode === "general" ? "项目空间 ↗" : "↙ 普通会话";
      button.setAttribute("aria-label", mode === "general" ? "切换到项目空间" : "切换到普通会话");
    });
    document.querySelector("#mode-caption").textContent = mode === "general" ? "灵感，从一次对话开始" : "让每个想法，有自己的空间";
    document.querySelector(".history-heading").textContent = mode === "general" ? "最近对话" : "项目会话";
    document.querySelector("#project-panel").hidden = mode !== "project";
    document.querySelector("#welcome-eyebrow").textContent = mode === "general" ? "AXIOM · CHAT" : "AXIOM · WORKSPACE";
    document.querySelector(".welcome-content h1").textContent = mode === "general" ? "准备对话" : "布置下一件事";
    document.querySelector("#welcome-description").textContent = mode === "general"
      ? "从一个问题、一份灵感，或今天想做的事开始。"
      : projectId ? `在「${saved.projects.find(p => p.id === projectId)?.name}」中，继续你的研究。` : "先创建一个项目，再开启属于它的对话。";
    document.querySelector("#project-empty-action").hidden = mode !== "project" || Boolean(projectId);
    const temporaryChatButton = document.querySelector("#temporary-chat-button");
    const conversationPanelButton = document.querySelector("#conversation-panel-button");
    if (mode !== "general") {
      if (temporaryChatButton) temporaryChatButton.hidden = true;
      if (conversationPanelButton) conversationPanelButton.hidden = true;
    }
    const temporaryChatNotice = document.querySelector("#temporary-chat-notice");
    if (temporaryChatNotice && mode !== "general") temporaryChatNotice.hidden = true;
    document.querySelector(".chat-breadcrumb").textContent = mode === "general" ? "普通会话 /" : "项目空间 /";
    document.querySelector("#message-input").placeholder = mode === "general" ? "有什么想聊的？" : "描述项目任务，或粘贴你的问题…";
  }
  async function switchMode() {
    if (flipping) return;
    flipping = true;
    const next = mode === "general" ? "project" : "general";
    const direction = next === "project" ? 1 : -1;
    let ghost;
    let animations = [];
    try {
      const animate = !matchMedia("(prefers-reduced-motion: reduce)").matches;
      if (animate) {
        ghost = shell.cloneNode(true);
        ghost.classList.add("page-ghost");
        ghost.setAttribute("aria-hidden", "true");
        ghost.inert = true;
        ghost.querySelectorAll("[id]").forEach(node => node.removeAttribute("id"));
        document.body.append(ghost);
      }
      changeScope(next, projectId);
      mode = next;
      render();
      if (animate) {
        const duration = 580;
        shell.inert = true;
        const options = { duration, easing: "cubic-bezier(.22,.7,.22,1)", fill: "both" };
        animations = [
          ghost.animate([{ transform: "perspective(1600px) rotateY(0deg)", opacity: 1 }, { transform: `perspective(1600px) translateX(${-direction * 42}%) rotateY(${-direction * 65}deg) scale(.88)`, opacity: 0 }], options),
          shell.animate([{ transform: `perspective(1600px) translateX(${direction * 42}%) rotateY(${direction * 65}deg) scale(.88)`, opacity: 0 }, { transform: "perspective(1600px) rotateY(0deg)", opacity: 1 }], options),
        ];
        await Promise.all(animations.map(animation => animation.finished));
      }
    } finally {
      animations.forEach(animation => animation.cancel());
      ghost?.remove();
      shell.inert = false;
      flipping = false;
      document.querySelector(".topbar [data-mode-switch]").focus({ preventScroll: true });
    }
  }
  document.querySelectorAll("[data-mode-switch]").forEach(button => button.addEventListener("click", switchMode));
  selector.addEventListener("change", () => {
    changeScope(mode, selector.value);
    projectId = selector.value;
    render();
  });
  document.querySelectorAll("[data-create-project]").forEach(button => button.addEventListener("click", () => { form.reset(); dialog.showModal(); input.focus(); }));
  document.querySelector("#cancel-project").addEventListener("click", () => dialog.close());
  form.addEventListener("submit", event => {
    event.preventDefault();
    const name = input.value.trim();
    if (!name) { input.setCustomValidity("请输入项目名称"); input.reportValidity(); return; }
    if (saved.projects.some(p => p.name.toLocaleLowerCase() === name.toLocaleLowerCase())) {
      input.setCustomValidity("已有同名项目，请使用其他名称"); input.reportValidity(); return;
    }
    const project = { id: crypto.randomUUID(), name };
    saved.projects.push(project);
    persist();
    changeScope("project", project.id);
    mode = "project";
    projectId = project.id;
    render();
    dialog.close();
  });
  input.addEventListener("input", () => input.setCustomValidity(""));
  render();
  return {
    belongsTo(id, scope) { return (saved.assignments[id] || null) === scope; },
    assign(id, scope) { if (scope) { saved.assignments[id] = scope; persist(); } },
    title(scope) { return saved.projects.find(p => p.id === scope)?.name || "项目空间"; },
  };
}
