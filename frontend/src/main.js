import "./style.css";
import "./approvals.css";
import "./tool-activity.css";
import "./attachments.css";
import "./chat-page.css";
import "./workspaces.css";
import "./schedules.css";
import "./split-pane.css";
import "./citations.css";
import { returnToLogin, verifyWorkspace } from "./auth.js";
import { createSchedules } from "./schedules.js";
import { createSplitPane } from "./split-pane.js";
import { enhanceAssistantCitations } from "./citations.js";
import { createWorkspaces } from "./workspaces.js";
import { createAttachmentUI, renderMessageAttachments } from "./attachments.js";
import { createToolActivityUI } from "./tool-activity.js";
import { createApprovalUI } from "./approvals.js";
import { initAssistantIdentity } from "./assistant-identity.js";
import { createModelPicker, loadSavedModel, savePreferredModel } from "./models.js";
import DOMPurify from "dompurify";
import { marked } from "marked";

const API_ROOT = "/conversations/v1/conversations";
const state = {
  conversations: [],
  activeId: null,
  messagesByConversation: new Map(),
  pendingByConversation: new Map(),
  activeView: "chat",
  mode: "general",
  projectId: null,
  temporaryChat: false,
  selectedModel: loadSavedModel(),
  editingMessageId: null,
};

const el = {
  list: document.querySelector("#conversation-list"),
  search: document.querySelector("#conversation-search"),
  title: document.querySelector("#conversation-title"),
  scroll: document.querySelector("#chat-scroll"),
  welcome: document.querySelector("#welcome-screen"),
  messages: document.querySelector("#messages"),
  form: document.querySelector("#chat-form"),
  input: document.querySelector("#message-input"),
  send: document.querySelector("#send-button"),
  composerStatus: document.querySelector("#composer-status"),
  temporaryChatButton: document.querySelector("#temporary-chat-button"),
  conversationPanelButton: document.querySelector("#conversation-panel-button"),
  temporaryChatNotice: document.querySelector("#temporary-chat-notice"),
  modelPicker: document.querySelector("#model-picker"),
  toast: document.querySelector("#toast"),
  backdrop: document.querySelector("#sidebar-backdrop"),
};

const chatModelPicker = createModelPicker({
  root: el.modelPicker,
  initialModel: state.selectedModel,
  onChange(modelId) {
    state.selectedModel = modelId;
    savePreferredModel(modelId);
  },
});

const splitPane = createSplitPane({
  root: document.querySelector("#split-pane"),
  notify: showToast,
});

const approvalUI = createApprovalUI({
  api, apiRoot: API_ROOT, rerender: renderActiveConversation,
  ensureRun: ensureApprovalRun, notify: showToast,
});

const toolActivityUI = createToolActivityUI({ api, apiRoot: API_ROOT, rerender: renderActiveConversation, ensureRun: ensureApprovalRun });

const drafts = new Map();
const makeDraft = (conversationId = null) => ({ conversationId, projectId: state.projectId, mode: state.mode, text: "", attachments: [], sending: false, creating: null });
let blankDraft = makeDraft();

function getDraft() {
  if (!state.activeId) return blankDraft;
  if (!drafts.has(state.activeId)) drafts.set(state.activeId, makeDraft(state.activeId));
  return drafts.get(state.activeId);
}

function canEditDraft(draft) {
  return !draft.sending && !state.pendingByConversation.has(draft.conversationId);
}

const attachmentUI = createAttachmentUI({
  api, apiRoot: API_ROOT, getDraft, ensureConversation: ensureDraftConversation,
  changed: updateComposer, notify: showToast, canEdit: canEditDraft,
});

function updateComposer() {
  const draft = getDraft();
  const uploading = draft.attachments.some((item) => item.status === "uploading");
  const failed = draft.attachments.some((item) => item.status === "failed");
  const pending = state.pendingByConversation.has(state.activeId);
  el.composerStatus.textContent = draft.sending ? "正在发送…"
    : uploading ? "附件上传中…"
    : failed ? "附件上传失败，请重试或移除"
    : approvalUI.hasPending(state.activeId) ? "等待你批准工具操作"
    : pending ? "Axiom 正在处理"
    : draft.attachments.length ? `${draft.attachments.length} 个附件已就绪` : "等待你的问题";
  el.composerStatus.hidden = !draft.sending && !uploading && !failed && !pending
    && !approvalUI.hasPending(state.activeId) && !draft.attachments.length;
  el.send.disabled = draft.sending || pending || uploading || failed;
  el.input.readOnly = draft.sending;
  attachmentUI.render();
  const needsProject = state.mode === "project" && !state.projectId;
  chatModelPicker.setDisabled(needsProject);
  if (needsProject) {
    el.send.disabled = true;
    el.input.readOnly = true;
    document.querySelector("#attachment-button").disabled = true;
  }
  el.form.hidden = needsProject;
}

function showDraft() {
  el.input.value = getDraft().text;
  resizeInput();
  updateComposer();
}

