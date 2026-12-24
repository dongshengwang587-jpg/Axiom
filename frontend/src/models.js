export const MODEL_STORAGE_KEY = "trainpilot.selected-model.v1";
export const MODEL_CONFIG_STORAGE_KEY = "trainpilot.model-configs.v1";

export const DEFAULT_TEXT_MODELS = [
  {
    id: "gpt-4o",
    name: "GPT-4o",
    modelId: "gpt-4o",
    baseUrl: "https://api.openai.com/v1",
    apiKey: "",
    desc: "均衡通用，适合日常科研协作",
    maxTokens: 8192,
    temperature: 0.7,
    enabled: true,
    isDefault: true,
  },
  {
    id: "deepseek-chat",
    name: "DeepSeek-V3",
    modelId: "deepseek-chat",
    baseUrl: "https://api.deepseek.com/v1",
    apiKey: "",
    desc: "高效代码与文献写作",
    maxTokens: 8192,
    temperature: 0.7,
    enabled: true,
    isDefault: false,
  },
  {
    id: "deepseek-reasoner",
    name: "DeepSeek-R1",
    modelId: "deepseek-reasoner",
    baseUrl: "https://api.deepseek.com/v1",
    apiKey: "",
    desc: "深度推理与复杂实验分析",
    maxTokens: 8192,
    temperature: 0.6,
    enabled: true,
    isDefault: false,
  },
  {
    id: "claude-sonnet-4",
    name: "Claude Sonnet 4",
    modelId: "claude-sonnet-4-20250514",
    baseUrl: "https://api.anthropic.com/v1",
    apiKey: "",
    desc: "长文本与工程代码理解",
    maxTokens: 8192,
    temperature: 0.7,
    enabled: true,
    isDefault: false,
  },
  {
    id: "gemini-2.5-pro",
    name: "Gemini 2.5 Pro",
    modelId: "gemini-2.5-pro",
    baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai",
    apiKey: "",
    desc: "多模态与综合文献梳理",
    maxTokens: 8192,
    temperature: 0.7,
    enabled: true,
    isDefault: false,
  },
];

export const DEFAULT_VIDEO_MODELS = [
  {
    id: "video-gemini-2.5-pro",
    name: "Gemini 2.5 Pro Video",
    modelId: "gemini-2.5-pro",
    baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai",
    apiKey: "",
    capability: "understand",
    resolution: "1080p",
    fps: 1,
    maxDuration: 120,
    desc: "实验录像分析与多帧时序理解",
    enabled: true,
    isDefault: true,
  },
  {
    id: "video-qwen-vl-max",
    name: "Qwen2.5-VL-Max",
    modelId: "qwen-vl-max-latest",
    baseUrl: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    apiKey: "",
    capability: "understand",
    resolution: "1080p",
    fps: 2,
    maxDuration: 60,
    desc: "中文学术视频与图表帧解析",
    enabled: true,
    isDefault: false,
  },
  {
    id: "video-wan-2.1",
    name: "Wan2.1-T2V",
    modelId: "wan2.1-t2v-plus",
    baseUrl: "https://dashscope.aliyuncs.com/api/v1",
    apiKey: "",
    capability: "generate",
    resolution: "720p",
    fps: 24,
    maxDuration: 10,
    desc: "科研演示与概念动画视频生成",
    enabled: false,
    isDefault: false,
  },
];

const listeners = new Set();

function cloneList(list) {
  return list.map((item) => ({ ...item }));
}

function normalizeModelList(rawList, fallbackList, kind) {
  if (!Array.isArray(rawList) || !rawList.length) return cloneList(fallbackList);
  const cleaned = rawList
    .filter((item) => item && typeof item.id === "string" && typeof item.name === "string" && item.name.trim())
    .map((item) => {
      if (kind === "video") {
        return {
          id: item.id,
          name: item.name.trim(),
          modelId: String(item.modelId || item.id).trim(),
          baseUrl: String(item.baseUrl || "").trim(),
          apiKey: String(item.apiKey || ""),
          capability: ["understand", "generate", "multimodal"].includes(item.capability)
            ? item.capability
            : "understand",
          resolution: ["720p", "1080p", "4K"].includes(item.resolution) ? item.resolution : "1080p",
          fps: Number.isFinite(Number(item.fps)) && Number(item.fps) > 0 ? Number(item.fps) : 1,
          maxDuration: Number.isFinite(Number(item.maxDuration)) && Number(item.maxDuration) > 0
            ? Number(item.maxDuration)
            : 60,
          desc: String(item.desc || "").trim(),
          enabled: item.enabled !== false,
          isDefault: Boolean(item.isDefault),
        };
      }
      return {
        id: item.id,
        name: item.name.trim(),
        modelId: String(item.modelId || item.id).trim(),
        baseUrl: String(item.baseUrl || "").trim(),
        apiKey: String(item.apiKey || ""),
        desc: String(item.desc || "").trim(),
        maxTokens: Number.isFinite(Number(item.maxTokens)) && Number(item.maxTokens) > 0
          ? Number(item.maxTokens)
          : 8192,
        temperature: Number.isFinite(Number(item.temperature))
          ? Math.min(2, Math.max(0, Number(item.temperature)))
          : 0.7,
        enabled: item.enabled !== false,
        isDefault: Boolean(item.isDefault),
      };
    });
  if (!cleaned.length) return cloneList(fallbackList);
  if (!cleaned.some((item) => item.isDefault && item.enabled)) {
    const firstEnabled = cleaned.find((item) => item.enabled) || cleaned[0];
    cleaned.forEach((item) => { item.isDefault = item.id === firstEnabled.id; });
  }
  return cleaned;
}

