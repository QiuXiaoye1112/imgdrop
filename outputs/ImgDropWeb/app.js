const allowedExtensions = new Set(["jpg", "jpeg", "png", "webp", "gif", "avif"]);
const maxFileBytes = 10 * 1024 * 1024;
const state = { csrf: "", username: "", queue: [], results: [], toastTimer: null, deleteResolver: null };

const $ = (id) => document.getElementById(id);
const loginView = $("loginView");
const appView = $("appView");
const dropZone = $("dropZone");
const fileInput = $("fileInput");
const queue = $("queue");

function showToast(message) {
  const toast = $("toast");
  toast.textContent = message;
  toast.classList.add("show");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => toast.classList.remove("show"), 2600);
}

async function api(path, options = {}) {
  const response = await fetch(path, { credentials: "same-origin", ...options });
  let payload = {};
  try { payload = await response.json(); } catch (_) { /* handled below */ }
  if (response.status === 401) {
    showLogin();
    throw new Error(payload.error || "登录已过期");
  }
  if (!response.ok) throw new Error(payload.error || `请求失败（${response.status}）`);
  return payload;
}

function showLogin() {
  document.body.classList.remove("auth-checking");
  $("settingsOverlay").classList.add("hidden");
  $("deleteOverlay").classList.add("hidden");
  appView.classList.add("hidden");
  loginView.classList.remove("hidden");
}

function showApp(me) {
  document.body.classList.remove("auth-checking");
  loginView.classList.add("hidden");
  appView.classList.remove("hidden");
  state.username = me.username;
  state.csrf = me.csrf;
  updateQuota(me.usage);
}

function updateQuota(usage = {}) {
  const used = Number(usage.bytes || 0);
  const capacity = Number(usage.capacity || 3 * 1024 ** 3);
  const percent = Math.min(100, capacity ? used / capacity * 100 : 0);
  $("quotaText").textContent = `${formatBytes(used)} / ${formatBytes(capacity)}`;
  $("quotaBar").style.width = `${percent}%`;
}

function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  const index = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  return `${(bytes / 1024 ** index).toFixed(index ? 1 : 0)} ${units[index]}`;
}

function extension(file) { return file.name.split(".").pop().toLowerCase(); }

function addFiles(fileList) {
  const incoming = Array.from(fileList || []);
  const existing = new Set(state.queue.map((item) => `${item.file.name}:${item.file.size}:${item.file.lastModified}`));
  let rejected = 0;
  for (const file of incoming) {
    const ext = extension(file);
    if (!allowedExtensions.has(ext) || file.size > maxFileBytes) { rejected++; continue; }
    const identity = `${file.name}:${file.size}:${file.lastModified}`;
    if (existing.has(identity)) continue;
    existing.add(identity);
    state.queue.push({ file, id: crypto.randomUUID() });
  }
  if (rejected) showToast(`已跳过 ${rejected} 个格式不支持或超过 10 MB 的文件`);
  renderQueue();
}

function renderQueue() {
  $("queueSection").classList.toggle("hidden", state.queue.length === 0);
  $("queueCount").textContent = state.queue.length;
  queue.replaceChildren();
  for (const item of state.queue) {
    const row = document.createElement("div");
    row.className = "queue-item";
    const image = document.createElement("img");
    image.className = "thumb";
    image.src = URL.createObjectURL(item.file);
    image.alt = "";
    const main = document.createElement("div");
    main.className = "item-main";
    const name = document.createElement("strong");
    name.textContent = item.file.name;
    const size = document.createElement("span");
    size.textContent = `${formatBytes(item.file.size)} · ${extension(item.file).toUpperCase()}`;
    main.append(name, size);
    const remove = document.createElement("button");
    remove.className = "remove-button";
    remove.type = "button";
    remove.setAttribute("aria-label", `移除 ${item.file.name}`);
    remove.textContent = "×";
    remove.addEventListener("click", () => {
      state.queue = state.queue.filter((candidate) => candidate.id !== item.id);
      renderQueue();
    });
    row.append(image, main, remove);
    queue.append(row);
  }
  $("uploadButton").disabled = state.queue.length === 0;
}

function fileToWebp(file, quality) {
  return new Promise(async (resolve, reject) => {
    try {
      const bitmap = await createImageBitmap(file);
      const canvas = document.createElement("canvas");
      canvas.width = bitmap.width;
      canvas.height = bitmap.height;
      canvas.getContext("2d").drawImage(bitmap, 0, 0);
      bitmap.close();
      canvas.toBlob((blob) => {
        if (!blob) return reject(new Error(`无法转换 ${file.name}`));
        resolve(new File([blob], file.name.replace(/\.[^.]+$/, ".webp"), { type: "image/webp" }));
      }, "image/webp", quality);
    } catch (error) { reject(error); }
  });
}