async function ensureDraftConversation(draft, title) {
  if (draft.mode === "project" && !draft.projectId) throw new Error("请先创建或选择项目");
  if (draft.conversationId) return draft.conversationId;
  if (!draft.creating) {
    draft.creating = createConversation((draft.text.trim() || title).slice(0, 42), draft)
      .then((conversation) => conversation.id)
      .finally(() => { draft.creating = null; });
  }
  return draft.creating;
}

function ensureApprovalRun(conversationId, runId) {
  if (state.pendingByConversation.has(conversationId)) return;
  const placeholderId = "pending-" + runId;
  const messages = state.messagesByConversation.get(conversationId) || [];
  if (!messages.some((message) => message.id === placeholderId)) {
    messages.push({ id: placeholderId, role: "assistant", content: "", localPending: true, metadata: { run_id: runId } });
  }
  state.messagesByConversation.set(conversationId, messages);
  startEventStream(conversationId, runId,
    `${API_ROOT}/${encodeURIComponent(conversationId)}/runs/${encodeURIComponent(runId)}/events`, placeholderId);
}

let toastTimer;

function showToast(message) {
  el.toast.textContent = message;
  el.toast.classList.add("visible");
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => el.toast.classList.remove("visible"), 3200);
}

function normalizeAssistantContent(value) {
  const content = String(value ?? "");
  const isQuotedLegacyValue = content.startsWith('"') && content.endsWith('"');
  const hasEscapedLineBreak = content.includes("\\n") || content.includes("\\r");
  if (!isQuotedLegacyValue || !hasEscapedLineBreak) return content;

  try {
    const decoded = JSON.parse(content);
    return typeof decoded === "string" ? decoded : content;
  } catch {
    return content;
  }
}

async function api(path, options = {}) {
  if (options.method && options.method !== "GET" && !(await verifyWorkspace())) {
    throw new Error("登录已失效，请重新登录。");
  }
  const response = await fetch(path, {
    ...options,
    headers: {
      ...(options.body && !(options.body instanceof FormData) ? { "Content-Type": "application/json" } : {}),
      ...options.headers,
    },
  });
  if (response.status === 401) {
    returnToLogin("#expired");
    throw new Error("登录已失效，请重新登录。");
  }
  if (!response.ok) {
    let detail = "请求失败（" + response.status + "）";
    try {
      const body = await response.json();
      detail = body.detail || body.message || detail;
      if (Array.isArray(detail)) detail = detail.map((item) => item.msg || "参数不正确").join("；");
    } catch {
      // Keep the status-based message for non-JSON errors.
    }
    throw new Error(detail);
  }
  return response.status === 204 ? null : response.json();
}

function sortedConversations(items) {
  return [...items].sort((a, b) => {
    const first = Date.parse(a.updated_at || a.created_at || "") || 0;
    const second = Date.parse(b.updated_at || b.created_at || "") || 0;
    return second - first;
  });
}

async function loadConversations({ chooseFirst = false } = {}) {
  const items = await api(API_ROOT + "?limit=100");
  const stored = Array.isArray(items) ? items : [];
  const localDrafts = state.conversations.filter((item) => !stored.some((entry) => entry.id === item.id)
    && (item.id === state.activeId || drafts.get(item.id)?.attachments.length || drafts.get(item.id)?.text));
  state.conversations = sortedConversations([...stored, ...localDrafts]);
  renderConversations();

  if (state.activeId && !state.conversations.some((item) => item.id === state.activeId)) {
    state.activeId = null;
  }
  if (!state.activeId && chooseFirst && state.conversations.length
      && !blankDraft.text && !blankDraft.attachments.length && !blankDraft.creating && !blankDraft.sending) {
    await selectConversation(state.conversations[0].id);
  } else {
    renderActiveConversation();
  }
}

function renderConversations() {
  const query = el.search.value.trim().toLocaleLowerCase();
  const visible = state.conversations.filter((item) =>
    workspaces.belongsTo(item.id, state.projectId) && !(state.mode === "project" && !state.projectId)
      && String(item.title || "新对话").toLocaleLowerCase().includes(query),
  );
  el.list.replaceChildren();

  if (!visible.length) {
    const empty = document.createElement("div");
    empty.className = "sidebar-empty";
    empty.textContent = query ? "没有匹配的对话" : "还没有对话记录";
    el.list.append(empty);
    return;
  }

  for (const conversation of visible) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "conversation-item" + (conversation.id === state.activeId ? " active" : "");
    button.title = conversation.title || "新对话";
    button.addEventListener("click", () => selectConversation(conversation.id));

    const title = document.createElement("span");
    title.className = "conversation-item-title";
    const titleText = document.createElement("span");
    titleText.className = "conversation-item-title-text";
    titleText.textContent = conversation.title || "新对话";
    title.append(titleText);
    button.append(title);
    button.addEventListener("pointerenter", () => updateConversationTitleOverflow(button));
    button.addEventListener("focusin", () => updateConversationTitleOverflow(button));
    el.list.append(button);
  }
  requestAnimationFrame(refreshConversationTitleOverflows);
}

