// The browser manages the HttpOnly session cookie. No credentials go into web storage.
async function request(action, options = {}) {
  const service = action === "register" ? "注册服务" : "登录服务";
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 12000);
  try {
    const response = await fetch("/auth/v1/" + action, {
      credentials: "same-origin",
      cache: "no-store",
      redirect: "error",
      signal: controller.signal,
      ...options,
    });
    if (response.status === 401 && action !== "register") return null;
    if (response.status === 404) throw new Error("找不到账号接口，请检查后端版本和代理配置。");
    if (response.status === 409 && action === "register") {
      throw new Error("该用户名已被使用，请换一个用户名或直接登录。");
    }
    if (response.status === 422) throw new Error("请检查用户名和密码的格式或长度。");
    if (response.status === 429) throw new Error("请求过于频繁，请稍后再试。");
    if (action === "logout" && response.status === 204) return;
    if (action === "logout" || !response.ok) throw new Error(service + "暂不可用，请稍后重试。");
    const user = await response.json();
    if (typeof user?.id !== "string" || !user.id || typeof user.username !== "string") {
      throw new Error(service + "返回了无法识别的账号信息。");
    }
    return user;
  } catch (error) {
    if (error.name === "AbortError") throw new Error(service + "响应超时，请重试。");
    if (error instanceof TypeError || error instanceof SyntaxError) {
      throw new Error("无法连接" + service + "，请检查后端是否已启动。");
    }
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

function submitCredentials(action, username, password) {
  return request(action, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
}

export function register(username, password) {
  return submitCredentials("register", username, password);
}

export function login(username, password) {
  return submitCredentials("login", username, password);
}

export function logout() {
  return request("logout", { method: "POST" });
}

let pendingCheck;
export function currentUser() {
  // Share a single in-flight check within this page.
  pendingCheck ??= request("me").finally(() => { pendingCheck = null; });
  return pendingCheck;
}

export function returnToLogin(reason = "") {
  document.querySelector(".app-shell").hidden = true;
  window.location.replace("./" + reason);
}

let workspaceUserId;
export async function verifyWorkspace() {
  const user = await currentUser();
  if (!user) {
    returnToLogin("#expired");
    return null;
  }
  if (workspaceUserId && user.id !== workspaceUserId) {
    // Another tab switched accounts. Discard the old in-memory view.
    window.location.reload();
    return null;
  }
  workspaceUserId = user.id;
  return user;
}
