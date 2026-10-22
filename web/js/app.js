const ALLOWED = new Set(["jpg", "jpeg", "png", "webp", "gif", "avif"]);
const MAX_FILE = 10 * 1024 * 1024;
const MAX_FILES = 20;
const state = { csrf:"", username:"", queue:[], results:[], history:[], folders:[], currentFolder:null, page:1, pageCount:1, total:0, settings:null, toastTimer:null, confirmResolver:null, preview:null, uploading:false, settingsSaving:false, historyRequest:0, historyLoaded:false, historyDirty:true, historyViewKey:"", foldersRequest:0, folderEditId:null, moveIds:[], moveFolderId:null };
const $ = (id) => document.getElementById(id);

function formatBytes(bytes) {
  if (!Number.isFinite(Number(bytes)) || Number(bytes) <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB"]; const index = Math.min(3, Math.floor(Math.log(Number(bytes)) / Math.log(1024)));
  return `${(Number(bytes) / 1024 ** index).toFixed(index ? 1 : 0)} ${units[index]}`;
}
function ext(file) { return file.name.split(".").pop().toLowerCase(); }
function showToast(message) { const node = $("toast"); node.textContent = message; node.classList.add("show"); clearTimeout(state.toastTimer); state.toastTimer = setTimeout(() => node.classList.remove("show"), 2800); }
function setStatus(message, error = false) { const node = $("uploadStatus"); node.textContent = message; node.classList.toggle("error", error); }
function setVisible(id, visible) { $(id).classList.toggle("hidden", !visible); }

async function api(path, options = {}) {
  const response = await fetch(path, { credentials:"same-origin", ...options }); let data = {};
  try { data = await response.json(); } catch (_) { /* handled below */ }
  if (response.status === 401) { if (path !== "/api/login") showLogin("登录已过期，请重新登录"); throw new Error(data.error || "登录已过期"); }
  if (!response.ok) throw new Error(data.error || `请求失败（${response.status}）`);
  return data;
}
function showLogin(message = "") { document.body.classList.remove("auth-checking"); setVisible("appView", false); setVisible("loginView", true); closeModals(); $("loginPassword").value = ""; if (message) $("loginError").textContent = message; }
function showApp(me) { document.body.classList.remove("auth-checking"); setVisible("loginView", false); setVisible("appView", true); state.username = me.username; state.csrf = me.csrf; $("loginError").textContent = ""; updateUsage(me.usage); $("menuUsername").textContent = me.username; }
function updateUsage(usage = {}) {
  const used = Number(usage.bytes || 0);
  const cap = Number(usage.capacity || 3 * 1024 ** 3);
  if ($("usageText")) $("usageText").textContent = `${formatBytes(used)} / ${formatBytes(cap)}`;
  if ($("usageBar")) $("usageBar").style.setProperty("--usage", `${cap ? Math.min(100, used / cap * 100) : 0}%`);
}
function legacyCopy(value) {
  const active = document.activeElement;
  const selection = document.getSelection();
  const ranges = selection ? Array.from({ length:selection.rangeCount }, (_, i) => selection.getRangeAt(i).cloneRange()) : [];
  const fallback = document.createElement("textarea");
  try {
    fallback.value = value;
    fallback.setAttribute("readonly", "");
    fallback.style.position = "fixed";
    fallback.style.opacity = "0";
    document.body.append(fallback);
    fallback.focus();
    fallback.select();
    return document.execCommand("copy");
  } catch (_) {
    return false;
  } finally {
    fallback.remove();
    active?.focus({ preventScroll:true });
    if (selection) { selection.removeAllRanges(); ranges.forEach((range) => selection.addRange(range)); }
  }
}
async function copyValue(value, label = "链接", notify = true) {
  let copied = false;
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(value);
      copied = true;
    }
  } catch (_) { /* Try the compatibility path after a rejected API write too. */ }
  if (!copied) copied = legacyCopy(value);
  if (notify) showToast(copied ? `${label}已复制` : "自动复制受限，请选择链接后手动复制");
  return copied;
}
function beginAutoCopy(mode) {
  if (!mode || mode === "off") return null;
  // Start the clipboard operation before upload's await loses user activation.
  // Safari accepts a promise-backed ClipboardItem for asynchronously produced text.
  if (!navigator.clipboard?.write || typeof ClipboardItem === "undefined" || navigator.userActivation?.isActive === false) return null;
  let resolveText, rejectText;
  const text = new Promise((resolve, reject) => { resolveText = resolve; rejectText = reject; });
  const data = text.then((value) => new Blob([value], { type:"text/plain" }));
  void data.catch(() => {});
  try {
    const result = Promise.resolve(navigator.clipboard.write([new ClipboardItem({ "text/plain":data })])).then(() => true, () => false);
    return { result, resolve:resolveText, cancel:() => rejectText(new Error("上传未完成")) };
  } catch (_) {
    rejectText(new Error("浏览器不支持延迟复制"));
    return null;
  }
}
async function finishAutoCopy(pending, files, mode) {
  const text = files.map((item) => copyText(item, mode)).join("\n");
  const input = $("batchCopyText");
  const message = $("batchCopyMessage");
  input.value = text;
  input.rows = Math.min(4, Math.max(1, files.length));
  $("batchCopyButton").textContent = `复制${copyLabel(mode)}`;
  setVisible("batchCopyPanel", true);
  message.textContent = "上传成功，正在复制…";
  let copied = false;
  if (pending) { pending.resolve(text); copied = await pending.result; }
  if (!copied) copied = await copyValue(text, copyLabel(mode), false);
  message.textContent = copied ? `上传成功，${copyLabel(mode)}已复制` : "上传成功，浏览器限制了自动复制，请点击下方按钮；仍失败时可选中文字手动复制。";
  if (copied) showToast(`${copyLabel(mode)}已复制`);
}
function imageUrl(item) {
  if (item?.url) return String(item.url);
  if (item?.path) return new URL(`/${String(item.path).replace(/^\/+/, "")}`, location.origin).href;
  return "";
}
function imageName(item) {
  return String(item?.name || item?.path?.split("/").pop() || item?.original_name || "图片");
}
function imageSize(item) {
  return Number(item?.size_bytes ?? item?.size ?? 0);
}
function imageExtension(item) {
  const name = imageName(item);
  return String(item?.extension || `.${name.split(".").pop()}`).replace(/^\./, "").toUpperCase();
}
function imageDate(item) {
  const raw = item?.created_at ?? (item?.mtime ? Number(item.mtime) * 1000 : "");
  const date = raw ? new Date(raw) : null;
  return date && !Number.isNaN(date.getTime()) ? date.toLocaleString() : "时间未知";
}
function copyText(item, type = "direct") {
  const url = imageUrl(item);
  if (type === "markdown") return item?.markdown || (url ? `![图片](${url})` : "");
  if (type === "html") return item?.html || (url ? `<img src="${url}" alt="图片">` : "");
  if (type === "bbcode") return url ? `[img]${url}[/img]` : "";
  return url;
}
function copyLabel(type = "direct") {
  if (type === "markdown") return "Markdown";
  if (type === "html") return "HTML";
  if (type === "bbcode") return "BBCode";
  return "图片直链";
}
function copyItem(item, type = "direct") { return copyValue(copyText(item, type), copyLabel(type)); }
function copySelector(item, actionsClass, labels) {
  let selected = "direct";
  const value = button("", "copy-value");
  const actions = document.createElement("div"); actions.className = actionsClass; actions.setAttribute("aria-label", "链接格式");
  const controls = labels.map(([label, type]) => {
    const control = button(label, "button secondary small-button");
    control.addEventListener("click", () => select(type));
    actions.append(control);
    return [control, type];
  });
  function select(type) {
    selected = type;
    value.textContent = copyText(item, type);
    value.title = `点击复制${copyLabel(type)}`;
    value.setAttribute("aria-label", `复制${copyLabel(type)}`);
    for (const [control, controlType] of controls) {
      const active = controlType === type;
      control.classList.toggle("active", active);
      control.setAttribute("aria-pressed", String(active));
    }
  }
  value.addEventListener("click", () => copyItem(item, selected));
  select(selected);
  return { value, actions };
}
function button(text, className = "button secondary") { const node = document.createElement("button"); node.type = "button"; node.className = className; node.textContent = text; return node; }
function imageThumb(src, alt = "") { const node = document.createElement("img"); node.className = "thumb"; node.src = src; node.alt = alt; node.loading = "lazy"; node.addEventListener("load", () => node.classList.remove("is-broken")); node.addEventListener("error", () => node.classList.add("is-broken")); return node; }
function setBusy(buttonNode, busy, busyText) { if (!buttonNode.dataset.idleText) buttonNode.dataset.idleText = buttonNode.textContent; buttonNode.disabled = busy; buttonNode.textContent = busy ? busyText : buttonNode.dataset.idleText; buttonNode.setAttribute("aria-busy", String(busy)); }
function syncThemeButton() { const light = document.documentElement.dataset.theme === "light"; $("themeButton").textContent = light ? "☾" : "☀"; $("themeButton").setAttribute("aria-label", light ? "切换为深色主题" : "切换为浅色主题"); }