function updateConversationTitleOverflow(button) {
  const title = button.querySelector(".conversation-item-title");
  const text = button.querySelector(".conversation-item-title-text");
  if (!title || !text || title.clientWidth <= 0) return;
  const overflow = Math.ceil(text.scrollWidth - title.clientWidth);
  if (overflow > 2) {
    const distance = overflow + 14;
    button.classList.add("is-overflowing");
    text.style.setProperty("--scroll-distance", `-${distance}px`);
    text.style.setProperty("--scroll-duration", `${Math.max(2.4, distance / 36).toFixed(2)}s`);
  } else {
    button.classList.remove("is-overflowing");
    text.style.removeProperty("--scroll-distance");
    text.style.removeProperty("--scroll-duration");
  }
}

function refreshConversationTitleOverflows() {
  for (const button of el.list.querySelectorAll(".conversation-item")) {
    updateConversationTitleOverflow(button);
  }
}

if (typeof ResizeObserver !== "undefined" && el.list) {
  new ResizeObserver(() => refreshConversationTitleOverflows()).observe(el.list);
}

function normalizeMessage(message) {
  const role = message.role || "assistant";
  const content = message.content || "";
  return {
    id: message.id || crypto.randomUUID(),
    role,
    content: role === "assistant" ? normalizeAssistantContent(content) : content,
    created_at: message.created_at || null,
    metadata: message.metadata || {},
  };
}

async function selectConversation(conversationId) {
  getDraft().text = el.input.value;
  state.activeId = conversationId;
  state.editingMessageId = null;
  showDraft();
  if (state.activeView !== "chat") switchView("chat");
  closeMobileSidebar();
  renderConversations();
  renderActiveConversation();

  try {
    const stored = await api(API_ROOT + "/" + encodeURIComponent(conversationId) + "/messages");
    const pending = (state.messagesByConversation.get(conversationId) || []).filter((message) => message.localPending);
    const messages = Array.isArray(stored) ? stored.map(normalizeMessage) : [];
    state.messagesByConversation.set(conversationId, [...messages, ...pending]);
    await approvalUI.restore(conversationId);
    await toolActivityUI.restore(conversationId);
    if (state.activeId === conversationId) renderActiveConversation();
  } catch (error) {
    showToast("无法读取会话：" + error.message);
  }
}

function renderActiveConversation() {
  const conversation = state.conversations.find((item) => item.id === state.activeId);
  el.title.textContent = conversation?.title || "新对话";

  const messages = state.activeId ? state.messagesByConversation.get(state.activeId) || [] : [];
  const isWelcome = messages.length === 0;
  el.welcome.hidden = !isWelcome;
  document.querySelector("#chat-view").classList.toggle("is-welcome", isWelcome);
  // Move the existing composer so attachment bindings and draft state remain intact.
  const composer = el.form.closest(".composer-area");
  const destination = document.querySelector(isWelcome ? "#welcome-composer-slot" : "#chat-view");
  if (composer.parentElement !== destination) {
    const focused = document.activeElement === el.input;
    destination.append(composer);
    if (focused) el.input.focus({ preventScroll: true });
  }
  // Recalculate after welcome styles and composer placement have changed.
  resizeInput();
  el.messages.replaceChildren();
  for (const message of messages) {
    el.messages.append(renderMessage(message));
  }
  approvalUI.render(el.messages, state.activeId);

  syncTemporaryChatUI();
  updateComposer();
  if (messages.length && !state.editingMessageId) scrollToBottom();
}

function syncTemporaryChatUI() {
  const isGeneral = state.mode === "general";
  const messages = state.activeId ? state.messagesByConversation.get(state.activeId) || [] : [];
  const hasConversation = messages.length > 0;
  const active = isGeneral && !hasConversation && state.temporaryChat;
  if (el.temporaryChatButton) {
    el.temporaryChatButton.hidden = !isGeneral || hasConversation;
    el.temporaryChatButton.setAttribute("aria-pressed", state.temporaryChat ? "true" : "false");
    el.temporaryChatButton.title = state.temporaryChat ? "关闭临时对话" : "开启临时对话";
  }
  if (el.conversationPanelButton) {
    el.conversationPanelButton.hidden = !isGeneral || !hasConversation;
    el.conversationPanelButton.setAttribute("aria-pressed", splitPane.isOpen() ? "true" : "false");
  }
  if (!isGeneral || !hasConversation) {
    splitPane.close();
  }
  if (el.temporaryChatNotice) {
    el.temporaryChatNotice.hidden = !active;
  }
}

