export const MAX_FILE_BYTES = 50 * 1024 * 1024;
export const MAX_FILES = 10;

export function filesFromTransfer(transfer) {
  if (!transfer) return [];
  const files = Array.from(transfer.files || []);
  if (files.length) return files;
  return Array.from(transfer.items || [])
    .filter((item) => item.kind === "file")
    .map((item) => item.getAsFile()).filter(Boolean);
}

export function formatFileSize(bytes) {
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
  return (bytes / (1024 * 1024)).toFixed(1) + " MB";
}

export function renderMessageAttachments(attachments) {
  const list = document.createElement("div");
  list.className = "message-attachments";
  for (const attachment of attachments || []) {
    const file = document.createElement("span");
    file.className = "message-attachment";
    file.textContent = "▤ " + attachment.original_name + " · " + formatFileSize(attachment.size_bytes);
    file.title = attachment.original_name;
    list.append(file);
  }
  return list;
}

export function createAttachmentUI({ api, apiRoot, getDraft, ensureConversation, changed, notify, canEdit }) {
  const form = document.querySelector("#chat-form");
  const picker = document.querySelector("#attachment-input");
  const button = document.querySelector("#attachment-button");
  const list = document.querySelector("#attachment-list");
  let pickerDraft;

  async function upload(draft, item) {
    item.status = "uploading";
    item.error = "";
    item.controller = new AbortController();
    changed();
    try {
      const conversationId = await ensureConversation(draft, item.file.name);
      if (!draft.attachments.includes(item)) return;
      const data = new FormData();
      data.append("file", item.file);
      const result = await api(`${apiRoot}/${encodeURIComponent(conversationId)}/attachments`, {
        method: "POST", body: data, signal: item.controller.signal,
      });
      if (!draft.attachments.includes(item)) return;
      item.result = result;
      item.status = "ready";
    } catch (error) {
      if (!draft.attachments.includes(item)) return;
      item.status = "failed";
      item.error = error.message;
    } finally {
      changed();
    }
  }

  function addFiles(files, draft = getDraft()) {
    if (!canEdit(draft)) { notify("请等待当前消息处理完成后添加附件。"); return; }
    for (const file of files) {
      if (draft.attachments.length >= MAX_FILES) {
        notify("每条消息最多添加 10 个附件。"); break;
      }
      if (file.size > MAX_FILE_BYTES) {
        notify(file.name + " 超过 50 MB，请选择较小的文件。"); continue;
      }
      if (draft.attachments.some((item) => item.file.name === file.name
          && item.file.size === file.size && item.file.lastModified === file.lastModified)) continue;
      const item = { file, status: "uploading", result: null, error: "" };
      draft.attachments.push(item);
      void upload(draft, item);
    }
    changed();
  }

  function render() {
    const draft = getDraft();
    list.replaceChildren();
    list.hidden = !draft.attachments.length;
    button.disabled = !canEdit(draft);
    for (const item of draft.attachments) {
      const card = document.createElement("div");
      card.className = "attachment-card attachment-" + item.status;
      const icon = document.createElement("span");
      icon.className = "attachment-file-icon";
      icon.textContent = "▤";
      icon.setAttribute("aria-hidden", "true");
      const info = document.createElement("div");
      info.className = "attachment-info";
      const name = document.createElement("strong");
      name.textContent = item.file.name;
      name.title = item.file.name;
      const status = document.createElement("span");
      status.textContent = formatFileSize(item.file.size) + " · " + (
        item.status === "ready" ? "已上传" : item.status === "failed" ? item.error || "上传失败" : "上传中…"
      );
      status.title = status.textContent;
      info.append(name, status);
      card.append(icon, info);
      if (item.status === "failed") {
        const retry = document.createElement("button");
        retry.type = "button";
        retry.className = "attachment-retry";
        retry.textContent = "重试";
        retry.disabled = !canEdit(draft);
        retry.addEventListener("click", () => { void upload(draft, item); });
        card.append(retry);
      }
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "attachment-remove";
      remove.textContent = "×";
      remove.setAttribute("aria-label", "移除附件 " + item.file.name);
      remove.title = "从本条消息移除（已上传的文件仍保留在工作区）";
      remove.disabled = !canEdit(draft);
      remove.addEventListener("click", () => {
        draft.attachments = draft.attachments.filter((entry) => entry !== item);
        item.controller?.abort();
        changed();
      });
      card.append(remove);
      list.append(card);
    }
  }

  button.addEventListener("click", () => {
    pickerDraft = getDraft();
    picker.value = "";
    picker.click();
  });
  picker.addEventListener("change", () => {
    addFiles(Array.from(picker.files || []), pickerDraft || getDraft());
    picker.value = "";
  });
  form.addEventListener("paste", (event) => {
    const files = filesFromTransfer(event.clipboardData);
    if (!files.length) return; // 文本/路径粘贴继续由输入框处理。
    event.preventDefault();
    addFiles(files);
  });
  let dragDepth = 0;
  form.addEventListener("dragenter", (event) => {
    if (!Array.from(event.dataTransfer?.types || []).includes("Files")) return;
    event.preventDefault();
    dragDepth += 1;
    form.classList.add("dragging-files");
  });
  form.addEventListener("dragover", (event) => {
    if (Array.from(event.dataTransfer?.types || []).includes("Files")) event.preventDefault();
  });
  form.addEventListener("dragleave", () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (!dragDepth) form.classList.remove("dragging-files");
  });
  form.addEventListener("drop", (event) => {
    dragDepth = 0;
    form.classList.remove("dragging-files");
    const files = filesFromTransfer(event.dataTransfer);
    if (!files.length) return;
    event.preventDefault();
    addFiles(files);
  });

  return { render };
}
