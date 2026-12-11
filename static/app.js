// ---- helpers ------------------------------------------------------------
const $ = (s) => document.querySelector(s);

const svg = (d) => `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
const ICONS = {
  text: svg('<path d="M5 6h14M12 6v13M9 19h6"/>'),
  copy: svg('<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/>'),
  link: svg('<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>'),
  file: svg('<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>'),
  image: svg('<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="1.6"/><path d="m21 16-5-5-8 9"/>'),
  download: svg('<path d="M12 4v11"/><path d="m7 10 5 5 5-5"/><path d="M5 20h14"/>'),
  trash: svg('<path d="M4 7h16"/><path d="M10 11v6M14 11v6"/><path d="M6 7l1 13h10l1-13"/><path d="M9 7V4h6v3"/>'),
};
const show = (el) => el.classList.remove("hidden");
const hide = (el) => el.classList.add("hidden");

async function api(path, { method = "GET", body = null } = {}) {
  const opts = { method, headers: { "x-kartdrop": "1" } };
  if (body !== null) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const r = await fetch(path, opts);
  let data = {};
  try { data = await r.json(); } catch (e) {}
  if (!r.ok) throw new Error(data.error || ("Lỗi " + r.status));
  return data;
}

function fmtBytes(n) {
  if (!n) return "0 B";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return (i === 0 ? n : n.toFixed(n < 10 ? 1 : 0)) + " " + u[i];
}
function fmtDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return d.toLocaleString(undefined, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

let toastTimer = null;
function toast(msg, isErr = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (isErr ? " err" : "");
  show(t);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => hide(t), 3000);
}

// ---- view switching -----------------------------------------------------
const views = { setup: "#view-setup", login: "#view-login", main: "#view-main" };
function switchView(name) {
  for (const v of Object.values(views)) hide($(v));
  show($(views[name]));
}

async function refreshStatus() {
  let s;
  try { s = await api("/api/status"); }
  catch (e) { setBadge("Lỗi kết nối", false); return; }

  if (!s.configured) { switchView("setup"); setBadge("Chưa cấu hình", false); return; }
  if (!s.authorized) { switchView("login"); setBadge("Chưa đăng nhập", false); return; }

  // authorized
  setBadge("✓ " + (s.me ? s.me.name : "Đã đăng nhập"), true);
  $("#me-line").textContent = (s.me ? s.me.name : "") + " · chỉ truy cập Saved Messages";
  $("#dl-dir").textContent = s.download_dir;
  if (s.autostart && s.autostart.supported) {
    show($("#autostart-row"));
    $("#autostart").checked = !!s.autostart.enabled;
  }
  applyTheme(s.theme || "auto");
  if (!s.fast_crypto) {
    toast("Thiếu thư viện cryptg — tốc độ sẽ chậm. Cài bằng lệnh: pip install cryptg", true);
  }
  switchView("main");
  loadFiles();
}

function setBadge(text, ok) {
  const b = $("#status-badge");
  b.textContent = text;
  b.className = "badge " + (ok ? "badge-ok" : "badge-muted");
}

// ---- setup --------------------------------------------------------------
$("#btn-save-config").addEventListener("click", async () => {
  const api_id = $("#api_id").value.trim();
  const api_hash = $("#api_hash").value.trim();
  $("#setup-error").textContent = "";
  try {
    await api("/api/config", { method: "POST", body: { api_id, api_hash } });
    refreshStatus();
  } catch (e) { $("#setup-error").textContent = e.message; }
});

// ---- login --------------------------------------------------------------
$("#btn-send-code").addEventListener("click", sendCode);
$("#btn-resend").addEventListener("click", sendCode);
async function sendCode() {
  const phone = $("#phone").value.trim();
  $("#phone-error").textContent = "";
  $("#btn-send-code").disabled = true;
  try {
    await api("/api/login/send_code", { method: "POST", body: { phone } });
    hide($("#phone-error"));
    show($("#step-code"));
    $("#code").focus();
    toast("Đã gửi mã tới Telegram của bạn");
  } catch (e) { $("#phone-error").textContent = e.message; }
  finally { $("#btn-send-code").disabled = false; }
}

$("#btn-sign-in").addEventListener("click", async () => {
  const code = $("#code").value.trim();
  $("#code-error").textContent = "";
  $("#btn-sign-in").disabled = true;
  try {
    const r = await api("/api/login/sign_in", { method: "POST", body: { code } });
    if (r.need_password) {
      show($("#step-password"));
      $("#password").focus();
      toast("Cần mật khẩu bảo mật 2 bước");
    } else {
      refreshStatus();
    }
  } catch (e) { $("#code-error").textContent = e.message; }
  finally { $("#btn-sign-in").disabled = false; }
});

$("#btn-password").addEventListener("click", async () => {
  const password = $("#password").value;
  $("#password-error").textContent = "";
  $("#btn-password").disabled = true;
  try {
    await api("/api/login/password", { method: "POST", body: { password } });
    refreshStatus();
  } catch (e) { $("#password-error").textContent = e.message; }
  finally { $("#btn-password").disabled = false; }
});

// ---- transfers (uploads & downloads) ------------------------------------
const transfers = {};   // localId -> {name, kind, phase, pct, status, meta, jobId}
let localSeq = 0;
let pollTimer = null;

function renderTransfers() {
  const box = $("#transfers");
  const ids = Object.keys(transfers);
  box.innerHTML = "";
  for (const id of ids) {
    const t = transfers[id];
    const el = document.createElement("div");
    el.className = "xfer";
    let metaCls = "xfer-meta";
    let meta = t.meta || "";
    if (t.status === "error") { metaCls += " err"; }
    if (t.status === "done") { metaCls += " ok"; }
    el.innerHTML = `
      <div class="xfer-top">
        <span class="xfer-name">${t.kind === "upload" ? "⬆" : "⬇"} ${escapeHtml(t.name)}</span>
        <span class="${metaCls}">${escapeHtml(meta)}</span>
      </div>
      <div class="bar"><i style="width:${t.pct}%"></i></div>`;
    box.appendChild(el);
  }
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

function ensurePolling() {
  if (pollTimer) return;
  pollTimer = setInterval(pollJobs, 600);
}
function maybeStopPolling() {
  const anyActive = Object.values(transfers).some((t) => t.status === "running");
  if (!anyActive && pollTimer) { clearInterval(pollTimer); pollTimer = null; }
}

async function pollJobs() {
  let data;
  try { data = await api("/api/jobs"); } catch (e) { return; }
  const byId = {};
  for (const j of data.jobs) byId[j.id] = j;

  let needFilesRefresh = false;
  const now = performance.now();
  for (const [lid, t] of Object.entries(transfers)) {
    if (!t.jobId || t.status !== "running") continue;
    const j = byId[t.jobId];
    if (!j) continue;
    if (j.status === "running") {
      // smoothed transfer speed
      if (t.lastT !== undefined) {
        const dt = (now - t.lastT) / 1000;
        if (dt >= 0.4) {
          const inst = Math.max(0, j.current - t.lastB) / dt;
          t.speed = t.speed === undefined ? inst : t.speed * 0.6 + inst * 0.4;
          t.lastT = now; t.lastB = j.current;
        }
      } else { t.lastT = now; t.lastB = j.current; }
      if (j.total > 0) {
        t.pct = Math.min(100, Math.round((j.current / j.total) * 100));
        t.meta = fmtBytes(j.current) + " / " + fmtBytes(j.total) + " · " + t.pct + "%"
          + (t.speed ? " · " + fmtBytes(t.speed) + "/s" : "");
      } else {
        t.meta = t.kind === "upload" ? "Đang kết nối…" : "Đang tải…";
      }
    } else if (j.status === "done") {
      finishTransfer(lid, j);
      if (t.kind === "upload") needFilesRefresh = true;
    } else if (j.status === "error") {
      failTransfer(lid, j.error || "không rõ");
    }
  }
  renderTransfers();
  maybeStopPolling();
  if (needFilesRefresh) loadFiles();
}

function finishTransfer(lid, j) {
  const t = transfers[lid];
  if (!t || t.status !== "running") return;
  t.pct = 100; t.status = "done";
  let meta = t.kind === "upload" ? "Đã gửi ✓" : "Đã lưu ✓";
  if (j && j.ended && j.total) {
    const secs = Math.max(0.1, j.ended - j.started);
    meta += ` · ${fmtBytes(j.total)} trong ${secs < 10 ? secs.toFixed(1) : Math.round(secs)}s (${fmtBytes(j.total / secs)}/s)`;
  }
  t.meta = meta;
  scheduleRemove(lid, 6000);
  if (t.jobId) api("/api/jobs/clear", { method: "POST", body: { id: t.jobId } }).catch(() => {});
}

function failTransfer(lid, msg) {
  const t = transfers[lid];
  if (!t || t.status !== "running") return;
  t.status = "error";
  t.meta = "Lỗi: " + msg;
  scheduleRemove(lid, 9000);
  if (t.jobId) api("/api/jobs/clear", { method: "POST", body: { id: t.jobId } }).catch(() => {});
}

function scheduleRemove(lid, delay = 4000) {
  setTimeout(() => { delete transfers[lid]; renderTransfers(); }, delay);
}

// ---- upload -------------------------------------------------------------
// Files go up one at a time: each one already uses many parallel
// connections to Telegram, and it keeps the browser's connection slots
// free for progress updates.
const uploadQueue = [];
let uploading = false;

function uploadFiles(fileList) {
  for (const file of Array.from(fileList)) {
    if (!file.size) { toast(`"${file.name}" rỗng, bỏ qua`, true); continue; }
    const lid = "L" + (++localSeq);
    const jobId = "u" + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
    transfers[lid] = { name: file.name, kind: "upload", pct: 0, status: "running",
                       meta: "Đang chờ…", jobId };
    uploadQueue.push({ lid, file, jobId });
  }
  renderTransfers();
  ensurePolling();
  pumpUploads();
}

function pumpUploads() {
  if (uploading || !uploadQueue.length) return;
  uploading = true;
  const { lid, file, jobId } = uploadQueue.shift();
  const t = transfers[lid];
  if (t) { t.meta = "Đang kết nối…"; renderTransfers(); }

  const qs = new URLSearchParams({ job: jobId, name: file.name, size: String(file.size) });
  const xhr = new XMLHttpRequest();
  xhr.open("POST", "/api/upload?" + qs.toString());
  xhr.setRequestHeader("x-kartdrop", "1");
  xhr.setRequestHeader("Content-Type", "application/octet-stream");
  const next = () => { uploading = false; pumpUploads(); };
  xhr.onload = () => {
    let resp = {};
    try { resp = JSON.parse(xhr.responseText); } catch (e) {}
    if (xhr.status >= 200 && xhr.status < 300) {
      pollJobs();                       // pick up final timing from the server
    } else {
      failTransfer(lid, resp.error || ("HTTP " + xhr.status));
      renderTransfers();
    }
    next();
  };
  xhr.onerror = () => { failTransfer(lid, "mất kết nối tới app"); renderTransfers(); next(); };
  xhr.send(file);                       // raw bytes, streamed by the browser
}

// ---- files list ---------------------------------------------------------
// Small previews for images. One request per image, at most 3 at a time,
// remembered so the 9-second refresh never re-downloads them.
const thumbCache = new Map();           // id -> Promise<blob URL or "">
const thumbWaiting = [];
let thumbActive = 0;
function thumbUrl(id) {
  if (thumbCache.has(id)) return thumbCache.get(id);
  const p = new Promise((resolve) => { thumbWaiting.push({ id, resolve }); pumpThumbs(); });
  thumbCache.set(id, p);
  return p;
}
function pumpThumbs() {
  while (thumbActive < 3 && thumbWaiting.length) {
    const { id, resolve } = thumbWaiting.shift();
    thumbActive++;
    fetch("/api/thumb?id=" + id, { headers: { "x-kartdrop": "1" } })
      .then((r) => (r.ok ? r.blob() : null))
      .then((b) => {
        const url = b ? URL.createObjectURL(b) : "";
        if (!url) setTimeout(() => thumbCache.delete(id), 60000);   // retry later
        resolve(url);
      }, () => { setTimeout(() => thumbCache.delete(id), 60000); resolve(""); })
      .finally(() => { thumbActive--; pumpThumbs(); });
  }
}

function linkHost(u) {
  try { return new URL(u).hostname.replace(/^www\./, ""); } catch (e) { return "link"; }
}
const actionBtn = (cls, title, icon) =>
  `<button class="icon-btn ${cls}" title="${title}" aria-label="${title}">${icon}</button>`;

async function loadFiles() {
  let data;
  try { data = await api("/api/files?limit=60"); }
  catch (e) { return; }
  const box = $("#files");
  box.innerHTML = "";
  if (!data.files || !data.files.length) {
    box.innerHTML = '<div class="empty">Chưa có gì. Thả file, dán ảnh, link hoặc chữ để bắt đầu.</div>';
    return;
  }
  for (const f of data.files) {
    const row = document.createElement("div");
    row.className = "file-row";
    let icon = ICONS.file;
    let sub = fmtBytes(f.size) + " · " + fmtDate(f.date);
    let actions = actionBtn("dl", "Tải về", ICONS.download);
    if (f.kind === "link") {
      icon = ICONS.link;
      sub = linkHost(f.url) + " · " + fmtDate(f.date);
      actions = actionBtn("copy", "Copy link", ICONS.copy);
    } else if (f.kind === "text") {
      icon = ICONS.text;
      sub = f.text.length + " ký tự · " + fmtDate(f.date);
      actions = actionBtn("copy", "Copy chữ", ICONS.copy);
    } else if (f.kind === "image") {
      icon = ICONS.image;
      actions = actionBtn("copy", "Copy ảnh (giữ nguyên chất lượng)", ICONS.copy) + actions;
    }
    actions += actionBtn("del", "Xoá", ICONS.trash);
    row.innerHTML = `
      <div class="file-ic">${icon}</div>
      <div class="file-info">
        <div class="file-name${f.kind === "text" ? " clamp" : ""}" title="${escapeHtml((f.text || f.name).slice(0, 600))}">${escapeHtml(f.name)}</div>
        <div class="file-sub">${escapeHtml(sub)}</div>
      </div>
      <div class="file-actions">${actions}</div>`;
    const dl = row.querySelector(".dl");
    if (dl) dl.addEventListener("click", () => downloadFile(f));
    const cp = row.querySelector(".copy");
    if (cp) cp.addEventListener("click", () => (f.kind === "link" ? copyLink(f) : f.kind === "text" ? copyNote(f) : copyImage(f, cp)));
    row.querySelector(".del").addEventListener("click", () => deleteFile(f, row));
    if (f.kind === "image") {
      const ic = row.querySelector(".file-ic");
      thumbUrl(f.id).then((url) => {
        if (url && ic.isConnected) ic.innerHTML = `<img alt="" src="${url}">`;
      });
    }
    box.appendChild(row);
  }
}

// ---- copy -----------------------------------------------------------------
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return; } catch (e) { /* fall through */ }
  const ta = document.createElement("textarea");
  ta.value = text; ta.style.cssText = "position:fixed;opacity:0";
  document.body.appendChild(ta); ta.select();
  const ok = document.execCommand("copy");
  ta.remove();
  if (!ok) throw new Error("copy failed");
}

async function copyNote(f) {
  try { await copyText(f.text); toast("Đã copy chữ ✓"); }
  catch (e) { toast("Không copy được chữ", true); }
}

async function copyLink(f) {
  try { await copyText(f.url); toast("Đã copy link ✓"); }
  catch (e) { toast("Không copy được link", true); }
}

// The clipboard only takes PNG. A PNG goes through byte-for-byte; any other
// format is decoded at its full size and re-saved as lossless PNG, so the
// pixels stay identical.
async function toPngBlob(blob) {
  if (blob.type === "image/png") return blob;
  const bmp = await createImageBitmap(blob);
  try {
    const c = new OffscreenCanvas(bmp.width, bmp.height);
    c.getContext("2d").drawImage(bmp, 0, 0);
    return await c.convertToBlob({ type: "image/png" });
  } finally { bmp.close(); }
}

async function copyImage(f, btn) {
  btn.disabled = true;
  toast("Đang lấy ảnh gốc…");
  let serverError = null;
  try {
    const blobPromise = (async () => {
      const r = await fetch("/api/image?id=" + f.id, { headers: { "x-kartdrop": "1" } });
      if (!r.ok) {
        let msg = "Lỗi " + r.status;
        try { msg = (await r.json()).error || msg; } catch (e) { /* keep default */ }
        serverError = msg;
        throw new Error(msg);
      }
      return toPngBlob(await r.blob());
    })();
    await navigator.clipboard.write([new ClipboardItem({ "image/png": blobPromise })]);
    toast("Đã copy ảnh ✓ (giữ nguyên chất lượng)");
  } catch (e) {
    if (serverError) { toast(serverError, true); }
    else {
      // The web view refused: let the app put the image on the clipboard itself.
      try {
        await api("/api/copy_image", { method: "POST", body: { id: f.id } });
        toast("Đã copy ảnh ✓ (giữ nguyên chất lượng)");
      } catch (e2) { toast(e2.message, true); }
    }
  } finally { btn.disabled = false; }
}

// ---- links ----------------------------------------------------------------
function parseLinks(text) {
  const lines = String(text || "").split(/\r?\n/).map((l) => l.trim())
    .filter((l) => l && !l.startsWith("#"));
  if (!lines.length || lines.length > 20) return null;
  const out = [];
  for (let l of lines) {
    if (/^www\./i.test(l)) l = "https://" + l;
    if (l.length > 2048 || !/^https?:\/\/[^\s<>"]+$/i.test(l)) return null;
    out.push(l);
  }
  return out;
}

const MAX_TEXT = 4096;
async function sendText(text) {
  text = text.trim();
  if (!text) return;
  if (text.length > MAX_TEXT) {
    toast(`Đoạn chữ dài quá ${MAX_TEXT} ký tự (giới hạn của Telegram)`, true);
    return;
  }
  try {
    await api("/api/send_text", { method: "POST", body: { text } });
    toast("Đã gửi chữ ✓");
    loadFiles();
  } catch (e) { toast("Gửi chữ lỗi: " + e.message, true); }
}

// Pasted/dropped text: links (one per line) are sent as links, anything
// else is sent as a piece of text.
function sendPasted(text) {
  if (parseLinks(text)) sendLinks(text);
  else sendText(String(text || ""));
}

async function sendLinks(text) {
  const urls = parseLinks(text);
  if (!urls) { toast("Chỉ dán được ảnh, file hoặc link (http/https)", true); return; }
  try {
    await api("/api/send_link", { method: "POST", body: { urls } });
    toast(urls.length > 1 ? `Đã gửi ${urls.length} link ✓` : "Đã gửi link ✓");
    loadFiles();
  } catch (e) { toast("Gửi link lỗi: " + e.message, true); }
}

async function downloadFile(f) {
  const lid = "L" + (++localSeq);
  transfers[lid] = { name: f.name, kind: "download", pct: 0, status: "running", meta: "Bắt đầu…", jobId: null };
  renderTransfers();
  ensurePolling();
  try {
    const r = await api("/api/download", { method: "POST", body: { id: f.id, name: f.name } });
    transfers[lid].jobId = r.job_id;
  } catch (e) {
    transfers[lid].status = "error";
    transfers[lid].meta = "Lỗi: " + e.message;
    scheduleRemove(lid, 8000);
    renderTransfers();
  }
}

async function deleteFile(f, row) {
  if (!confirm(`Xoá "${f.name}" khỏi Saved Messages?`)) return;
  try {
    await api("/api/delete", { method: "POST", body: { id: f.id } });
    row.remove();
    toast("Đã xoá");
  } catch (e) { toast("Xoá lỗi: " + e.message, true); }
}

// ---- dropzone / paste / pick -------------------------------------------
const dz = $("#dropzone");
dz.addEventListener("click", (e) => {
  if (e.target.id === "btn-pick") return;
  $("#file-input").click();
});
$("#btn-pick").addEventListener("click", (e) => { e.stopPropagation(); $("#file-input").click(); });
$("#file-input").addEventListener("change", (e) => { uploadFiles(e.target.files); e.target.value = ""; });

// Accept drops anywhere in the window (and never let the window navigate
// to a dropped file). Counter avoids flicker when crossing child elements.
let dragDepth = 0;
const hasFiles = (e) => e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files");
document.addEventListener("dragenter", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault(); dragDepth++; dz.classList.add("drag");
});
document.addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
document.addEventListener("dragleave", () => {
  dragDepth = Math.max(0, dragDepth - 1);
  if (!dragDepth) dz.classList.remove("drag");
});
document.addEventListener("drop", (e) => {
  e.preventDefault(); dragDepth = 0; dz.classList.remove("drag");
  if ($("#view-main").classList.contains("hidden")) return;
  const dt = e.dataTransfer;
  if (!dt) return;
  if (dt.files.length) uploadFiles(dt.files);
  else sendPasted(dt.getData("text/uri-list") || dt.getData("text/plain"));
});

// paste screenshots anywhere on the main view
document.addEventListener("paste", (e) => {
  if ($("#view-main").classList.contains("hidden")) return;
  const items = e.clipboardData && e.clipboardData.items;
  if (!items) return;
  const files = [];
  for (const it of items) {
    if (it.kind === "file") {
      const f = it.getAsFile();
      if (!f) continue;
      // clipboard images usually arrive as a generic "image.png" — give
      // them a timestamped name so they don't all collide.
      if (!f.name || /^image\.(png|jpe?g|webp|gif)$/i.test(f.name)) {
        const ext = (f.type && f.type.split("/")[1]) || "png";
        const ts = new Date().toISOString().replace(/[-:T]/g, "").slice(0, 14);
        files.push(new File([f], `screenshot-${ts}.${ext}`, { type: f.type }));
      } else {
        files.push(f);
      }
    }
  }
  if (files.length) { e.preventDefault(); uploadFiles(files); toast("Đang gửi ảnh dán…"); return; }
  const text = e.clipboardData.getData("text/plain");
  if (text && text.trim()) { e.preventDefault(); sendPasted(text); }
});

// ---- footer actions -----------------------------------------------------
$("#btn-refresh").addEventListener("click", loadFiles);

// Theme: "auto" follows the system; "light"/"dark" override it. The server
// remembers the choice and also stamps it on the page so it loads in the
// right colors with no flash.
function applyTheme(theme) {
  if (theme === "light" || theme === "dark") document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
  for (const b of document.querySelectorAll("#theme-seg button")) {
    b.setAttribute("aria-checked", String(b.dataset.theme === theme));
  }
}
for (const b of document.querySelectorAll("#theme-seg button")) {
  b.addEventListener("click", async () => {
    const theme = b.dataset.theme;
    applyTheme(theme);
    try { await api("/api/settings", { method: "POST", body: { theme } }); }
    catch (e) { toast("Không lưu được lựa chọn giao diện", true); }
  });
}
$("#autostart").addEventListener("change", async (e) => {
  const want = e.target.checked;
  try {
    const r = await api("/api/autostart", { method: "POST", body: { enabled: want } });
    e.target.checked = r.enabled;
    toast(r.enabled ? "kart drop sẽ tự mở khi bật máy" : "Đã tắt tự mở khi bật máy");
  } catch (err) {
    e.target.checked = !want;
    toast(err.message, true);
  }
});
$("#btn-open-dir").addEventListener("click", () => api("/api/open_folder", { method: "POST" }).catch((e) => toast(e.message, true)));
$("#btn-change-dir").addEventListener("click", async () => {
  let d;
  if (window.pywebview && window.pywebview.api) {
    d = await window.pywebview.api.pick_folder();     // native folder picker
  } else {
    d = prompt("Nhập đường dẫn thư mục tải về:", $("#dl-dir").textContent);
  }
  if (!d) return;
  try {
    const r = await api("/api/settings", { method: "POST", body: { download_dir: d } });
    $("#dl-dir").textContent = r.download_dir;
    toast("Đã đổi thư mục tải về");
  } catch (e) { toast(e.message, true); }
});
$("#btn-logout").addEventListener("click", async () => {
  if (!confirm("Đăng xuất tài khoản khỏi app này?")) return;
  try { await api("/api/logout", { method: "POST" }); } catch (e) {}
  refreshStatus();
});

// ---- init ---------------------------------------------------------------
if (navigator.platform && /Mac/i.test(navigator.platform)) {
  const pk = $("#paste-key"); if (pk) pk.textContent = "⌘";
}
refreshStatus();
setInterval(() => {               // while on setup/login, poll status to advance
  if (!$("#view-main").classList.contains("hidden")) return; // don't disturb main
  refreshStatus();
}, 4000);
setInterval(() => {               // while on main, keep the file list fresh
  if ($("#view-main").classList.contains("hidden")) return;
  const busy = Object.values(transfers).some((t) => t.status === "running");
  if (busy) return;               // don't fight active transfers
  loadFiles();
}, 9000);