function renderMessage(message) {
  const row = document.createElement("article");
  const isUser = message.role === "user";
  row.className = "message-row " + (isUser ? "user-message" : "assistant-message");

  const body = document.createElement("div");
  body.className = "message-body";

  if (isUser && state.editingMessageId === message.id) {
    body.classList.add("is-editing");
    body.append(renderInlineMessageEditor(message));
    if (message.metadata?.attachments?.length) body.append(renderMessageAttachments(message.metadata.attachments));
    row.append(body);
    return row;
  }

  const bubble = document.createElement("div");
  bubble.className = "message-bubble " + (isUser ? "user-bubble" : "assistant-bubble");

  if (message.localPending) {
    bubble.classList.add("thinking-bubble");
    bubble.innerHTML = '<span class="thinking-dots"><i></i><i></i><i></i></span><span>正在整理结果…</span>';
  } else if (isUser) {
    bubble.textContent = message.content;
  } else {
    const renderedMarkdown = marked.parse(message.content, { async: false });
    bubble.innerHTML = DOMPurify.sanitize(renderedMarkdown, {
      USE_PROFILES: { html: true },
    });
    enhanceAssistantCitations(bubble);
  }
  if (message.metadata?.status === "failed" || message.metadata?.status === "cancelled") {
    bubble.classList.add("message-error");
  }

  body.append(bubble);
  if (message.metadata?.attachments?.length) body.append(renderMessageAttachments(message.metadata.attachments));
  if (isUser) body.append(renderUserMessageActions(message));
  else if (!message.localPending) body.append(renderAssistantMessageActions(message, bubble));
  row.append(body);
  return row;
}

function renderInlineMessageEditor(message) {
  const form = document.createElement("form");
  form.className = "inline-message-editor";

  const textarea = document.createElement("textarea");
  textarea.className = "inline-message-input";
  textarea.value = message.content || "";
  textarea.rows = 1;
  textarea.maxLength = 10000;
  textarea.setAttribute("aria-label", "修改消息内容");

  const fitHeight = () => {
    textarea.style.height = "auto";
    textarea.style.height = Math.min(Math.max(textarea.scrollHeight, 44), 260) + "px";
  };

  const actions = document.createElement("div");
  actions.className = "inline-edit-actions";

  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "inline-edit-cancel";
  cancelBtn.textContent = "取消";

  const saveBtn = document.createElement("button");
  saveBtn.type = "submit";
  saveBtn.className = "inline-edit-submit";
  saveBtn.textContent = "发送";

  const cancelEdit = () => {
    state.editingMessageId = null;
    renderActiveConversation();
  };

  cancelBtn.addEventListener("click", cancelEdit);
  textarea.addEventListener("input", () => {
    fitHeight();
    saveBtn.disabled = !textarea.value.trim();
  });
  textarea.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      cancelEdit();
      return;
    }
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const nextText = textarea.value.trim();
    if (!nextText) {
      showToast("消息内容不能为空");
      textarea.focus();
      return;
    }
    if (state.pendingByConversation.has(state.activeId)) {
      showToast("当前对话正在处理中，请稍后再发送");
      return;
    }
    saveBtn.disabled = true;
    cancelBtn.disabled = true;
    textarea.readOnly = true;
    saveBtn.textContent = "发送中…";
    try {
      await submitEditedMessage(message, nextText);
    } catch (error) {
      showToast("消息未能发送：" + error.message);
      saveBtn.disabled = false;
      cancelBtn.disabled = false;
      textarea.readOnly = false;
      saveBtn.textContent = "发送";
      textarea.focus();
    }
  });

  actions.append(cancelBtn, saveBtn);
  form.append(textarea, actions);
  requestAnimationFrame(() => {
    fitHeight();
    textarea.focus({ preventScroll: true });
    const end = textarea.value.length;
    textarea.setSelectionRange(end, end);
  });
  return form;
}

async function submitEditedMessage(originalMessage, nextText) {
  const conversationId = state.activeId;
  if (!conversationId) return;

  const accepted = await api(API_ROOT + "/" + encodeURIComponent(conversationId) + "/messages", {
    method: "POST",
    body: JSON.stringify({ question: nextText, attachment_ids: [] }),
  });

  const existing = state.messagesByConversation.get(conversationId) || [];
  const index = existing.findIndex((item) => item.id === originalMessage.id);
  const prefix = index >= 0 ? existing.slice(0, index) : existing;

  const updatedUserMessage = {
    id: "user-" + accepted.run_id,
    role: "user",
    content: nextText,
    metadata: { run_id: accepted.run_id },
    created_at: new Date().toISOString(),
  };
  const placeholderId = "pending-" + accepted.run_id;
  const assistantPlaceholder = {
    id: placeholderId,
    role: "assistant",
    content: "",
    localPending: true,
    metadata: { run_id: accepted.run_id },
  };

  state.editingMessageId = null;
  state.messagesByConversation.set(conversationId, [...prefix, updatedUserMessage, assistantPlaceholder]);
  renderConversations();
  renderActiveConversation();
  scrollToBottom();
  startEventStream(conversationId, accepted.run_id, accepted.events_url, placeholderId);
  loadConversations({ chooseFirst: false }).catch(() => {});
}

