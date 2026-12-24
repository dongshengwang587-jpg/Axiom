/** 审批状态独立于聊天文本：所有动态内容使用 textContent。 */
export function createApprovalUI({ api, apiRoot, rerender, ensureRun, notify }) {
  const records = new Map();
  const submitting = new Set();
  const expandedCards = new Map();
  const labels = { pending: "等待你的批准", approved: "已批准", rejected: "已拒绝", expired: "已过期", cancelled: "已取消" };

  function update(record) {
    if (!record?.id || record.channel !== "web") return;
    const previous = records.get(record.id);
    // SSE 重放及 GET 查询可能较晚到达，终态不能倒退成待审批。
    if (previous && previous.status !== "pending" && record.status === "pending") return;
    if (!previous || previous.status !== record.status) {
      expandedCards.set(record.id, record.status === "pending");
    }
    records.set(record.id, record);
  }

  function handleEvent(payload) {
    const record = payload.approval;
    if (!record || record.run_id !== payload.run_id || record.conversation_id !== payload.conversation_id) return;
    update(record);
    rerender();
  }

  async function restore(conversationId) {
    const pendingAtStart = new Set([...records.values()]
      .filter((item) => item.conversation_id === conversationId && item.status === "pending")
      .map((item) => item.id));
    const items = await api(`${apiRoot}/${encodeURIComponent(conversationId)}/approvals`);
    for (const record of items) {
      if (record.conversation_id !== conversationId) continue;
      update(record);
      ensureRun(record.conversation_id, record.run_id);
    }
    // 后端只返回仍在等待的审批；刷新页面时不保留失效的可点击按钮。
    const ids = new Set(items.map((item) => item.id));
    for (const [id, record] of records) {
      if (record.conversation_id === conversationId && record.status === "pending" && pendingAtStart.has(id) && !ids.has(id)) records.delete(id);
    }
    rerender();
  }

  async function submit(record, decision) {
    if (submitting.has(record.id) || records.get(record.id)?.status !== "pending") return;
    submitting.add(record.id);
    rerender();
    try {
      const url = `${apiRoot}/${encodeURIComponent(record.conversation_id)}/runs/${encodeURIComponent(record.run_id)}/approvals/${encodeURIComponent(record.id)}/decision`;
      const updated = await api(url, { method: "POST", body: JSON.stringify({ decision }) });
      update(updated);
    } catch (error) {
      notify(`审批提交失败：${error.message}`);
      try { await restore(record.conversation_id); } catch { /* 保留卡片，允许恢复连接后再次提交。 */ }
    } finally {
      submitting.delete(record.id);
      rerender();
    }
  }

  function appendText(parent, tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    node.textContent = text;
    parent.append(node);
    return node;
  }

  function render(container, conversationId) {
    for (const record of records.values()) {
      // 隐藏已批准或拒绝的卡片，保留状态以防迟到的通知恢复待审批显示。
      if (record.conversation_id !== conversationId || ["approved", "rejected"].includes(record.status)) continue;
      const card = document.createElement("section");
      card.className = "approval-card";
      card.dataset.approvalId = record.id;
      card.setAttribute("aria-label", `审批工具 ${record.tool_name}`);
      const header = document.createElement("button");
      header.type = "button";
      header.className = "approval-header";
      const heading = document.createElement("span");
      heading.className = "approval-heading";
      appendText(heading, "span", "approval-badge", labels[record.status] || record.status);
      appendText(heading, "span", "approval-title", record.tool_name);
      header.append(heading);
      const toggle = appendText(header, "span", "approval-toggle", "");
      toggle.setAttribute("aria-hidden", "true");
      const body = document.createElement("div");
      body.className = "approval-body";
      body.id = `approval-details-${record.id}`;
      header.setAttribute("aria-controls", body.id);
      const setExpanded = (expanded) => {
        expandedCards.set(record.id, expanded);
        header.setAttribute("aria-expanded", String(expanded));
        body.hidden = !expanded;
        toggle.textContent = expanded ? "收起 ▴" : "展开 ▾";
      };
      setExpanded(expandedCards.get(record.id) ?? record.status === "pending");
      header.addEventListener("click", () => setExpanded(body.hidden));
      card.append(header, body);
      appendText(body, "p", "approval-summary", record.summary);
      appendText(body, "p", "approval-expiry", `有效期至 ${new Date(record.expires_at).toLocaleString()} · 仅批准本次操作`);
      const details = document.createElement("details");
      details.open = true;
      appendText(details, "summary", "", "查看本次执行的完整参数");
      appendText(details, "pre", "approval-arguments", JSON.stringify(record.arguments, null, 2));
      body.append(details);
      if (record.status === "pending") {
        const actions = document.createElement("div");
        actions.className = "approval-actions";
        for (const [decision, title] of [["rejected", "拒绝并结束本次任务"], ["approved", "批准执行"]]) {
          const button = appendText(actions, "button", `approval-button ${decision}`, title);
          button.type = "button";
          button.disabled = submitting.has(record.id);
          button.addEventListener("click", () => submit(record, decision));
        }
        body.append(actions);
      }
      container.append(card);
    }
  }

  function hasPending(conversationId) {
    return [...records.values()].some((record) => record.conversation_id === conversationId && record.status === "pending");
  }

  return { handleEvent, restore, render, hasPending };
}
