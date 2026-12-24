import "./session-link.css";
import { logout, returnToLogin, verifyWorkspace } from "./auth.js";
import { createSettingsModal } from "./settings.js";

const shell = document.querySelector(".app-shell");
const status = document.querySelector("#session-status");
const username = document.querySelector("#session-username");
const menuUsername = document.querySelector("#account-menu-username");
const menuWrap = document.querySelector("#account-menu-wrap");
const menuTrigger = document.querySelector("#assistant-profile");
const accountMenu = document.querySelector("#account-menu");
const button = document.querySelector("#session-link");
const label = document.querySelector("#logout-label");

function getUserInitials(name) {
  const clean = String(name || "").trim();
  if (!clean) return "TP";
  const localPart = clean.split("@")[0] || clean;
  const parts = localPart.split(/[\s._-]+/).filter(Boolean);
  if (parts.length >= 2) {
    return (Array.from(parts[0])[0] + Array.from(parts[1])[0]).toUpperCase();
  }
  return Array.from(localPart).slice(0, 2).join("").toUpperCase();
}

function showSessionToast(message) {
  const toast = document.querySelector("#toast");
  if (!toast) return;
  toast.textContent = message;
  toast.classList.add("visible");
  window.clearTimeout(showSessionToast.timer);
  showSessionToast.timer = window.setTimeout(() => toast.classList.remove("visible"), 3200);
}

function closeAccountMenu() {
  if (!accountMenu || !menuTrigger) return;
  accountMenu.hidden = true;
  menuTrigger.setAttribute("aria-expanded", "false");
}

menuTrigger?.addEventListener("click", () => {
  if (!accountMenu) return;
  const willOpen = accountMenu.hidden;
  accountMenu.hidden = !willOpen;
  menuTrigger.setAttribute("aria-expanded", willOpen ? "true" : "false");
});

document.addEventListener("click", event => {
  if (menuWrap && !menuWrap.contains(event.target)) {
    closeAccountMenu();
  }
});

document.addEventListener("keydown", event => {
  if (event.key === "Escape") closeAccountMenu();
});

const settingsModal = createSettingsModal({
  dialog: document.querySelector("#settings-dialog"),
  notify: showSessionToast,
});

document.querySelectorAll("[data-account-action]").forEach(item => {
  item.addEventListener("click", () => {
    closeAccountMenu();
    if (item.dataset.accountAction === "模型配置") {
      settingsModal.open("all");
      return;
    }
    showSessionToast(`「${item.dataset.accountAction}」暂未开放`);
  });
});

async function openWorkspace() {
  let user;
  try {
    user = await verifyWorkspace();
  } catch {
    returnToLogin("#unavailable");
    return;
  }
  if (!user) return;
  username.textContent = username.title = user.username;
  if (menuUsername) menuUsername.textContent = menuUsername.title = user.username;
  const initials = getUserInitials(user.username);
  document.querySelectorAll("[data-user-initials]").forEach(node => {
    node.textContent = initials;
  });

  try {
    // Initialize chat, local projects and SSE only after the server confirms the session.
    await import("./main.js");
  } catch {
    status.textContent = "无法加载工作台，请刷新页面重试。";
    return;
  }
  status.hidden = true;
  shell.hidden = false;
}

button.addEventListener("click", async () => {
  if (button.disabled) return;
  button.disabled = true;
  label.textContent = "退出中…";
  try {
    await logout();
    returnToLogin();
  } catch (error) {
    button.disabled = false;
    label.textContent = "退出";
    showSessionToast("退出未完成。" + error.message);
  }
});

function recheck() {
  if (document.hidden || shell.hidden || button.disabled) return;
  // A temporary network outage should not discard an unsent draft.
  verifyWorkspace().catch(() => {});
}
document.addEventListener("visibilitychange", recheck);
window.addEventListener("focus", recheck);
setInterval(recheck, 60000);
window.addEventListener("pagehide", () => { shell.hidden = true; });
window.addEventListener("pageshow", event => {
  if (event.persisted) window.location.reload();
});
openWorkspace();