async function prepareFile(file) {
  const ext = extension(file);
  if (!( $("convertToggle").checked && ["jpg", "jpeg", "png"].includes(ext) )) return file;
  return fileToWebp(file, Number($("qualityInput").value) / 100);
}

function setStatus(message, kind = "") {
  const status = $("uploadStatus");
  status.textContent = message;
  status.className = `status-line ${kind}`;
}

async function uploadAll() {
  if (!state.queue.length) return;
  const button = $("uploadButton");
  button.disabled = true;
  setStatus("正在处理图片并上传…");
  try {
    const form = new FormData();
    for (const item of state.queue) {
      const prepared = await prepareFile(item.file);
      form.append("files", prepared, prepared.name);
    }
    form.append("quality", $("qualityInput").value);
    form.append("convert", $("convertToggle").checked ? "1" : "0");
    const payload = await api("/api/upload", { method: "POST", headers: { "X-CSRF-Token": state.csrf }, body: form });
    state.results = payload.files || [];
    renderResults();
    state.queue = [];
    renderQueue();
    setStatus(`上传完成 ${state.results.length} 张，图片链接已复制到剪贴板`, "success");
    const urls = state.results.map((item) => item.url).join("\n");
    await navigator.clipboard?.writeText(urls);
    await refreshHistory();
    const me = await api("/api/me");
    state.csrf = me.csrf;
    updateQuota(me.usage);
  } catch (error) {
    setStatus(`上传失败：${error.message}`, "error");
  } finally { button.disabled = false; }
}

function renderResults() {
  const section = $("resultSection");
  section.classList.toggle("hidden", state.results.length === 0);
  const list = $("resultList");
  list.replaceChildren();
  for (const item of state.results) {
    const row = document.createElement("div");
    row.className = "result-item";
    const image = document.createElement("img");
    image.className = "thumb";
    image.src = item.url;
    image.alt = "";
    const main = document.createElement("div");
    main.className = "item-main";
    const name = document.createElement("strong"); name.textContent = item.name;
    const url = document.createElement("span"); url.className = "url"; url.textContent = item.url;
    main.append(name, url);
    const copy = document.createElement("button"); copy.className = "secondary"; copy.type = "button"; copy.textContent = "复制";
    copy.addEventListener("click", () => copyText(item.url));
    row.append(image, main, copy); list.append(row);
  }
}

async function refreshHistory() {
  const list = $("historyList");
  try {
    const payload = await api("/api/images");
    list.replaceChildren();
    if (!payload.files?.length) { list.innerHTML = '<div class="empty-state">还没有上传记录</div>'; return; }
    for (const item of payload.files) {
      const row = document.createElement("div"); row.className = "history-item";
      const image = document.createElement("img"); image.className = "thumb"; image.src = item.url; image.alt = "";
      const main = document.createElement("div"); main.className = "item-main";
      const name = document.createElement("strong"); name.textContent = item.name;
      const link = document.createElement("a"); link.href = item.url; link.target = "_blank"; link.rel = "noreferrer"; link.textContent = item.url;
      const meta = document.createElement("span"); meta.textContent = `${formatBytes(item.size)} · ${new Date(item.mtime * 1000).toLocaleString()}`;
      main.append(name, link, meta);
      const copy = document.createElement("button"); copy.className = "secondary"; copy.type = "button"; copy.textContent = "复制"; copy.addEventListener("click", () => copyText(item.url));
      const remove = document.createElement("button"); remove.className = "remove-button"; remove.type = "button"; remove.textContent = "删除"; remove.addEventListener("click", () => deleteImage(item.path, item.name));
      row.append(image, main, copy, remove); list.append(row);
    }
  } catch (error) { list.innerHTML = `<div class="empty-state">读取失败：${escapeHtml(error.message)}</div>`; }
}

function askDelete(name) {
  return new Promise((resolve) => {
    state.deleteResolver = resolve;
    $("deleteMessage").textContent = `“${name}”删除后将无法恢复。`;
    $("deleteOverlay").classList.remove("hidden");
    $("cancelDeleteButton").focus();
  });
}

function closeDelete(result) {
  $("deleteOverlay").classList.add("hidden");
  const resolve = state.deleteResolver;
  state.deleteResolver = null;
  resolve?.(result);
}