export function loadModelConfigs() {
  try {
    const raw = localStorage.getItem(MODEL_CONFIG_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      return {
        textModels: normalizeModelList(parsed?.textModels, DEFAULT_TEXT_MODELS, "text"),
        videoModels: normalizeModelList(parsed?.videoModels, DEFAULT_VIDEO_MODELS, "video"),
      };
    }
  } catch {
    // Fall back to default model configurations when storage is unavailable or corrupted.
  }
  return {
    textModels: cloneList(DEFAULT_TEXT_MODELS),
    videoModels: cloneList(DEFAULT_VIDEO_MODELS),
  };
}

export function saveModelConfigs(configs) {
  const normalized = {
    textModels: normalizeModelList(configs?.textModels, DEFAULT_TEXT_MODELS, "text"),
    videoModels: normalizeModelList(configs?.videoModels, DEFAULT_VIDEO_MODELS, "video"),
  };
  try {
    localStorage.setItem(MODEL_CONFIG_STORAGE_KEY, JSON.stringify(normalized));
  } catch {
    // Ignore quota errors and still notify listeners in current session.
  }
  for (const listener of listeners) {
    try { listener(normalized); } catch { /* Ignore individual listener errors. */ }
  }
  return normalized;
}

export function resetModelConfigs() {
  return saveModelConfigs({
    textModels: cloneList(DEFAULT_TEXT_MODELS),
    videoModels: cloneList(DEFAULT_VIDEO_MODELS),
  });
}

export function subscribeModelConfigs(callback) {
  listeners.add(callback);
  return () => listeners.delete(callback);
}

export function getSelectableTextModels() {
  const { textModels } = loadModelConfigs();
  const enabled = textModels.filter((model) => model.enabled);
  return enabled.length ? enabled : textModels;
}

export const AVAILABLE_MODELS = DEFAULT_TEXT_MODELS;
export const DEFAULT_MODEL_ID = DEFAULT_TEXT_MODELS[0].id;

export function getDefaultTextModelId() {
  const selectable = getSelectableTextModels();
  return (selectable.find((model) => model.isDefault) || selectable[0])?.id || DEFAULT_MODEL_ID;
}

export function isValidModelId(id) {
  return typeof id === "string" && getSelectableTextModels().some((model) => model.id === id);
}

export function getModelName(id) {
  const { textModels } = loadModelConfigs();
  const found = textModels.find((model) => model.id === id);
  if (found) return found.name;
  const fallback = DEFAULT_TEXT_MODELS.find((model) => model.id === id);
  return fallback ? fallback.name : (getSelectableTextModels()[0]?.name || "GPT-4o");
}

export function loadSavedModel() {
  try {
    const saved = localStorage.getItem(MODEL_STORAGE_KEY);
    if (isValidModelId(saved)) return saved;
  } catch {
    // Ignore storage access failures and fall back to default model.
  }
  return getDefaultTextModelId();
}

export function savePreferredModel(modelId) {
  if (!isValidModelId(modelId)) return;
  try {
    localStorage.setItem(MODEL_STORAGE_KEY, modelId);
  } catch {
    // Keep selection in memory when storage is unavailable.
  }
}

export function createModelPicker({ root, initialModel = DEFAULT_MODEL_ID, onChange }) {
  const trigger = root?.querySelector(".model-select-trigger");
  const label = root?.querySelector(".model-select-label");
  const menu = root?.querySelector(".model-select-menu");
  let value = isValidModelId(initialModel) ? initialModel : getDefaultTextModelId();

  function close() {
    if (!menu || !trigger) return;
    menu.hidden = true;
    trigger.setAttribute("aria-expanded", "false");
  }

  function render() {
    if (!label || !menu) return;
    const models = getSelectableTextModels();
    const current = models.find((item) => item.id === value) || models[0];
    if (!current) return;
    value = current.id;
    label.textContent = current.name;
    menu.replaceChildren();
    for (const model of models) {
      const option = document.createElement("button");
      option.type = "button";
      option.className = "model-option";
      option.setAttribute("role", "option");
      option.setAttribute("aria-selected", model.id === current.id ? "true" : "false");

      const copy = document.createElement("span");
      copy.className = "model-option-copy";
      const name = document.createElement("span");
      name.className = "model-option-name";
      name.textContent = model.name;
      const desc = document.createElement("span");
      desc.className = "model-option-desc";
      desc.textContent = model.desc || model.modelId;
      copy.append(name, desc);

      const check = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      check.setAttribute("viewBox", "0 0 24 24");
      check.setAttribute("aria-hidden", "true");
      check.setAttribute("class", "model-option-check");
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      path.setAttribute("d", "m5 12.5 4.2 4.2L19 7");
      check.append(path);

      option.append(copy, check);
      option.addEventListener("click", () => {
        setValue(model.id, { notify: true });
        close();
      });
      menu.append(option);
    }
  }

  function setValue(nextId, { notify = false } = {}) {
    const resolved = isValidModelId(nextId) ? nextId : getDefaultTextModelId();
    value = resolved;
    render();
    if (notify && typeof onChange === "function") onChange(value);
  }

  function setDisabled(disabled) {
    if (!trigger) return;
    trigger.disabled = Boolean(disabled);
    if (disabled) close();
  }

  trigger?.addEventListener("click", () => {
    if (!menu || trigger.disabled) return;
    const willOpen = menu.hidden;
    menu.hidden = !willOpen;
    trigger.setAttribute("aria-expanded", willOpen ? "true" : "false");
  });

  document.addEventListener("click", (event) => {
    if (root && !root.contains(event.target)) close();
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") close();
  });

  subscribeModelConfigs(() => {
    render();
  });

  render();

  return {
    getValue: () => value,
    setValue,
    setDisabled,
    close,
  };
}
