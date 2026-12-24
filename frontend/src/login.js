import { currentUser, login, register } from "./auth.js";

const form = document.querySelector("#login-form");
const username = document.querySelector("#username");
const password = document.querySelector("#password");
const confirmation = document.querySelector("#confirm-password");
const switchMode = document.querySelector("#switch-mode");
const toggles = form.querySelectorAll(".password-toggle");
const submit = form.querySelector(".login-submit");
const message = document.querySelector("#login-status");

let registering = false;
let submitted = false;

function showPassword(button, visible) {
  const input = document.getElementById(button.getAttribute("aria-controls"));
  input.type = visible ? "text" : "password";
  button.title = (visible ? "隐藏" : "显示") + (input === password ? "密码" : "确认密码");
  button.setAttribute("aria-label", button.title);
}

function hidePasswords() {
  for (const button of toggles) showPassword(button, false);
}

function showMessage(text, success = false) {
  message.classList.toggle("success", success);
  message.textContent = text;
}

function setError(input, text) {
  document.getElementById(input.id + "-error").textContent = text;
  input.setAttribute("aria-invalid", String(Boolean(text)));
}

function setBusy(busy) {
  submit.disabled = switchMode.disabled = busy;
  username.readOnly = password.readOnly = confirmation.readOnly = busy;
  const action = registering ? "注册" : "登录";
  submit.querySelector("span").textContent = busy ? "正在" + action + "…" : action;
  form.setAttribute("aria-busy", String(busy));
}

function setMode(createAccount) {
  registering = createAccount;
  document.title = registering ? "注册 · TrainPilot" : "登录 · TrainPilot";
  document.querySelector(".login-box").classList.toggle("registering", registering);
  document.querySelector("#login-title").textContent = registering ? "创建账号" : "欢迎回来";
  document.querySelector(".login-caption").textContent = registering
    ? "使用用户名或邮箱注册 TrainPilot" : "登录你的 TrainPilot 科研工作台";
  document.querySelector("#switch-prompt").textContent = registering ? "已有账号？" : "还没有账号？";
  switchMode.textContent = registering ? "返回登录" : "立即注册";
  form.action = registering ? "/auth/v1/register" : "/auth/v1/login";
  document.querySelector("#confirm-field").hidden = confirmation.disabled = !registering;
  document.querySelector("#password-hint").hidden = !registering;
  password.setAttribute("aria-describedby", registering ? "password-hint password-error" : "password-error");
  password.autocomplete = registering ? "new-password" : "current-password";
  password.placeholder = registering ? "请设置密码" : "请输入密码";
  password.value = confirmation.value = "";
  hidePasswords();
  for (const input of [username, password, confirmation]) setError(input, "");
  showMessage("");
  setBusy(false);
  (username.value.trim() ? password : username).focus({ preventScroll: true });
}

switchMode.addEventListener("click", () => {
  submitted = true;
  setMode(!registering);
});
for (const input of [username, password, confirmation]) {
  input.addEventListener("input", () => {
    setError(input, "");
    if (input === password) setError(confirmation, "");
    showMessage("");
  });
}
for (const button of toggles) {
  button.addEventListener("click", () => {
    const input = document.getElementById(button.getAttribute("aria-controls"));
    showPassword(button, input.type === "password");
  });
}

form.addEventListener("submit", async event => {
  event.preventDefault();
  if (submit.disabled) return;
  submitted = true;
  showMessage("");
  const name = username.value.trim();
  setError(username, name ? "" : "请输入用户名。");
  setError(password, password.value.trim() ? "" : "请输入密码。");
  if (registering) {
    if ([...name].length > 254) setError(username, "用户名最多 254 个字符。");
    const length = [...password.value].length;
    if (password.value.trim() && (length < 12 || length > 256)) {
      setError(password, "密码长度须为 12 至 256 个字符。");
    }
    setError(confirmation, !confirmation.value ? "请再次输入密码。"
      : confirmation.value !== password.value ? "两次输入的密码不一致。" : "");
  }
  const invalid = form.querySelector('[aria-invalid="true"]');
  if (invalid) {
    invalid.focus();
    return;
  }

  setBusy(true);
  hidePasswords();
  try {
    if (registering) {
      const created = await register(name, password.value);
      username.value = created.username;
      setMode(false);
      showMessage("注册成功，请输入密码登录。", true);
      return;
    }
    const user = await login(name, password.value);
    if (user) {
      form.reset();
      window.location.replace("./workspace.html");
      return;
    }
    password.value = "";
    showMessage("用户名或密码错误，请重新输入。");
    password.focus();
  } catch (error) {
    showMessage(error.message);
  } finally {
    setBusy(false);
  }
});

async function resumeSession() {
  const reason = window.location.hash;
  if (reason === "#expired" || reason === "#unavailable") {
    message.textContent = reason === "#expired"
      ? "登录已失效，请重新登录。"
      : "暂时无法确认登录状态，请检查后端连接后重试。";
    history.replaceState(null, "", window.location.pathname);
    return;
  }
  try {
    const user = await currentUser();
    if (user && !submitted) window.location.replace("./workspace.html");
  } catch (error) {
    if (!submitted) message.textContent = error.message;
  }
}

window.addEventListener("pagehide", () => {
  form.reset();
  hidePasswords();
});
window.addEventListener("pageshow", event => {
  if (event.persisted) {
    submitted = false;
    resumeSession();
  }
});
resumeSession();