const COPY_ICON_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="8" width="11" height="11" rx="2.5"/><path d="M9 8V6.5A2.5 2.5 0 0 1 11.5 4h6A2.5 2.5 0 0 1 20 6.5v6a2.5 2.5 0 0 1-2.5 2.5H15"/></svg>';
const CHECK_ICON_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12.5 4.2 4.2L19 7"/></svg>';
const EDIT_ICON_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M16.5 3.8a2.2 2.2 0 0 1 3.1 3.1L8.4 18.1 4 19.5l1.4-4.4L16.5 3.8Z"/><path d="m14.2 6.1 3.1 3.1"/></svg>';
const MORE_ICON_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6" cy="12" r="1.45" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.45" fill="currentColor" stroke="none"/><circle cx="18" cy="12" r="1.45" fill="currentColor" stroke="none"/></svg>';
const RETRY_ICON_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 7v5h-5"/><path d="M4 17v-5h5"/><path d="M18.6 9A7 7 0 0 0 6.3 7.3L4 9.5"/><path d="M5.4 15a7 7 0 0 0 12.3 1.7L20 14.5"/></svg>';
const BRANCH_ICON_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="7" cy="6.5" r="2.2"/><circle cx="7" cy="17.5" r="2.2"/><circle cx="17" cy="9" r="2.2"/><path d="M7 8.7v6.6"/><path d="M17 11.2c0 3-2.4 4.3-10 4.3"/></svg>';

function formatMessageTime(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const now = new Date();
  const time = `${date.getHours()}:${String(date.getMinutes()).padStart(2, "0")}`;
  const isToday = date.getFullYear() === now.getFullYear()
    && date.getMonth() === now.getMonth()
    && date.getDate() === now.getDate();
  if (isToday) return `今天，${time}`;
  return `${date.getMonth() + 1}月${date.getDate()}日，${time}`;
}

async function copyText(text) {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const helper = document.createElement("textarea");
  helper.value = text;
  helper.setAttribute("readonly", "");
  helper.style.position = "fixed";
  helper.style.opacity = "0";
  document.body.append(helper);
  helper.select();
  document.execCommand("copy");
  helper.remove();
}

function renderUserMessageActions(message) {
  const actions = document.createElement("div");
  actions.className = "user-message-actions";

  const copyBtn = document.createElement("button");
  copyBtn.type = "button";
  copyBtn.className = "message-action-button";
  copyBtn.setAttribute("aria-label", "复制消息");
  copyBtn.title = "复制";
  copyBtn.innerHTML = COPY_ICON_SVG;
  let resetTimer;
  copyBtn.addEventListener("click", async () => {
    try {
      await copyText(message.content || "");
      copyBtn.classList.add("is-copied");
      copyBtn.innerHTML = CHECK_ICON_SVG;
      window.clearTimeout(resetTimer);
      resetTimer = window.setTimeout(() => {
        copyBtn.classList.remove("is-copied");
        copyBtn.innerHTML = COPY_ICON_SVG;
      }, 1600);
      showToast("已复制到剪贴板");
    } catch {
      showToast("复制失败，请手动选中复制");
    }
  });

  const editBtn = document.createElement("button");
  editBtn.type = "button";
  editBtn.className = "message-action-button";
  editBtn.setAttribute("aria-label", "修改消息");
  editBtn.title = "修改";
  editBtn.innerHTML = EDIT_ICON_SVG;
  editBtn.addEventListener("click", () => {
    if (state.pendingByConversation.has(state.activeId)) {
      showToast("当前对话正在处理中，请稍后再修改");
      return;
    }
    state.editingMessageId = message.id;
    renderActiveConversation();
  });

  actions.append(copyBtn, editBtn);
  return actions;
}

let openAssistantMoreMenu = null;

function closeAssistantMoreMenus() {
  if (!openAssistantMoreMenu) return;
  openAssistantMoreMenu.menu.hidden = true;
  openAssistantMoreMenu.button.setAttribute("aria-expanded", "false");
  openAssistantMoreMenu = null;
}