function renderQueue() {
  $("chooseButton").disabled = state.uploading;
  $("dropZone").classList.toggle("is-disabled", state.uploading);
  $("dropZone").setAttribute("aria-disabled", String(state.uploading));
}
function addFiles(fileList) {
  if (state.uploading) { showToast("正在上传，请稍后再添加图片"); return; }
  const existing = new Set();
  const skipped = { invalid:0, tooLarge:0, duplicate:0, overflow:0 };
  for (const file of Array.from(fileList || [])) {
    const identity = `${file.name}:${file.size}:${file.lastModified}`;
    if (!ALLOWED.has(ext(file)) || file.size <= 0) { skipped.invalid++; continue; }
    if (file.size > MAX_FILE) { skipped.tooLarge++; continue; }
    if (existing.has(identity)) { skipped.duplicate++; continue; }
    if (state.queue.length >= MAX_FILES) { skipped.overflow++; continue; }
    existing.add(identity); state.queue.push({ id:globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`, file, preview:URL.createObjectURL(file), status:"等待上传" });
  }
  const notices = [];
  if (skipped.invalid) notices.push(`${skipped.invalid} 个格式无效`);
  if (skipped.tooLarge) notices.push(`${skipped.tooLarge} 个超过 10 MB`);
  if (skipped.duplicate) notices.push(`${skipped.duplicate} 个重复文件`);
  if (skipped.overflow) notices.push(`${skipped.overflow} 个超过 20 张限制`);
  if (notices.length) showToast(`已跳过：${notices.join("，")}`);
  renderQueue();
  if (state.queue.length) void uploadAll();
}

function resultCard(item) {
  const card = document.createElement("article");
  card.className = "result-card";

  // Thumbnail
  const thumbWrap = document.createElement("div");
  thumbWrap.className = "card-thumb-wrap";
  const img = imageThumb(imageUrl(item), imageName(item));
  img.className = "card-thumb";
  thumbWrap.append(img);
  thumbWrap.addEventListener("click", () => openPreview(item));

  // Body
  const body = document.createElement("div");
  body.className = "card-body";

  const title = document.createElement("div");
  title.className = "card-filename";
  title.textContent = imageName(item);
  title.title = imageName(item);

  const meta = document.createElement("div");
  meta.className = "card-meta-text";
  meta.textContent = `大小: ${formatBytes(imageSize(item))} · 已上传`;

  let selectedFormat = "html";
  const copyInput = document.createElement("input");
  copyInput.type = "text";
  copyInput.className = "card-copy-input";
  copyInput.readOnly = true;
  copyInput.value = copyText(item, selectedFormat);
  copyInput.title = "点击复制，可横向滑动查看完整内容";
  copyInput.addEventListener("click", () => {
    copyValue(copyInput.value, copyLabel(selectedFormat));
    copyInput.select();
  });

  body.append(title, meta, copyInput);

  // Bottom format toolbar
  const toolbar = document.createElement("div");
  toolbar.className = "card-format-toolbar";

  const formats = [
    { type: "direct", icon: "🔗", label: "图片直链" },
    { type: "html", icon: "</>", label: "HTML代码" },
    { type: "markdown", icon: "M↓", label: "Markdown" }
  ];

  const buttons = formats.map(({ type, icon, label }) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "card-fmt-btn" + (type === selectedFormat ? " active" : "");
    btn.textContent = icon;
    btn.title = label;
    btn.setAttribute("aria-label", label);
    btn.addEventListener("click", () => {
      selectedFormat = type;
      buttons.forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      copyInput.value = copyText(item, selectedFormat);
      copyInput.scrollLeft = 0;
    });
    toolbar.append(btn);
    return btn;
  });

  card.append(thumbWrap, body, toolbar);
  return card;
}

function renderResults() {
  const grid = $("resultGrid");
  grid.replaceChildren(...state.results.map(resultCard));
  setVisible("resultSection", state.results.length > 0);
}
async function uploadAll() {
  if (!state.queue.length || state.uploading) return;
  const batch = [...state.queue]; const batchIds = new Set(batch.map((item) => item.id));
  state.uploading = true; setStatus("正在上传并处理图片…"); batch.forEach((item) => { item.status = "处理中"; }); renderQueue();
  let uploaded = false;
  const mode = state.settings?.auto_copy;
  const pendingCopy = beginAutoCopy(mode);
  setVisible("batchCopyPanel", false);
  try {
    const form = new FormData(); batch.forEach((item) => form.append("files", item.file, item.file.name));
    const payload = await api("/api/upload", { method:"POST", headers:{ "X-CSRF-Token":state.csrf }, body:form });
    uploaded = true;
    const newFiles = Array.isArray(payload.files) ? payload.files : [];
    state.historyDirty = true;
    batch.forEach((item) => URL.revokeObjectURL(item.preview));
    state.queue = state.queue.filter((item) => !batchIds.has(item.id));
    renderQueue();
    const existingIds = new Set(state.results.map((item) => item.id));
    const uniqueNew = newFiles.filter((item) => !existingIds.has(item.id));
    state.results = [...uniqueNew, ...state.results];
    renderResults();
    updateUsage(payload.usage);
    setStatus("");
    if (mode && mode !== "off" && uniqueNew.length > 0) {
      await finishAutoCopy(pendingCopy, uniqueNew, mode);
    } else {
      pendingCopy?.cancel();
    }
  } catch (error) {
    pendingCopy?.cancel();
    if (!uploaded) {
      batch.forEach((item) => URL.revokeObjectURL(item.preview));
      state.queue = state.queue.filter((item) => !batchIds.has(item.id));
      setStatus(`上传失败：${error.message}`, true);
    }
  } finally {
    state.uploading = false;
    renderQueue();
  }
}

function historyFolderFromRoute() {
  const match = location.hash.match(/^#\/history\/folder\/([^/]+)$/);
  return match ? decodeURIComponent(match[1]) : null;
}
function isHistoryRoute() { return location.hash === "#/history" || historyFolderFromRoute() !== null; }
function folderById(id) { return state.folders.find((folder) => folder.id === id) || null; }
function renderFolderGrid() {
  const grid = $("folderGrid"); if (!grid) return;
  $("folderCount").textContent = state.folders.length ? state.folders.length + " 个分类" : "";
  grid.replaceChildren();
  if (!state.folders.length) {
    grid.append(Object.assign(document.createElement("div"), { className:"empty", textContent:"尚未创建分类，点击右上角“新建分类”开始整理图片。" }));
    return;
  }
  for (const folder of state.folders) {
    const card = document.createElement("article"); card.className = "folder-card";
    const main = button("", "folder-main"); main.setAttribute("aria-label", "打开分类 " + folder.name);
    const icon = document.createElement("span"); icon.className = "folder-icon"; icon.textContent = "📁";
    const text = document.createElement("span"); text.className = "folder-card-text";
    const name = document.createElement("strong"); name.textContent = folder.name;
    const count = document.createElement("small"); count.textContent = folder.image_count + " 张图片";
    text.append(name, count); main.append(icon, text);
    main.addEventListener("click", () => { location.hash = "#/history/folder/" + encodeURIComponent(folder.id); });
    const menu = document.createElement("details"); menu.className = "folder-menu";
    const summary = document.createElement("summary"); summary.textContent = "⋯"; summary.setAttribute("aria-label", "管理分类 " + folder.name);
    const popover = document.createElement("div"); popover.className = "folder-menu-popover";
    const rename = button("重命名", "menu-button"); rename.addEventListener("click", () => openFolderEditor(folder));
    const remove = button("删除分类", "menu-button danger-text"); remove.addEventListener("click", () => deleteFolder(folder));
    popover.append(rename, remove); menu.append(summary, popover); menu.addEventListener("click", (event) => event.stopPropagation());
    card.append(main, menu); grid.append(card);
  }
}
async function loadFolders() {
  const requestId = ++state.foldersRequest; const payload = await api("/api/folders");
  if (requestId !== state.foldersRequest) return;
  state.folders = Array.isArray(payload.folders) ? payload.folders : [];
  renderFolderGrid();
}
function updateHistoryHeader() {
  const folder = folderById(state.currentFolder); const inside = Boolean(state.currentFolder);
  if ($("historyTitle")) $("historyTitle").textContent = inside ? "历史上传 / " + (folder?.name || "分类") : "历史上传";
  if ($("historyBackButton")) {
    $("historyBackButton").textContent = "返回上传";
    $("historyBackButton").href = "#/upload";
  }
  if ($("newFolderButton")) $("newFolderButton").textContent = "＋ 新建分类";
  if ($("historyAreaTitle")) $("historyAreaTitle").textContent = inside ? (folder?.name || "分类") : "未分类图片";
  setVisible("folderSection", !inside);
  setVisible("folderInsideActions", inside);
}
function historyViewKey(folderId = state.currentFolder, page = state.page) { return `${folderId || "unfiled"}:${Math.max(1, Number(page) || 1)}`; }
function restoreHistoryThumbs() {
  document.querySelectorAll("#historyGrid .history-item").forEach((card, index) => {
    const item = state.history[index]; const image = card.querySelector(":scope > .thumb"); const src = imageUrl(item);
    if (image && src && image.getAttribute("src") !== src) image.src = src;
  });
}
function historyLoadingNode() { return Object.assign(document.createElement("div"), { className:"empty", textContent:"正在读取历史记录…" }); }
function showHistoryLoading() { $("historyGrid").replaceChildren(historyLoadingNode()); }
function setRoute() {
  const route = location.hash.replace(/^#\//, "") || "upload"; const nextFolder = historyFolderFromRoute();
  const history = route === "history" || nextFolder !== null;
  if (history && state.currentFolder !== nextFolder) state.page = 1;
  const routeViewChanged = history && state.historyLoaded && state.historyViewKey !== historyViewKey(nextFolder, state.page);
  state.currentFolder = history ? nextFolder : null;
  if (routeViewChanged) { state.historyRequest += 1; showHistoryLoading(); }
  setVisible("uploadView", !history); setVisible("historyView", history);
  document.querySelectorAll("[data-route]").forEach((node) => node.classList.toggle("active", node.dataset.route === (history ? "history" : "upload")));
  if (history) {
    setVisible("processingPanel", false); $("processingButton").setAttribute("aria-expanded", "false"); updateHistoryHeader();
    loadFolders().then(() => {
      if (state.currentFolder && !folderById(state.currentFolder)) { showToast("分类已被删除，已返回未分类"); location.hash = "#/history"; return; }
      if (!state.historyLoaded || state.historyDirty || state.historyViewKey !== historyViewKey()) loadHistory(true, state.page, routeViewChanged); else restoreHistoryThumbs();
    }).catch((error) => {
      $("historySummary").textContent = "读取分类失败";
      $("folderGrid").replaceChildren(Object.assign(document.createElement("div"), { className:"empty", textContent:"读取失败：" + error.message }));
      if (!state.historyLoaded || state.historyDirty || state.historyViewKey !== historyViewKey()) loadHistory(true, state.page, routeViewChanged); else restoreHistoryThumbs();
    });
  }
}
async function loadSettings() { try { state.settings = await api("/api/settings"); fillSettings(); } catch (error) { $("processingError").textContent = error.message; } }
function syncSettingsControls() {
  $("autoCopy").disabled = !$("autoCopyEnabled").checked;
  $("webpQuality").disabled = !$("convertWebp").checked;
  for (const id of ["watermarkText", "watermarkSite", "watermarkUsername"]) $(id).disabled = !$("watermarkEnabled").checked;
  $("autoDeleteDays").disabled = !$("autoDeleteEnabled").checked;
}
function fillSettings() {
  const s = state.settings || {};
  $("convertWebp").checked = !!s.convert_webp; $("webpQuality").value = s.webp_quality || 85; $("qualityOutput").textContent = s.webp_quality || 85;
  $("stripMetadata").checked = s.strip_metadata !== false; $("watermarkEnabled").checked = !!s.watermark_enabled; $("watermarkSite").checked = !!s.watermark_site_enabled; $("watermarkUsername").checked = !!s.watermark_username_enabled; $("watermarkText").value = s.watermark_text || "";
  $("autoCopyEnabled").checked = !!s.auto_copy && s.auto_copy !== "off";
  $("autoCopy").value = s.auto_copy && s.auto_copy !== "off" ? s.auto_copy : "direct";
  $("autoDeleteEnabled").checked = !!s.auto_delete_enabled; $("autoDeleteDays").value = s.auto_delete_days || 30;
  syncSettingsControls();
}
async function saveSettings(event) {
  event.preventDefault(); if (state.settingsSaving) return; state.settingsSaving = true; $("processingError").textContent = ""; setBusy($("saveProcessingButton"), true, "正在保存…");
  const data = { convert_webp:$("convertWebp").checked, webp_quality:Number($("webpQuality").value), strip_metadata:$("stripMetadata").checked, watermark_enabled:$("watermarkEnabled").checked, watermark_site_enabled:$("watermarkSite").checked, watermark_username_enabled:$("watermarkUsername").checked, watermark_text:$("watermarkText").value.trim(), auto_copy:$("autoCopyEnabled").checked ? $("autoCopy").value : "off", auto_delete_enabled:$("autoDeleteEnabled").checked, auto_delete_days:Number($("autoDeleteDays").value) };
  try { state.settings = await api("/api/settings", { method:"PATCH", headers:{ "Content-Type":"application/json", "X-CSRF-Token":state.csrf }, body:JSON.stringify(data) }); fillSettings(); showToast("图片处理设置已保存"); }
  catch (error) { $("processingError").textContent = error.message; }
  finally { state.settingsSaving = false; setBusy($("saveProcessingButton"), false, "正在保存…"); }
}

function historyCard(item) {
  const card = document.createElement("article"); card.className = "history-item"; const name = imageName(item); const check = document.createElement("input"); check.type = "checkbox"; check.className = "history-select"; check.dataset.id = item.id; check.setAttribute("aria-label", `选择 ${name}`); check.addEventListener("change", updateHistorySelection); card.append(check); const image = imageThumb(imageUrl(item), item.original_name || name); image.addEventListener("click", () => openPreview(item)); card.append(image); const top = document.createElement("div"); top.className = "history-top"; const body = document.createElement("div"); body.className = "history-body"; const meta = document.createElement("span"); meta.className = "item-meta"; meta.textContent = `${formatBytes(imageSize(item))} · ${imageExtension(item)} · ${imageDate(item)}`; const selector = copySelector(item, "history-actions", [["直链","direct"],["MD","markdown"],["HTML","html"]]); body.append(meta, selector.value); top.append(body); card.append(top); const del = button("删除", "button danger small-button"); del.addEventListener("click", () => deleteImages([item.id], `“${name}”`)); selector.actions.append(del); card.append(selector.actions); return card;
}
function updateHistorySelection() {
  const checks = Array.from(document.querySelectorAll(".history-select")); const selected = checks.filter((node) => node.checked).length;
  $("selectAll").checked = checks.length > 0 && selected === checks.length; $("selectAll").indeterminate = selected > 0 && selected < checks.length;
  $("selectionLabel").textContent = selected ? `已选择 ${selected} 张` : "选择当前页";
  $("moveSelectedButton").disabled = selected === 0; $("batchDeleteButton").disabled = selected === 0;
}
async function loadHistory(updateRoute = true, requestedPage = state.page, replaceStale = false) {
  return loadHistoryV2(updateRoute, requestedPage, replaceStale);
}
function selectedIds() { return Array.from(document.querySelectorAll(".history-select:checked")).map((node) => node.dataset.id); }
function imageMoreMenuV2(item, name) {
  const menu = document.createElement("details"); menu.className = "more-menu";
  const summary = document.createElement("summary"); summary.textContent = "更多"; menu.append(summary);
  const popover = document.createElement("div"); popover.className = "more-popover";
  const move = button("移动到分类", "menu-button"); move.addEventListener("click", () => openMoveModal([item.id]));
  const out = button("移出分类", "menu-button"); out.disabled = !item.folder_id; out.addEventListener("click", () => moveImagesV2([item.id], null));
  const remove = button("删除图片", "menu-button danger-text"); remove.addEventListener("click", () => deleteImagesV2([item.id], "“" + name + "”"));
  popover.append(move, out, remove); menu.append(popover); menu.addEventListener("click", (event) => event.stopPropagation());
  return menu;
}
function historyCardV2(item) {
  const card = document.createElement("article"); card.className = "history-item"; const name = imageName(item);
  const check = document.createElement("input"); check.type = "checkbox"; check.className = "history-select"; check.dataset.id = item.id; check.setAttribute("aria-label", "选择 " + name); check.addEventListener("change", updateHistorySelection); card.append(check);
  const image = imageThumb(imageUrl(item), item.original_name || name); image.addEventListener("click", () => openPreview(item)); card.append(image);
  const top = document.createElement("div"); top.className = "history-top"; const body = document.createElement("div"); body.className = "history-body";
  const meta = document.createElement("span"); meta.className = "item-meta"; meta.textContent = formatBytes(imageSize(item)) + " · " + imageExtension(item) + " · " + imageDate(item);
  const selector = copySelector(item, "history-actions", [["直链","direct"],["MD","markdown"],["HTML","html"]]); body.append(meta, selector.value); top.append(body); card.append(top);
  selector.actions.append(imageMoreMenuV2(item, name)); card.append(selector.actions); return card;
}
async function loadHistoryV2(updateRoute = true, requestedPage = state.page, replaceStale = false) {
  if (updateRoute && !isHistoryRoute()) return;
  const requestId = ++state.historyRequest; const firstLoad = !state.historyLoaded; const grid = $("historyGrid"); state.historyDirty = true; grid.setAttribute("aria-busy", "true");
  $("refreshButton").disabled = true; $("selectAll").disabled = true; $("moveSelectedButton").disabled = true; $("batchDeleteButton").disabled = true;
  if (firstLoad || replaceStale) grid.replaceChildren(historyLoadingNode());
  try {
    const folderParam = state.currentFolder || "unfiled";
    const payload = await api("/api/images?page=" + Math.max(1, requestedPage) + "&page_size=40&folder=" + encodeURIComponent(folderParam));
    if (requestId !== state.historyRequest) return;
    state.history = Array.isArray(payload.files) ? payload.files : [];
    state.page = Math.max(1, Number(payload.page) || 1);
    state.pageCount = Math.max(1, Number(payload.page_count) || 1);
    state.total = Math.max(state.history.length, Number(payload.total) || 0);
    updateUsage(payload.usage);
    updateHistoryHeader();
    if ($("historySummary")) $("historySummary").textContent = state.currentFolder ? state.total + " 张图片" : state.total + " 张图片 · " + state.folders.length + " 个分类";
    if ($("pageText")) $("pageText").textContent = state.page + " / " + state.pageCount;
    const emptyText = state.currentFolder ? "这个分类还没有图片" : "未分类区域为空";
    grid.replaceChildren(...(state.history.length ? state.history.map(historyCardV2) : [Object.assign(document.createElement("div"), { className:"empty", textContent:emptyText })]));
    state.historyLoaded = true;
    state.historyDirty = false;
    state.historyViewKey = historyViewKey(state.currentFolder, state.page);
    $("selectAll").checked = false;
    $("selectAll").indeterminate = false;
    $("selectAll").disabled = state.history.length === 0;
    updateHistorySelection();
  } catch (error) {
    if (requestId !== state.historyRequest) return;
    if (!state.historyLoaded || replaceStale) {
      state.history = [];
      if ($("historySummary")) $("historySummary").textContent = "读取历史记录失败";
      grid.replaceChildren(Object.assign(document.createElement("div"), { className:"empty", textContent:"读取失败：" + error.message }));
      updateHistorySelection();
    } else {
      showToast("刷新失败：" + error.message);
    }
  } finally {
    if (requestId === state.historyRequest) { grid.setAttribute("aria-busy", "false"); $("refreshButton").disabled = false; $("prevPage").disabled = state.page <= 1; $("nextPage").disabled = state.page >= state.pageCount; }
  }
}
async function deleteImagesV2(ids, label = "选中的图片") {
  if (!ids.length || !await confirmAction(label + "删除后将无法恢复。")) return;
  try {
    const payload = ids.length === 1 ? await api("/api/images/" + ids[0], { method:"DELETE", headers:{ "X-CSRF-Token":state.csrf } }) : await api("/api/images/batch-delete", { method:"POST", headers:{ "Content-Type":"application/json", "X-CSRF-Token":state.csrf }, body:JSON.stringify({ ids }) });
    updateUsage(payload.usage); state.historyDirty = true; showToast(ids.length === 1 ? "图片已删除" : "已删除 " + (payload.deleted ?? ids.length) + " 张图片"); await loadFolders(); await loadHistoryV2(true, state.page);
  } catch (error) { showToast(error.message); }
}
async function moveImagesV2(ids, folderId) {
  try {
    const payload = await api("/api/images/move", { method:"POST", headers:{ "Content-Type":"application/json", "X-CSRF-Token":state.csrf }, body:JSON.stringify({ ids, folder_id:folderId }) });
    showToast("已移动 " + (payload.moved || ids.length) + " 张图片"); closeModals(); await loadFolders(); await loadHistoryV2(true, 1);
  } catch (error) { showToast(error.message); }
}
function openMoveModal(ids) {
  state.moveIds = ids; const choices = $("moveChoices"); choices.replaceChildren();
  const addChoice = (id, name, checked) => { const label = document.createElement("label"); label.className = "folder-choice"; const input = document.createElement("input"); input.type = "radio"; input.name = "moveFolder"; input.value = id || ""; input.checked = checked; const text = document.createElement("span"); text.textContent = name; label.append(input, text); choices.append(label); };
  if (state.currentFolder) addChoice(null, "未分类", false); for (const folder of state.folders) { if (folder.id !== state.currentFolder) addChoice(folder.id, folder.name, false); }
  $("moveError").textContent = ""; $("moveModal").classList.remove("hidden"); choices.querySelector("input:checked")?.focus();
}
function openFolderEditor(folder = null) {
  state.folderEditId = folder?.id || null; $("folderEditorTitle").textContent = folder ? "重命名分类" : "新建分类"; $("folderSubmitButton").textContent = folder ? "保存名称" : "创建分类"; $("folderName").value = folder?.name || ""; $("folderError").textContent = ""; $("folderEditorModal").classList.remove("hidden"); $("folderName").focus();
}
async function submitFolder(event) {
  event.preventDefault(); const name = $("folderName").value.trim(); const editing = Boolean(state.folderEditId); const submit = $("folderSubmitButton"); setBusy(submit, true, editing ? "正在保存…" : "正在创建…"); $("folderError").textContent = "";
  try {
    const path = editing ? "/api/folders/" + encodeURIComponent(state.folderEditId) : "/api/folders";
    await api(path, { method:editing ? "PATCH" : "POST", headers:{ "Content-Type":"application/json", "X-CSRF-Token":state.csrf }, body:JSON.stringify({ name }) });
    closeModals(); await loadFolders(); updateHistoryHeader(); if (isHistoryRoute()) await loadHistoryV2(true, editing ? state.page : 1); showToast(editing ? "分类名称已修改" : "分类已创建");
  } catch (error) { $("folderError").textContent = error.message; }
  finally { setBusy(submit, false, editing ? "正在保存…" : "正在创建…"); }
}
async function deleteFolder(folder) {
  const message = "删除“" + folder.name + "”分类？其中 " + folder.image_count + " 张图片将移回未分类。图片文件和公开直链不会受到影响。";
  if (!await confirmAction(message)) return;
  try {
    const payload = await api("/api/folders/" + encodeURIComponent(folder.id), { method:"DELETE", headers:{ "X-CSRF-Token":state.csrf } }); showToast((payload.moved || 0) + " 张图片已移回未分类");
    if (state.currentFolder === folder.id) location.hash = "#/history"; else { await loadFolders(); await loadHistoryV2(true, state.page); }
  } catch (error) { showToast(error.message); }
}
loadHistory = loadHistoryV2; deleteImages = deleteImagesV2;
async function deleteImages(ids, label = "选中的图片") { if (!ids.length || !await confirmAction(`${label}删除后将无法恢复。`)) return; try { const payload = ids.length === 1 ? await api(`/api/images/${ids[0]}`, { method:"DELETE", headers:{ "X-CSRF-Token":state.csrf } }) : await api("/api/images/batch-delete", { method:"POST", headers:{ "Content-Type":"application/json", "X-CSRF-Token":state.csrf }, body:JSON.stringify({ ids }) }); updateUsage(payload.usage); state.historyDirty = true; showToast(ids.length === 1 ? "图片已删除" : `已删除 ${payload.deleted ?? ids.length} 张图片`); await loadHistory(true, state.page); } catch (error) { showToast(error.message); } }
function openPreview(item) {
  state.preview = item;
  $("previewTitle").textContent = imageName(item);
  $("previewImage").src = imageUrl(item);
  const actions = $("previewActions");
  actions.replaceChildren();
  for (const [label, type] of [["复制直链", "direct"], ["复制 Markdown", "markdown"], ["复制 HTML", "html"]]) {
    const node = button(label, "button secondary");
    node.addEventListener("click", () => copyItem(item, type));
    actions.append(node);
  }
  const openNew = button("打开原图", "button primary");
  openNew.addEventListener("click", () => window.open(imageUrl(item), "_blank"));
  actions.append(openNew);
  setVisible("previewModal", true);
}

function openAccount() { document.querySelector(".account-menu").open = false; $("newUsername").value = state.username; for (const id of ["oldPassword", "newPassword", "confirmPassword"]) $(id).value = ""; $("usernameError").textContent = ""; $("passwordError").textContent = ""; $("accountModal").classList.remove("hidden"); $("newUsername").focus(); }
function closeModals() { if (state.confirmResolver) finishConfirm(false); document.querySelectorAll(".modal").forEach((node) => node.classList.add("hidden")); document.querySelectorAll(".account-menu").forEach((node) => { node.open = false; }); $("previewImage").removeAttribute("src"); state.preview = null; }
function confirmAction(message) { if (state.confirmResolver) finishConfirm(false); return new Promise((resolve) => { state.confirmResolver = resolve; $("confirmText").textContent = message; $("confirmModal").classList.remove("hidden"); $("acceptConfirm").focus(); }); }
function finishConfirm(value) { $("confirmModal").classList.add("hidden"); const resolver = state.confirmResolver; state.confirmResolver = null; resolver?.(value); }
async function submitUsername(event) { event.preventDefault(); const submit = event.submitter || event.currentTarget.querySelector("button[type=submit]"); const newUsername = $("newUsername").value.trim(); $("usernameError").textContent = ""; setBusy(submit, true, "正在修改…"); try { await api("/api/username", { method:"POST", headers:{ "Content-Type":"application/json", "X-CSRF-Token":state.csrf }, body:JSON.stringify({ newUsername }) }); $("loginUsername").value = newUsername; closeModals(); showLogin("用户名已修改，请使用新用户名登录"); } catch (error) { $("usernameError").textContent = error.message; } finally { setBusy(submit, false, "正在修改…"); } }
async function submitPassword(event) { event.preventDefault(); const submit = event.submitter || event.currentTarget.querySelector("button[type=submit]"); $("passwordError").textContent = ""; if ($("newPassword").value !== $("confirmPassword").value) { $("passwordError").textContent = "两次输入的新密码不一致"; return; } setBusy(submit, true, "正在修改…"); try { await api("/api/password", { method:"POST", headers:{ "Content-Type":"application/json", "X-CSRF-Token":state.csrf }, body:JSON.stringify({ oldPassword:$("oldPassword").value, newPassword:$("newPassword").value, confirmPassword:$("confirmPassword").value }) }); closeModals(); showLogin("密码已修改，请使用新密码登录"); } catch (error) { $("passwordError").textContent = error.message; } finally { setBusy(submit, false, "正在修改…"); } }

$("loginForm").addEventListener("submit", async (event) => { event.preventDefault(); const submit = event.submitter || event.currentTarget.querySelector("button[type=submit]"); if (submit.disabled) return; $("loginError").textContent = ""; setBusy(submit, true, "正在登录…"); try { const me = await api("/api/login", { method:"POST", headers:{ "Content-Type":"application/json" }, body:JSON.stringify({ username:$("loginUsername").value.trim(), password:$("loginPassword").value }) }); showApp(me); location.hash = "#/upload"; setRoute(); await loadSettings(); await loadFolders(); } catch (error) { $("loginError").textContent = error.message; } finally { setBusy(submit, false, "正在登录…"); } });
$("logoutButton").addEventListener("click", async (event) => { const submit = event.currentTarget; if (submit.disabled) return; setBusy(submit, true, "正在退出…"); try { await api("/api/logout", { method:"POST", headers:{ "X-CSRF-Token":state.csrf } }); } catch (_) {} finally { setBusy(submit, false, "正在退出…"); showLogin(); } });
$("accountButton").addEventListener("click", openAccount); $("usernameForm").addEventListener("submit", submitUsername); $("passwordForm").addEventListener("submit", submitPassword);
$("newFolderButton").addEventListener("click", () => openFolderEditor(null)); $("folderRenameButton")?.addEventListener("click", () => openFolderEditor(folderById(state.currentFolder))); $("folderForm").addEventListener("submit", submitFolder);
$("cancelMove").addEventListener("click", closeModals); $("acceptMove").addEventListener("click", () => { const selected = document.querySelector("input[name=moveFolder]:checked"); if (!selected) { showToast("请选择目标分类"); return; } moveImagesV2(state.moveIds, selected.value || null); }); $("moveSelectedButton").addEventListener("click", () => { const ids = selectedIds(); if (ids.length) openMoveModal(ids); });
$("themeButton").addEventListener("click", () => { const next = document.documentElement.dataset.theme === "light" ? "dark" : "light"; document.documentElement.dataset.theme = next; localStorage.setItem("imgdrop-theme", next); syncThemeButton(); }); syncThemeButton();
$("processingButton").setAttribute("aria-expanded", "false");
$("processingButton").addEventListener("click", () => { const opening = $("processingPanel").classList.contains("hidden"); setVisible("processingPanel", opening); $("processingButton").setAttribute("aria-expanded", String(opening)); if (opening) $("processingPanel").scrollIntoView({ behavior:"smooth", block:"start" }); });
$("closeProcessingButton").addEventListener("click", () => { setVisible("processingPanel", false); $("processingButton").setAttribute("aria-expanded", "false"); $("uploadCard").scrollIntoView({ behavior:"smooth", block:"start" }); });
$("processingForm").addEventListener("submit", saveSettings); $("webpQuality").addEventListener("input", () => { $("qualityOutput").textContent = $("webpQuality").value; });
for (const id of ["convertWebp", "watermarkEnabled", "autoDeleteEnabled", "autoCopyEnabled"]) $(id).addEventListener("change", syncSettingsControls);
$("chooseButton").addEventListener("click", () => { if (!state.uploading) $("fileInput").click(); }); $("fileInput").addEventListener("change", () => { addFiles($("fileInput").files); $("fileInput").value = ""; });
$("batchCopyButton").addEventListener("click", async () => {
  const input = $("batchCopyText");
  if (await copyValue(input.value, "本次结果", false)) {
    $("batchCopyMessage").textContent = "本次上传结果已复制";
    showToast("本次上传结果已复制");
  } else {
    input.focus(); input.select();
    $("batchCopyMessage").textContent = "已选中本次结果，请按 Ctrl+C / ⌘C 或长按复制。";
  }
});
const drop = $("dropZone"); ["dragenter","dragover"].forEach((eventName) => drop.addEventListener(eventName, (event) => { event.preventDefault(); if (!state.uploading) drop.classList.add("dragover"); })); ["dragleave","drop"].forEach((eventName) => drop.addEventListener(eventName, (event) => { event.preventDefault(); drop.classList.remove("dragover"); if (eventName === "drop") addFiles(event.dataTransfer.files); })); drop.addEventListener("click", (event) => { if (!state.uploading && !event.target.closest("button")) $("fileInput").click(); }); drop.addEventListener("keydown", (event) => { if (!state.uploading && (event.key === "Enter" || event.key === " ") && event.target === drop) { event.preventDefault(); $("fileInput").click(); } }); document.addEventListener("paste", (event) => { const files = event.clipboardData?.files; if (files?.length) addFiles(files); });
$("refreshButton").addEventListener("click", () => loadHistory(true, state.page)); $("prevPage").addEventListener("click", () => { if (state.page > 1) loadHistory(true, state.page - 1, true); }); $("nextPage").addEventListener("click", () => { if (state.page < state.pageCount) loadHistory(true, state.page + 1, true); }); $("selectAll").addEventListener("change", (event) => { document.querySelectorAll(".history-select").forEach((node) => { node.checked = event.target.checked; }); updateHistorySelection(); }); $("batchDeleteButton").addEventListener("click", () => { const ids = selectedIds(); if (ids.length) deleteImages(ids, `${ids.length} 张图片`); else showToast("请先选择图片"); });
document.querySelectorAll(".modal-close").forEach((node) => node.addEventListener("click", closeModals)); $("cancelConfirm").addEventListener("click", () => finishConfirm(false)); $("acceptConfirm").addEventListener("click", () => finishConfirm(true)); document.querySelectorAll(".modal").forEach((node) => node.addEventListener("click", (event) => { if (event.target === node) { if (node.id === "confirmModal") finishConfirm(false); else closeModals(); } })); document.addEventListener("keydown", (event) => { if (event.key === "Escape") { if (!$("confirmModal").classList.contains("hidden")) finishConfirm(false); else closeModals(); } }); window.addEventListener("hashchange", setRoute);

(async function init() { try { const me = await api("/api/me"); showApp(me); await loadSettings(); await loadFolders(); setRoute(); } catch (_) { showLogin(); } })();
