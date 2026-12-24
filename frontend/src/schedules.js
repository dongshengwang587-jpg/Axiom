import {
  DEFAULT_MODEL_ID,
  createModelPicker,
  getModelName,
  isValidModelId,
  loadSavedModel,
  savePreferredModel,
} from "./models.js";

// These plans are browser-local. Saving one never sends a chat message or starts a run.
const STORAGE_KEY = "trainpilot.local-schedules.v1";

export function createSchedules({ notify, closeSidebar }) {
  const form = document.querySelector("#schedule-form");
  const input = document.querySelector("#schedule-input");
  const repeat = document.querySelector("#schedule-repeat");
  const time = document.querySelector("#schedule-time");
  const save = document.querySelector("#save-schedule");
  const search = document.querySelector("#schedule-search");
  const list = document.querySelector("#schedule-list");
  const toggle = document.querySelector("#toggle-schedule");
  const modelPicker = createModelPicker({
    root: document.querySelector("#schedule-model-picker"),
    initialModel: loadSavedModel(),
    onChange(modelId) {
      if (!selected) savePreferredModel(modelId);
    },
  });
  const labels = new Map(Array.from(repeat.options, option => [option.value, option.text]));
  let tasks = [];
  let selected = null;
  let snapshot = null;

  function readTasks() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      const data = raw === null ? [] : JSON.parse(raw);
      if (!Array.isArray(data) || !data.every(task => task && typeof task.id === "string"
        && typeof task.content === "string" && task.content.trim() && labels.has(task.repeat)
        && /^([01]\d|2[0-3]):[0-5]\d$/.test(task.time) && typeof task.paused === "boolean"
        && (task.model === undefined || isValidModelId(task.model)))) {
        throw new Error("Invalid schedule data");
      }
      tasks = data;
      snapshot = raw;
    } catch {
      notify("无法读取本地定时任务，请检查浏览器存储。");
    }
  }

  function persist(next) {
    try {
      if (localStorage.getItem(STORAGE_KEY) !== snapshot) {
        notify("本地任务已在其他页面更改，请刷新后再试。");
        return false;
      }
      const raw = JSON.stringify(next);
      localStorage.setItem(STORAGE_KEY, raw);
      snapshot = raw;
      tasks = next;
      return true;
    } catch {
      notify("保存失败，请检查浏览器是否允许本地存储或空间是否充足。");
      return false;
    }
  }

  function when(task) {
    const modelLabel = getModelName(task.model || DEFAULT_MODEL_ID);
    return labels.get(task.repeat) + " " + task.time + " · " + modelLabel + (task.paused ? " · 已暂停" : "");
  }

  function renderList() {
    const query = search.value.trim().toLocaleLowerCase();
    list.replaceChildren();
    for (const task of tasks) {
      if (query && !(task.content + " " + when(task)).toLocaleLowerCase().includes(query)) continue;
      const button = document.createElement("button");
      button.type = "button";
      button.className = "conversation-item schedule-item";
      button.classList.toggle("active", task.id === selected?.id);
      button.setAttribute("aria-current", task.id === selected?.id ? "true" : "false");
      const title = document.createElement("span");
      title.textContent = task.content;
      const timing = document.createElement("small");
      timing.textContent = when(task);
      button.append(title, timing);
      button.addEventListener("click", () => {
        if (task === selected) closeSidebar();
        else if (canLeave()) openTask(task);
      });
      list.append(button);
    }
    if (!list.childElementCount) {
      const empty = document.createElement("div");
      empty.className = "sidebar-empty";
      empty.textContent = query ? "没有匹配的任务" : "还没有定时任务";
      list.append(empty);
    }
  }

  function resize() {
    input.style.height = "auto";
    if (input.value) input.style.height = Math.min(input.scrollHeight, 180) + "px";
  }

  function canLeave() {
    const baselineModel = selected ? (selected.model || DEFAULT_MODEL_ID) : loadSavedModel();
    const dirty = input.value.trim() !== (selected?.content ?? "")
      || repeat.value !== (selected?.repeat ?? "daily") || time.value !== (selected?.time ?? "09:00")
      || modelPicker.getValue() !== baselineModel;
    return !dirty || window.confirm("放弃尚未保存的修改？");
  }

  function renderDetail() {
    document.querySelector("#schedule-welcome").hidden = Boolean(selected);
    document.querySelector("#schedule-detail").hidden = !selected;
    document.querySelector("#schedule-title").textContent = selected ? "任务详情" : "新建定时任务";
    document.querySelector("#schedule-label").textContent = selected ? "编辑任务" : "任务内容";
    save.title = selected ? "保存修改" : "保存任务";
    save.setAttribute("aria-label", save.title);
    document.querySelector("#schedule-content").textContent = selected?.content ?? "";
    document.querySelector("#schedule-when").textContent = selected ? when(selected) : "";
    toggle.textContent = selected?.paused ? "恢复计划" : "暂停计划";
    renderList();
  }

  function openTask(task) {
    selected = task;
    form.reset();
    if (task) {
      input.value = task.content;
      repeat.value = task.repeat;
      time.value = task.time;
      modelPicker.setValue(task.model || DEFAULT_MODEL_ID);
    } else {
      modelPicker.setValue(loadSavedModel());
    }
    input.setCustomValidity("");
    renderDetail();
    document.querySelector(".schedule-scroll").scrollTop = 0;
    resize();
    closeSidebar();
  }

  function startNew() {
    if (!canLeave()) return;
    search.value = "";
    openTask(null);
    input.focus();
  }

  document.querySelector("#new-schedule").addEventListener("click", startNew);
  document.querySelectorAll(".schedule-templates button").forEach(button => {
    button.addEventListener("click", () => {
      if (input.value.trim() && !window.confirm("用模板替换当前任务内容和时间？")) return;
      input.value = button.dataset.prompt;
      repeat.value = button.dataset.repeat;
      time.value = button.dataset.time;
      input.setCustomValidity("");
      resize();
      input.focus();
    });
  });
  search.addEventListener("input", renderList);
  input.addEventListener("input", () => {
    input.setCustomValidity("");
    resize();
  });
  input.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    const content = input.value.trim();
    if (!content) {
      input.setCustomValidity("请填写任务内容");
      input.reportValidity();
      return;
    }
    const task = {
      id: selected?.id ?? crypto.getRandomValues(new Uint32Array(4)).join("-"),
      content, repeat: repeat.value, time: time.value,
      model: modelPicker.getValue(),
      paused: selected?.paused ?? false,
    };
    if (!persist([task, ...tasks.filter(item => item.id !== task.id)])) return;
    search.value = "";
    openTask(task);
    list.scrollTop = 0;
    notify("定时任务已保存到当前浏览器");
  });
  toggle.addEventListener("click", () => {
    const updated = { ...selected, paused: !selected.paused };
    if (!persist(tasks.map(task => task === selected ? updated : task))) return;
    selected = updated;
    renderDetail();
  });
  document.querySelector("#delete-schedule").addEventListener("click", () => {
    if (!window.confirm("删除这条定时任务及其未保存的修改？")) return;
    if (!persist(tasks.filter(task => task !== selected))) return;
    openTask(null);
    notify("已删除定时任务");
  });

  readTasks();
  renderDetail();
  return { startNew, show: resize };
}
