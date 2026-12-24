export function createToolActivityUI({ api, apiRoot, rerender, ensureRun }) {
  const records = new Map();
  const expanded = new Map();
  const labels = { received: "准备调用", waiting_approval: "等待审批", running: "执行中", succeeded: "调用成功", failed: "调用失败", rejected: "已拒绝", expired: "审批超时", cancelled: "已取消", interrupted: "结果未知" };
  function merge(record) {
    if (!record?.id || record.channel !== "web") return;
    const previous = records.get(record.id);
    if (previous && previous.revision > record.revision) return;
    records.set(record.id, record);
  }
  function handleEvent(payload) {
    const record = payload.tool_call;
    if (record?.conversation_id !== payload.conversation_id || record?.run_id !== payload.run_id) return;
    merge(record);
    rerender();
  }
  async function restore(conversationId) {
    const data = await api(`${apiRoot}/${encodeURIComponent(conversationId)}/tool-calls`);
    for (const record of data.tool_calls || []) {
      if (record.conversation_id === conversationId) merge(record);
    }
    for (const runId of data.active_runs || []) ensureRun(conversationId, runId);
    rerender();
  }
  function text(parent, tag, cls, content) {
    const node = document.createElement(tag);
    node.className = cls;
    node.textContent = content;
    parent.append(node);
    return node;
  }
  function render(container, conversationId, runId) {
    const items = [...records.values()].filter(item => item.conversation_id === conversationId && item.run_id === runId)
      .sort((a, b) => a.created_at.localeCompare(b.created_at));
    if (!items.length) return;
    const group = document.createElement("section");
    group.className = "tool-activity";
    group.setAttribute("aria-label", "工具调用记录");
    const groupKey = JSON.stringify([conversationId, runId]);
    const heading = document.createElement("button");
    heading.type = "button";
    heading.className = "tool-activity-heading";
    text(heading, "span", "", `工具调用 · ${items.length}`);
    const running = items.filter(item => ["received", "running", "waiting_approval"].includes(item.status)).length;
    const failed = items.filter(item => item.status === "failed").length;
    if (running) text(heading, "span", "tool-activity-summary", `${running} 项处理中`);
    if (failed) text(heading, "span", "tool-activity-summary failed-count", `${failed} 项失败`);
    const arrow = text(heading, "span", "tool-activity-arrow", "");
    arrow.setAttribute("aria-hidden", "true");
    const list = document.createElement("ul");
    list.className = "tool-activity-list";
    list.id = `tool-calls-${encodeURIComponent(conversationId)}-${encodeURIComponent(runId)}`;
    heading.setAttribute("aria-controls", list.id);
    const toggle = open => {
      expanded.set(groupKey, open);
      list.hidden = !open;
      heading.setAttribute("aria-expanded", String(open));
      arrow.textContent = open ? "收起 ▴" : "展开 ▾";
    };
    toggle(expanded.get(groupKey) ?? true);
    heading.addEventListener("click", () => toggle(list.hidden));
    for (const record of items) {
      const row = document.createElement("li");
      row.className = `tool-activity-card ${record.status}`;
      text(row, "span", "tool-activity-name", record.tool_name);
      text(row, "span", "tool-activity-status", labels[record.status] || record.status);
      text(row, "span", "tool-activity-duration", `${(record.duration_ms / 1000).toFixed(1)}s`);
      list.append(row);
    }
    group.append(heading, list);
    container.append(group);
  }
  return { handleEvent, restore, render };
}