async function deleteImage(path, name) {
  if (!await askDelete(name)) return;
  try { await api(`/api/images/${path}`, { method: "DELETE", headers: { "X-CSRF-Token": state.csrf } }); showToast("图片已删除"); await refreshHistory(); }
  catch (error) { showToast(error.message); }
}

async function copyText(text) { await navigator.clipboard.writeText(text); showToast("图片链接已复制"); }
function escapeHtml(text) { const el = document.createElement("span"); el.textContent = text; return el.innerHTML; }

$("loginForm").addEventListener("submit", async (event) => {
  event.preventDefault(); $("loginError").textContent = "";
  try {
    const payload = await api("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ username: $("username").value, password: $("password").value }) });
    showApp(payload); await refreshHistory();
  } catch (error) { $("loginError").textContent = error.message || "用户名或密码错误"; }
});
$("logoutButton").addEventListener("click", async () => { try { await api("/api/logout", { method: "POST", headers: { "X-CSRF-Token": state.csrf } }); } catch (_) {} showLogin(); });
$("settingsButton").addEventListener("click", () => {
  $("usernameError").textContent = "";
  $("passwordError").textContent = "";
  $("usernameForm").reset();
  $("passwordForm").reset();
  $("newUsername").value = state.username;
  $("settingsOverlay").classList.remove("hidden");
  $("newUsername").focus();
});
$("closeSettingsButton").addEventListener("click", () => $("settingsOverlay").classList.add("hidden"));
$("settingsOverlay").addEventListener("click", (event) => { if (event.target === $("settingsOverlay")) $("settingsOverlay").classList.add("hidden"); });
$("cancelDeleteButton").addEventListener("click", () => closeDelete(false));
$("confirmDeleteButton").addEventListener("click", () => closeDelete(true));
$("deleteOverlay").addEventListener("click", (event) => { if (event.target === $("deleteOverlay")) closeDelete(false); });
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    if (!$("deleteOverlay").classList.contains("hidden")) closeDelete(false);
    else if (!$("settingsOverlay").classList.contains("hidden")) $("settingsOverlay").classList.add("hidden");
  }
});
$("passwordForm").addEventListener("submit", async (event) => {
  event.preventDefault(); $("passwordError").textContent = "";
  try {
    await api("/api/password", { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": state.csrf }, body: JSON.stringify({ oldPassword: $("oldPassword").value, newPassword: $("newPassword").value, confirmPassword: $("confirmPassword").value }) });
    $("settingsOverlay").classList.add("hidden");
    state.csrf = "";
    showLogin();
    $("loginError").textContent = "密码已修改，请使用新密码登录";
  } catch (error) { $("passwordError").textContent = error.message; }
});
$("usernameForm").addEventListener("submit", async (event) => {
  event.preventDefault(); $("usernameError").textContent = "";
  try {
    await api("/api/username", { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": state.csrf }, body: JSON.stringify({ newUsername: $("newUsername").value.trim() }) });
    $("settingsOverlay").classList.add("hidden");
    state.csrf = "";
    showLogin();
    $("loginError").textContent = "用户名已修改，请使用新用户名登录";
  } catch (error) { $("usernameError").textContent = error.message; }
});
$("chooseButton").addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", () => { addFiles(fileInput.files); fileInput.value = ""; });
$("clearButton").addEventListener("click", () => { state.queue = []; renderQueue(); setStatus(""); });
$("uploadButton").addEventListener("click", uploadAll);
$("refreshButton").addEventListener("click", refreshHistory);
$("copyAllButton").addEventListener("click", () => copyText(state.results.map((item) => item.url).join("\n")));
$("qualityInput").addEventListener("input", () => { $("qualityValue").textContent = $("qualityInput").value; });
[
  ["dragenter", (event) => { event.preventDefault(); dropZone.classList.add("dragover"); }],
  ["dragover", (event) => { event.preventDefault(); dropZone.classList.add("dragover"); }],
  ["dragleave", () => dropZone.classList.remove("dragover")],
  ["drop", (event) => { event.preventDefault(); dropZone.classList.remove("dragover"); addFiles(event.dataTransfer.files); }],
].forEach(([name, handler]) => dropZone.addEventListener(name, handler));
dropZone.addEventListener("click", (event) => { if (event.target !== $("chooseButton")) fileInput.click(); });
dropZone.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") fileInput.click(); });
document.addEventListener("paste", (event) => { const files = Array.from(event.clipboardData?.files || []); if (files.length) { addFiles(files); showToast("已从剪贴板添加图片"); } });

(async function init() {
  try { const me = await api("/api/me"); showApp(me); await refreshHistory(); }
  catch (_) { showLogin(); }
})();
