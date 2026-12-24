import "./settings.css";
import {
  loadModelConfigs,
  resetModelConfigs,
  saveModelConfigs,
} from "./models.js";

const CAPABILITY_LABELS = {
  understand: "视频理解",
  generate: "视频生成",
  multimodal: "多模态通用",
};

const TEXT_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 6.5h14M5 12h10M5 17.5h14"/></svg>';
const VIDEO_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5.5" width="13.5" height="13" rx="2.5"/><path d="m16.5 10 4.5-2.6v9.2L16.5 14"/></svg>';
const PLUS_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>';

export function createSettingsModal({ dialog, notify }) {
  const bodyEl = dialog?.querySelector("#settings-body");
  const closeBtn = dialog?.querySelector("#settings-close");
  const doneBtn = dialog?.querySelector("#settings-done");
  const resetBtn = dialog?.querySelector("#settings-reset-models");
  const navButtons = dialog ? Array.from(dialog.querySelectorAll("[data-settings-section]")) : [];

  let activeFilter = "all";
  let editing = null; // { kind: "text" | "video", id: string | null }
  let configs = loadModelConfigs();

  function persist(message) {
    configs = saveModelConfigs(configs);
    render();
    if (message) notify?.(message);
  }

  function open(section = "all") {
    if (!dialog) return;
    configs = loadModelConfigs();
    activeFilter = section;
    editing = null;
    syncNav();
    render();
    if (!dialog.open) dialog.showModal();
  }

  function close() {
    editing = null;
    if (dialog?.open) dialog.close();
  }

  function syncNav() {
    navButtons.forEach((btn) => {
      const active = btn.dataset.settingsSection === activeFilter;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-current", active ? "page" : "false");
    });
  }

  function renderSection(kind) {
    const isVideo = kind === "video";
    const list = isVideo ? configs.videoModels : configs.textModels;

    const section = document.createElement("section");
    section.className = "model-section";
    section.dataset.modelKind = kind;

    const header = document.createElement("div");
    header.className = "model-section-header";

    const titleGroup = document.createElement("div");
    titleGroup.className = "model-section-title-group";

    const icon = document.createElement("span");
    icon.className = "model-section-icon" + (isVideo ? " video" : "");
    icon.innerHTML = isVideo ? VIDEO_ICON : TEXT_ICON;

    const heading = document.createElement("div");
    heading.className = "model-section-heading";
    const h3 = document.createElement("h3");
    h3.textContent = isVideo ? "视频模型配置区" : "文本模型配置区";
    const count = document.createElement("span");
    count.className = "model-section-count";
    const enabledCount = list.filter((m) => m.enabled).length;
    count.textContent = `${enabledCount}/${list.length} 已启用`;
    h3.append(count);

    const subtitle = document.createElement("p");
    subtitle.textContent = isVideo
      ? "配置用于实验录像理解、多帧解析或演示视频生成的模型接口与分辨率参数"
      : "配置用于对话推理、代码生成与定时任务的文本大模型，启用的模型将同步显示在输入框下拉列表中";
    heading.append(h3, subtitle);
    titleGroup.append(icon, heading);

    const addBtn = document.createElement("button");
    addBtn.type = "button";
    addBtn.className = "model-add-button";
    addBtn.innerHTML = PLUS_ICON + `<span>${isVideo ? "添加视频模型" : "添加文本模型"}</span>`;
    addBtn.addEventListener("click", () => {
      editing = { kind, id: null };
      render();
    });

    header.append(titleGroup, addBtn);
    section.append(header);

    const cardList = document.createElement("div");
    cardList.className = "model-card-list";

    for (const model of list) {
      cardList.append(renderModelCard(kind, model, list.length));
    }
    section.append(cardList);

    if (editing && editing.kind === kind) {
      const target = editing.id ? list.find((item) => item.id === editing.id) : null;
      section.append(renderEditorForm(kind, target));
    }

    return section;
  }

  function renderModelCard(kind, model, totalCount) {
    const isVideo = kind === "video";
    const card = document.createElement("article");
    card.className = "model-config-card" + (model.enabled ? "" : " is-disabled");

    const top = document.createElement("div");
    top.className = "model-card-top";

    const info = document.createElement("div");
    info.className = "model-card-info";

    const titleRow = document.createElement("div");
    titleRow.className = "model-card-title-row";

    const name = document.createElement("span");
    name.className = "model-card-name";
    name.textContent = model.name;

    const code = document.createElement("span");
    code.className = "model-card-id";
    code.textContent = model.modelId;
    titleRow.append(name, code);

    if (model.isDefault) {
      const tag = document.createElement("span");
      tag.className = "model-tag default";
      tag.textContent = "默认";
      titleRow.append(tag);
    }
    if (isVideo) {
      const cap = document.createElement("span");
      cap.className = "model-tag capability";
      cap.textContent = CAPABILITY_LABELS[model.capability] || "视频理解";
      titleRow.append(cap);
    }
    if (model.apiKey) {
      const keyTag = document.createElement("span");
      keyTag.className = "model-tag key-set";
      keyTag.textContent = "已配置 Key";
      titleRow.append(keyTag);
    }

    const meta = document.createElement("p");
    meta.className = "model-card-meta";
    const parts = [];
    if (model.baseUrl) parts.push(model.baseUrl);
    if (isVideo) {
      parts.push(`${model.resolution} · ${model.fps} fps · 最长 ${model.maxDuration}s`);
    } else {
      parts.push(`Max Tokens ${model.maxTokens} · Temp ${model.temperature}`);
    }
    if (model.desc) parts.push(model.desc);
    meta.textContent = parts.join("  |  ");

    info.append(titleRow, meta);

    const actions = document.createElement("div");
    actions.className = "model-card-actions";

    const switchLabel = document.createElement("label");
    switchLabel.className = "model-switch";
    switchLabel.title = model.enabled ? "已启用（点击停用）" : "已停用（点击启用）";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.checked = model.enabled;
    checkbox.setAttribute("aria-label", `${model.enabled ? "停用" : "启用"} ${model.name}`);
    checkbox.addEventListener("change", () => {
      const list = isVideo ? configs.videoModels : configs.textModels;
      if (!checkbox.checked && list.filter((item) => item.enabled).length <= 1) {
        checkbox.checked = true;
        notify?.("每个配置区至少保留一个已启用模型");
        return;
      }
      model.enabled = checkbox.checked;
      if (!model.enabled && model.isDefault) {
        model.isDefault = false;
        const fallback = list.find((item) => item.enabled);
        if (fallback) fallback.isDefault = true;
      }
      persist(`已${model.enabled ? "启用" : "停用"} ${model.name}`);
    });
    const track = document.createElement("span");
    track.className = "model-switch-track";
    switchLabel.append(checkbox, track);
    actions.append(switchLabel);

    if (!model.isDefault && model.enabled) {
      const defaultBtn = document.createElement("button");
      defaultBtn.type = "button";
      defaultBtn.className = "model-card-btn";
      defaultBtn.textContent = "设为默认";
      defaultBtn.addEventListener("click", () => {
        const list = isVideo ? configs.videoModels : configs.textModels;
        list.forEach((item) => { item.isDefault = item.id === model.id; });
        persist(`已将 ${model.name} 设为默认${isVideo ? "视频" : "文本"}模型`);
      });
      actions.append(defaultBtn);
    }

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "model-card-btn";
    editBtn.textContent = "编辑";
    editBtn.addEventListener("click", () => {
      editing = { kind, id: model.id };
      render();
    });
    actions.append(editBtn);

    if (totalCount > 1) {
      const deleteBtn = document.createElement("button");
      deleteBtn.type = "button";
      deleteBtn.className = "model-card-btn danger";
      deleteBtn.textContent = "删除";
      deleteBtn.addEventListener("click", () => {
        const key = isVideo ? "videoModels" : "textModels";
        configs[key] = configs[key].filter((item) => item.id !== model.id);
        if (editing?.id === model.id) editing = null;
        persist(`已删除模型 ${model.name}`);
      });
      actions.append(deleteBtn);
    }

    top.append(info, actions);
    card.append(top);
    return card;
  }

  function renderEditorForm(kind, model) {
    const isVideo = kind === "video";
    const isNew = !model;
    const form = document.createElement("form");
    form.className = "model-editor-form";

    const heading = document.createElement("h4");
    heading.className = "model-editor-title";
    heading.textContent = isNew
      ? (isVideo ? "新增视频模型配置" : "新增文本模型配置")
      : `编辑${isVideo ? "视频" : "文本"}模型：${model.name}`;
    form.append(heading);

    const grid = document.createElement("div");
    grid.className = "model-form-grid";

    const addInput = ({ name, label, value = "", placeholder = "", type = "text", required = false, full = false, min, max, step }) => {
      const field = document.createElement("div");
      field.className = "model-form-field" + (full ? " full" : "");
      const lbl = document.createElement("label");
      const id = `cfg-${kind}-${name}`;
      lbl.htmlFor = id;
      lbl.textContent = label;
      const input = document.createElement("input");
      input.id = id;
      input.name = name;
      input.type = type;
      input.value = value ?? "";
      input.placeholder = placeholder;
      input.required = required;
      if (min !== undefined) input.min = String(min);
      if (max !== undefined) input.max = String(max);
      if (step !== undefined) input.step = String(step);
      field.append(lbl, input);
      grid.append(field);
      return input;
    };

    addInput({ name: "name", label: "显示名称", value: model?.name || "", placeholder: isVideo ? "如：Gemini 2.5 Pro Video" : "如：DeepSeek-R1", required: true });
    addInput({ name: "modelId", label: "模型标识 (Model ID)", value: model?.modelId || "", placeholder: isVideo ? "如：gemini-2.5-pro" : "如：deepseek-reasoner", required: true });
    addInput({ name: "baseUrl", label: "接口地址 (Base URL)", value: model?.baseUrl || "", placeholder: "https://api.example.com/v1", type: "url", full: true });

    // API Key field with visibility toggle
    const keyField = document.createElement("div");
    keyField.className = "model-form-field full";
    const keyLbl = document.createElement("label");
    keyLbl.htmlFor = `cfg-${kind}-apiKey`;
    keyLbl.textContent = "API Key（选填，留空则沿用后端环境配置）";
    const keyWrap = document.createElement("div");
    keyWrap.className = "model-key-wrap";
    const keyInput = document.createElement("input");
    keyInput.id = `cfg-${kind}-apiKey`;
    keyInput.name = "apiKey";
    keyInput.type = "password";
    keyInput.value = model?.apiKey || "";
    keyInput.placeholder = "sk-...";
    keyInput.autocomplete = "off";
    const keyToggle = document.createElement("button");
    keyToggle.type = "button";
    keyToggle.className = "model-key-toggle";
    keyToggle.textContent = "显示";
    keyToggle.addEventListener("click", () => {
      const hidden = keyInput.type === "password";
      keyInput.type = hidden ? "text" : "password";
      keyToggle.textContent = hidden ? "隐藏" : "显示";
    });
    keyWrap.append(keyInput, keyToggle);
    keyField.append(keyLbl, keyWrap);
    grid.append(keyField);

    if (isVideo) {
      const capField = document.createElement("div");
      capField.className = "model-form-field";
      const capLbl = document.createElement("label");
      capLbl.htmlFor = "cfg-video-capability";
      capLbl.textContent = "模型能力";
      const capSelect = document.createElement("select");
      capSelect.id = "cfg-video-capability";
      capSelect.name = "capability";
      for (const [val, text] of Object.entries(CAPABILITY_LABELS)) {
        const opt = new Option(text, val);
        if ((model?.capability || "understand") === val) opt.selected = true;
        capSelect.add(opt);
      }
      capField.append(capLbl, capSelect);
      grid.append(capField);

      const resField = document.createElement("div");
      resField.className = "model-form-field";
      const resLbl = document.createElement("label");
      resLbl.htmlFor = "cfg-video-resolution";
      resLbl.textContent = "默认分辨率";
      const resSelect = document.createElement("select");
      resSelect.id = "cfg-video-resolution";
      resSelect.name = "resolution";
      for (const res of ["720p", "1080p", "4K"]) {
        const opt = new Option(res, res);
        if ((model?.resolution || "1080p") === res) opt.selected = true;
        resSelect.add(opt);
      }
      resField.append(resLbl, resSelect);
      grid.append(resField);

      addInput({ name: "fps", label: "抽帧 / 帧率 (FPS)", value: model?.fps ?? 1, type: "number", min: 0.2, max: 60, step: 0.2 });
      addInput({ name: "maxDuration", label: "单次最大时长 (秒)", value: model?.maxDuration ?? 60, type: "number", min: 5, max: 3600, step: 5 });
    } else {
      addInput({ name: "maxTokens", label: "最大输出 Token", value: model?.maxTokens ?? 8192, type: "number", min: 256, max: 131072, step: 256 });
      addInput({ name: "temperature", label: "采样温度 (Temperature)", value: model?.temperature ?? 0.7, type: "number", min: 0, max: 2, step: 0.1 });
    }

    addInput({ name: "desc", label: "备注说明", value: model?.desc || "", placeholder: isVideo ? "如：用于实验录像分析与异常帧定位" : "如：用于论文综述与代码调试", full: true });

    form.append(grid);

    const actions = document.createElement("div");
    actions.className = "model-editor-actions";
    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button";
    cancelBtn.className = "settings-btn-secondary";
    cancelBtn.textContent = "取消";
    cancelBtn.addEventListener("click", () => {
      editing = null;
      render();
    });

    const saveBtn = document.createElement("button");
    saveBtn.type = "submit";
    saveBtn.className = "settings-btn-primary";
    saveBtn.textContent = isNew ? "添加配置" : "保存修改";
    actions.append(cancelBtn, saveBtn);
    form.append(actions);

    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const fd = new FormData(form);
      const name = String(fd.get("name") || "").trim();
      const modelId = String(fd.get("modelId") || "").trim();
      if (!name || !modelId) {
        notify?.("请填写显示名称与模型标识");
        return;
      }

      const key = isVideo ? "videoModels" : "textModels";
      const list = configs[key];
      const nextEntry = isVideo
        ? {
            id: model?.id || `video-${crypto.randomUUID().slice(0, 8)}`,
            name,
            modelId,
            baseUrl: String(fd.get("baseUrl") || "").trim(),
            apiKey: String(fd.get("apiKey") || ""),
            capability: String(fd.get("capability") || "understand"),
            resolution: String(fd.get("resolution") || "1080p"),
            fps: Number(fd.get("fps")) || 1,
            maxDuration: Number(fd.get("maxDuration")) || 60,
            desc: String(fd.get("desc") || "").trim(),
            enabled: model ? model.enabled : true,
            isDefault: model ? model.isDefault : false,
          }
        : {
            id: model?.id || `text-${crypto.randomUUID().slice(0, 8)}`,
            name,
            modelId,
            baseUrl: String(fd.get("baseUrl") || "").trim(),
            apiKey: String(fd.get("apiKey") || ""),
            maxTokens: Number(fd.get("maxTokens")) || 8192,
            temperature: Number.isFinite(Number(fd.get("temperature"))) ? Number(fd.get("temperature")) : 0.7,
            desc: String(fd.get("desc") || "").trim(),
            enabled: model ? model.enabled : true,
            isDefault: model ? model.isDefault : false,
          };

      if (isNew) {
        list.push(nextEntry);
      } else {
        const idx = list.findIndex((item) => item.id === model.id);
        if (idx >= 0) list[idx] = nextEntry;
      }
      editing = null;
      persist(isNew ? `已添加${isVideo ? "视频" : "文本"}模型 ${name}` : `已保存 ${name} 的配置`);
    });

    requestAnimationFrame(() => {
      form.scrollIntoView({ behavior: "smooth", block: "nearest" });
      form.querySelector('input[name="name"]')?.focus({ preventScroll: true });
    });

    return form;
  }

  function render() {
    if (!bodyEl) return;
    bodyEl.replaceChildren();
    if (activeFilter === "all" || activeFilter === "text") {
      bodyEl.append(renderSection("text"));
    }
    if (activeFilter === "all" || activeFilter === "video") {
      bodyEl.append(renderSection("video"));
    }
  }

  navButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      activeFilter = btn.dataset.settingsSection || "all";
      editing = null;
      syncNav();
      render();
    });
  });

  closeBtn?.addEventListener("click", close);
  doneBtn?.addEventListener("click", close);
  resetBtn?.addEventListener("click", () => {
    if (!window.confirm("确定恢复默认文本模型与视频模型配置？已填写的自定义配置将被重置。")) return;
    editing = null;
    configs = resetModelConfigs();
    render();
    notify?.("已恢复默认模型配置");
  });

  dialog?.addEventListener("click", (event) => {
    if (event.target === dialog) close();
  });

  document.addEventListener("keydown", (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key === ",") {
      const shell = document.querySelector(".app-shell");
      if (shell?.hidden) return;
      event.preventDefault();
      if (dialog?.open) close();
      else open("all");
    }
  });

  return { open, close };
}