document.addEventListener("click", (event) => {
  if (openAssistantMoreMenu && !openAssistantMoreMenu.wrap.contains(event.target)) {
    closeAssistantMoreMenus();
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeAssistantMoreMenus();
});

function renderAssistantMessageActions(message, bubble) {
  const actions = document.createElement("div");
  actions.className = "assistant-message-actions";

  const copyBtn = document.createElement("button");
  copyBtn.type = "button";
  copyBtn.className = "message-action-button";
  copyBtn.setAttribute("aria-label", "复制回复");
  copyBtn.title = "复制";
  copyBtn.innerHTML = COPY_ICON_SVG;
  let resetTimer;
  copyBtn.addEventListener("click", async () => {
    try {
      await copyText(message.content || "");
      copyBtn.classList.add("is-copied");
      copyBtn.innerHTML = CHECK_ICON_SVG;
      window.clearTimeout(resetTimer);
      resetTimer = window.setTimeout(() => {
        copyBtn.classList.remove("is-copied");
        copyBtn.innerHTML = COPY_ICON_SVG;
      }, 1600);
      showToast("已复制到剪贴板");
    } catch {
      showToast("复制失败，请手动选中复制");
    }
  });

  const moreWrap = document.createElement("div");
  moreWrap.className = "message-more-wrap";

  const moreBtn = document.createElement("button");
  moreBtn.type = "button";
  moreBtn.className = "message-action-button";
  moreBtn.setAttribute("aria-haspopup", "menu");
  moreBtn.setAttribute("aria-expanded", "false");
  moreBtn.setAttribute("aria-label", "更多操作");
  moreBtn.title = "更多";
  moreBtn.innerHTML = MORE_ICON_SVG;

  const menu = document.createElement("div");
  menu.className = "message-more-menu";
  menu.setAttribute("role", "menu");
  menu.hidden = true;

  const timeText = formatMessageTime(message.created_at);
  if (timeText) {
    const timeEl = document.createElement("div");
    timeEl.className = "message-more-time";
    timeEl.textContent = timeText;
    menu.append(timeEl);
  }

  const addMenuItem = (label, iconSvg, handler) => {
    const item = document.createElement("button");
    item.type = "button";
    item.className = "message-more-item";
    item.setAttribute("role", "menuitem");
    const icon = document.createElement("span");
    icon.className = "message-more-icon";
    icon.innerHTML = iconSvg;
    const text = document.createElement("span");
    text.textContent = label;
    item.append(icon, text);
    item.addEventListener("click", () => {
      closeAssistantMoreMenus();
      handler();
    });
    menu.append(item);
  };

  addMenuItem("重新生成", RETRY_ICON_SVG, () => {
    const conversationId = state.activeId;
    if (!conversationId || state.pendingByConversation.has(conversationId)) {
      showToast("当前对话正在处理中，请稍候");
      return;
    }
    const list = state.messagesByConversation.get(conversationId) || [];
    const idx = list.findIndex((item) => item.id === message.id);
    let userMsg = null;
    for (let i = (idx >= 0 ? idx : list.length) - 1; i >= 0; i -= 1) {
      if (list[i].role === "user" && list[i].content?.trim()) {
        userMsg = list[i];
        break;
      }
    }
    if (!userMsg) {
      showToast("未找到对应的提问内容");
      return;
    }
    submitEditedMessage(userMsg, userMsg.content.trim()).catch((error) => {
      showToast("重新生成失败：" + error.message);
    });
  });

  addMenuItem("在新聊天中创建分支", BRANCH_ICON_SVG, async () => {
    const conversationId = state.activeId;
    if (!conversationId) return;
    const list = state.messagesByConversation.get(conversationId) || [];
    const idx = list.findIndex((item) => item.id === message.id);
    const branchSlice = (idx >= 0 ? list.slice(0, idx + 1) : list)
      .filter((item) => !item.localPending)
      .map((item) => ({
        ...item,
        id: crypto.randomUUID(),
        metadata: item.metadata ? { ...item.metadata } : {},
      }));
    const sourceConv = state.conversations.find((item) => item.id === conversationId);
    const baseTitle = (sourceConv?.title || "新对话").replace(/^分支 · /, "");
    const branchTitle = (`分支 · ${baseTitle}`).slice(0, 42);
    try {
      const draft = makeDraft();
      const created = await createConversation(branchTitle, draft);
      state.activeId = created.id;
      state.editingMessageId = null;
      state.messagesByConversation.set(created.id, branchSlice);
      renderConversations();
      renderActiveConversation();
      showDraft();
      el.input.focus();
      showToast("已在新聊天中创建分支");
    } catch (error) {
      showToast("创建分支失败：" + error.message);
    }
  });

  moreBtn.addEventListener("click", (event) => {
    event.stopPropagation();
    const willOpen = menu.hidden;
    closeAssistantMoreMenus();
    if (willOpen) {
      menu.hidden = false;
      moreBtn.setAttribute("aria-expanded", "true");
      openAssistantMoreMenu = { wrap: moreWrap, button: moreBtn, menu };
    }
  });

  moreWrap.append(moreBtn, menu);
  actions.append(copyBtn, moreWrap);
  return actions;
}

async function createConversation(title, draft) {
  const conversation = await api(API_ROOT, {
    method: "POST",
    body: JSON.stringify({ title: title || "新对话" }),
  });
  state.conversations = sortedConversations([conversation, ...state.conversations]);
  workspaces.assign(conversation.id, draft.projectId);
  const isCurrent = getDraft() === draft;
  draft.conversationId = conversation.id;
  drafts.set(conversation.id, draft);
  if (isCurrent) {
    state.activeId = conversation.id;
    blankDraft = makeDraft();
  }
  state.messagesByConversation.set(conversation.id, []);
  renderConversations();
  renderActiveConversation();
  return conversation;
}

function startEventStream(conversationId, runId, eventsUrl, placeholderId) {
  const eventUrl = new URL(eventsUrl, window.location.origin);
  const source = new EventSource(eventUrl.pathname + eventUrl.search);
  const pending = { runId, placeholderId, source, errorCount: 0 };
  state.pendingByConversation.set(conversationId, pending);
  renderActiveConversation();

  const finish = (event) => {
    let payload;
    try {
      payload = JSON.parse(event.data);
    } catch {
      payload = { status: "failed", content: "服务器返回了无法读取的响应。" };
    }

    const messages = state.messagesByConversation.get(conversationId) || [];
    const index = messages.findIndex((message) => message.id === placeholderId);
    if (index >= 0) {
      messages[index] = {
        id: "assistant-" + runId,
        role: "assistant",
        content: normalizeAssistantContent(payload.content),
        metadata: { status: payload.status || "completed", run_id: runId },
        created_at: new Date().toISOString(),
      };
      state.messagesByConversation.set(conversationId, messages);
    }

    source.close();
    state.pendingByConversation.delete(conversationId);
    renderConversations();
    if (state.activeId === conversationId) renderActiveConversation();
    loadConversations({ chooseFirst: false }).catch(() => {});
  };

  for (const eventName of ["approval_requested", "approval_resolved"]) {
    source.addEventListener(eventName, (event) => {
      try {
        const payload = JSON.parse(event.data);
        if (payload.run_id === runId && payload.conversation_id === conversationId) approvalUI.handleEvent(payload);
      } catch (error) {
        showToast("无法读取审批通知：" + error.message);
      }
    });
  }
  source.addEventListener("tool_call_updated", (event) => {
    try {
      const payload = JSON.parse(event.data);
      if (payload.run_id === runId && payload.conversation_id === conversationId) toolActivityUI.handleEvent(payload);
    } catch (error) { showToast("无法读取工具状态：" + error.message); }
  });
  source.addEventListener("run_completed", finish);
  source.addEventListener("run_failed", finish);
  source.addEventListener("run_cancelled", finish);
  source.onopen = () => {
    pending.errorCount = 0;
    toolActivityUI.restore(conversationId).catch((error) => showToast("无法读取工具记录：" + error.message));
    approvalUI.restore(conversationId).catch((error) => showToast("无法读取待审批请求：" + error.message));
  };
  source.onerror = () => {
    pending.errorCount += 1;
    if (pending.errorCount >= 4) {
      source.close();
      state.pendingByConversation.delete(conversationId);
      const messages = state.messagesByConversation.get(conversationId) || [];
      const index = messages.findIndex((message) => message.id === placeholderId);
      if (index >= 0) {
        messages[index] = {
          id: "assistant-" + runId,
          role: "assistant",
          content: "回复连接中断。你可以重新打开此会话查看已保存的记录。",
          metadata: { status: "failed", run_id: runId },
        };
        state.messagesByConversation.set(conversationId, messages);
      }
      if (state.activeId === conversationId) renderActiveConversation();
    }
  };
}

async function sendMessage(text) {
  if (state.mode === "project" && !state.projectId) { showToast("请先创建或选择项目"); return; }
  const question = text.trim();
  const draft = getDraft();
  draft.text = text;
  if (!question && !draft.attachments.length) return;
  if (!canEditDraft(draft)) return;
  if (draft.attachments.some((item) => item.status !== "ready")) {
    showToast("请等待附件上传完成，失败的附件可重试或移除。"); return;
  }
  const attachments = draft.attachments.map((item) => item.result);
  draft.sending = true;
  updateComposer();
  try {
    const conversationId = await ensureDraftConversation(draft, question || attachments[0]?.original_name || "新对话");

    const accepted = await api(API_ROOT + "/" + encodeURIComponent(conversationId) + "/messages", {
      method: "POST",
      body: JSON.stringify({ question, attachment_ids: attachments.map((item) => item.id) }),
    });

    const messages = state.messagesByConversation.get(conversationId) || [];
    const userMessage = {
      id: "user-" + accepted.run_id,
      role: "user",
      content: question || "请查看这些附件。",
      metadata: { run_id: accepted.run_id, attachments },
      created_at: new Date().toISOString(),
    };
    const placeholderId = "pending-" + accepted.run_id;
    const assistantPlaceholder = {
      id: placeholderId,
      role: "assistant",
      content: "",
      localPending: true,
      metadata: { run_id: accepted.run_id },
    };
    state.messagesByConversation.set(conversationId, [...messages, userMessage, assistantPlaceholder]);
    draft.text = "";
    draft.attachments = [];
    if (getDraft() === draft) showDraft();
    renderConversations();
    renderActiveConversation();
    scrollToBottom();
    startEventStream(conversationId, accepted.run_id, accepted.events_url, placeholderId);
    loadConversations({ chooseFirst: false }).catch(() => {});
  } catch (error) {
    showToast("消息未能发送：" + error.message);
  } finally {
    draft.sending = false;
    updateComposer();
    if (state.activeView === "chat" && getDraft() === draft) el.input.focus();
  }
}

function resizeInput() {
  el.input.style.height = "auto";
  if (!el.input.value) return;
  el.input.style.height = Math.min(el.input.scrollHeight, 180) + "px";
}

function scrollToBottom() {
  requestAnimationFrame(() => { el.scroll.scrollTop = el.scroll.scrollHeight; });
}

function closeMobileSidebar() {
  document.body.classList.remove("sidebar-open");
  document.querySelector("#mobile-menu").setAttribute("aria-expanded", "false");
}

const schedules = createSchedules({ notify: showToast, closeSidebar: closeMobileSidebar });

function switchView(viewName) {
  if (viewName !== "chat" && viewName !== "schedules") return;
  state.activeView = viewName;
  document.body.dataset.activeView = viewName;

  document.querySelectorAll("[data-view]").forEach((view) => {
    const isActive = view.dataset.view === viewName;
    view.hidden = !isActive;
    view.classList.toggle("active-view", isActive);
  });
  document.querySelectorAll("[data-view-target]").forEach((button) => {
    const isActive = button.dataset.viewTarget === viewName;
    button.classList.toggle("selected", isActive);
    button.setAttribute("aria-current", isActive ? "page" : "false");
  });

  closeMobileSidebar();
  if (viewName === "chat") renderActiveConversation();
  else {
    splitPane.close();
    schedules.show();
  }
}

document.querySelectorAll("[data-view-target]").forEach((button) => {
  button.addEventListener("click", () => switchView(button.dataset.viewTarget));
});

function startNewChat() {
  getDraft().text = el.input.value;
  if (state.activeView !== "chat") switchView("chat");
  state.activeId = null;
  state.editingMessageId = null;
  blankDraft = makeDraft();
  renderConversations();
  renderActiveConversation();
  showDraft();
  el.input.focus();
  closeMobileSidebar();
}

el.form.addEventListener("submit", (event) => {
  event.preventDefault();
  sendMessage(el.input.value);
});
el.input.addEventListener("input", () => { getDraft().text = el.input.value; resizeInput(); });
el.input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    el.form.requestSubmit();
  }
});

document.querySelector("#new-chat").addEventListener("click", startNewChat);
document.querySelector("#collapse-sidebar").addEventListener("click", () => {
  if (window.matchMedia("(max-width: 680px)").matches) {
    closeMobileSidebar();
    return;
  }
  document.body.classList.add("sidebar-collapsed");
});
document.querySelector("#expand-sidebar").addEventListener("click", () => {
  document.body.classList.remove("sidebar-collapsed");
});
document.querySelector("#mobile-menu").addEventListener("click", () => {
  document.body.classList.add("sidebar-open");
  document.querySelector("#mobile-menu").setAttribute("aria-expanded", "true");
});
el.backdrop.addEventListener("click", closeMobileSidebar);
el.search.addEventListener("input", renderConversations);
el.temporaryChatButton?.addEventListener("click", () => {
  if (state.mode !== "general") return;
  state.temporaryChat = !state.temporaryChat;
  syncTemporaryChatUI();
});
el.conversationPanelButton?.addEventListener("click", () => {
  if (state.mode !== "general") return;
  splitPane.toggle();
  syncTemporaryChatUI();
});

document.querySelectorAll(".suggestion-card").forEach((button) => {
  button.addEventListener("click", () => {
    el.input.value = button.dataset.prompt || "";
    getDraft().text = el.input.value;
    resizeInput();
    el.input.focus();
  });
});

document.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    if (state.activeView === "schedules") schedules.startNew();
    else startNewChat();
  }
  if (event.key === "Escape") closeMobileSidebar();
});

// Save UI sessions independently; switching never closes a running SSE stream.
const scopeSessions = new Map();
const workspaces = createWorkspaces({
  notify: showToast,
  changeScope(mode, projectId) {
    getDraft().text = el.input.value;
    const oldKey = state.mode === "general" ? "general" : state.projectId || "project-empty";
    scopeSessions.set(oldKey, { activeId: state.activeId, blankDraft });
    state.mode = mode;
    state.projectId = mode === "project" ? projectId : null;
    const key = mode === "general" ? "general" : projectId || "project-empty";
    const session = scopeSessions.get(key);
    blankDraft = session?.blankDraft || makeDraft();
    state.activeId = session?.activeId || blankDraft.conversationId || null;
    el.search.value = "";
    switchView("chat");
    renderConversations();
    showDraft();
  },
});
initAssistantIdentity(showToast);
renderActiveConversation();
loadConversations().catch((error) => {
  el.composerStatus.hidden = false;
  el.composerStatus.textContent = "请先启动 Axiom 后端";
  showToast("无法连接 Axiom：" + error.message);
});
