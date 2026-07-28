const API = "/api";
let TOKEN = localStorage.getItem("md_token") || null;
let REFRESH_TOKEN = localStorage.getItem("md_refresh_token") || null;
let CURRENT_USER = null;
let CURRENT_FOLDER = null; // null = root
let CURRENT_VIEW = "drive";
let SEARCH_MODE = false;

// Feature state: sort, view mode, selection, tags, presence
let SORT_BY = localStorage.getItem("md_sort_by") || "name";
let SORT_ORDER = localStorage.getItem("md_sort_order") || "asc";
let VIEW_MODE = localStorage.getItem("md_view_mode") || "grid";
let SELECTED_IDS = new Set();
let ALL_TAGS = [];
let ACTIVE_TAG_FILTER = null;
let LAST_ITEMS = []; // items currently rendered in the drive view, for selection lookups
let FOCUSED_CARD_INDEX = -1; // keyboard-navigation cursor into LAST_ITEMS
let presenceSocket = null;

// ---------------- Utilities ----------------

function fmtBytes(bytes) {
  if (bytes === 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.floor(Math.log(bytes) / Math.log(1024));
  return `${(bytes / Math.pow(1024, i)).toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

function fmtDate(iso) {
  const d = new Date(iso);
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

function iconFor(node) {
  if (node.type === "folder") return "▸";
  const mime = node.mime_type || "";
  if (mime.startsWith("image/")) return "◧";
  if (mime === "application/pdf") return "▤";
  if (mime.startsWith("text/")) return "▥";
  if (mime.startsWith("video/")) return "▶";
  if (mime.startsWith("audio/")) return "♪";
  return "▦";
}

function showToast(msg, isError = false) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.classList.toggle("error", isError);
  t.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => t.classList.add("hidden"), 3200);
}

let refreshInFlight = null;

async function tryRefreshToken() {
  // If a refresh is already in progress, piggyback on it instead of starting a
  // second one -- rotating the same refresh token twice concurrently would make
  // the second call look like token reuse and trigger a full logout by design.
  if (refreshInFlight) return refreshInFlight;
  if (!REFRESH_TOKEN) return false;

  refreshInFlight = (async () => {
    try {
      const res = await fetch(`${API}/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: REFRESH_TOKEN }),
      });
      if (!res.ok) return false;
      const data = await res.json();
      TOKEN = data.access_token;
      REFRESH_TOKEN = data.refresh_token;
      localStorage.setItem("md_token", TOKEN);
      localStorage.setItem("md_refresh_token", REFRESH_TOKEN);
      return true;
    } catch (_) {
      return false;
    } finally {
      refreshInFlight = null;
    }
  })();
  return refreshInFlight;
}

async function api(path, opts = {}, isRetry = false) {
  const headers = opts.headers || {};
  const hadToken = !!TOKEN;
  if (TOKEN) headers["Authorization"] = `Bearer ${TOKEN}`;
  if (opts.body && !(opts.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
  }
  const res = await fetch(API + path, { ...opts, headers });

  if (res.status === 401 && hadToken) {
    if (!isRetry && (await tryRefreshToken())) {
      return api(path, opts, true); // retry exactly once with the new access token
    }
    logout();
    throw new Error("Session expired");
  }

  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail || "Request failed");
    throw new Error(detail);
  }
  return data;
}

// ---------------- Auth ----------------

function switchAuthTab(tab) {
  document.querySelectorAll(".auth-tab").forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
  document.getElementById("login-form").classList.toggle("hidden", tab !== "login");
  document.getElementById("register-form").classList.toggle("hidden", tab !== "register");
  document.getElementById("auth-error").classList.add("hidden");
}

document.querySelectorAll(".auth-tab").forEach(b => b.addEventListener("click", () => switchAuthTab(b.dataset.tab)));

function authError(msg) {
  const el = document.getElementById("auth-error");
  el.textContent = msg;
  el.classList.remove("hidden");
}

document.getElementById("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const data = await api("/auth/login", {
      method: "POST",
      body: JSON.stringify({
        username: document.getElementById("login-username").value,
        password: document.getElementById("login-password").value,
      }),
    });
    onAuthed(data);
  } catch (err) {
    authError(err.message);
  }
});

document.getElementById("register-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const data = await api("/auth/register", {
      method: "POST",
      body: JSON.stringify({
        email: document.getElementById("reg-email").value,
        username: document.getElementById("reg-username").value,
        password: document.getElementById("reg-password").value,
      }),
    });
    onAuthed(data);
  } catch (err) {
    authError(err.message);
  }
});

document.getElementById("forgot-password-link").addEventListener("click", () => {
  openModal(`
    <h3>Reset password</h3>
    <p class="hint">Enter your account email. We'll generate a reset link (since this demo has no email provider wired up, the token is shown directly below).</p>
    <label>Email<input type="email" id="forgot-email" autofocus></label>
    <div class="modal-actions">
      <button class="btn-outline" id="modal-cancel">Cancel</button>
      <button class="btn-primary" id="forgot-submit">Send reset link</button>
    </div>
    <div id="forgot-result"></div>
  `);
  document.getElementById("modal-cancel").addEventListener("click", closeModal);
  document.getElementById("forgot-submit").addEventListener("click", async () => {
    const email = document.getElementById("forgot-email").value.trim();
    if (!email) return;
    try {
      const resp = await api("/auth/forgot-password", {
        method: "POST",
        body: JSON.stringify({ email }),
      });
      const resultBox = document.getElementById("forgot-result");
      if (resp.reset_token) {
        resultBox.innerHTML = `
          <p class="hint">${escapeHtml(resp.message)}</p>
          <label>Reset token (dev mode)<input type="text" id="forgot-token-display" value="${escapeHtml(resp.reset_token)}" readonly></label>
          <button class="btn-primary full" id="proceed-to-reset">Continue to reset password</button>
        `;
        document.getElementById("proceed-to-reset").addEventListener("click", () => openResetPasswordModal(resp.reset_token));
      } else {
        resultBox.innerHTML = `<p class="hint">${escapeHtml(resp.message)}</p>`;
      }
    } catch (err) {
      showToast(err.message, true);
    }
  });
});

function openResetPasswordModal(prefilledToken = "") {
  openModal(`
    <h3>Set a new password</h3>
    <label>Reset token<input type="text" id="reset-token-input" value="${escapeHtml(prefilledToken)}"></label>
    <label>New password<input type="password" id="reset-new-password" minlength="8" autocomplete="new-password"></label>
    <div class="modal-actions">
      <button class="btn-outline" id="modal-cancel">Cancel</button>
      <button class="btn-primary" id="reset-submit">Reset password</button>
    </div>
  `);
  document.getElementById("modal-cancel").addEventListener("click", closeModal);
  document.getElementById("reset-submit").addEventListener("click", async () => {
    const token = document.getElementById("reset-token-input").value.trim();
    const new_password = document.getElementById("reset-new-password").value;
    if (!token || new_password.length < 8) {
      showToast("Enter the token and a password of at least 8 characters", true);
      return;
    }
    try {
      await api("/auth/reset-password", {
        method: "POST",
        body: JSON.stringify({ token, new_password }),
      });
      closeModal();
      showToast("Password reset. You can log in now.");
      switchAuthTab("login");
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

function onAuthed(data) {
  TOKEN = data.access_token;
  REFRESH_TOKEN = data.refresh_token;
  CURRENT_USER = data.user;
  localStorage.setItem("md_token", TOKEN);
  localStorage.setItem("md_refresh_token", REFRESH_TOKEN);
  showApp();
}

function logout() {
  // Best-effort server-side revocation -- fire and forget, since the user is
  // leaving either way and we don't want a network hiccup to block logout.
  if (REFRESH_TOKEN) {
    fetch(`${API}/auth/logout`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: REFRESH_TOKEN }),
    }).catch(() => {});
  }
  TOKEN = null;
  REFRESH_TOKEN = null;
  CURRENT_USER = null;
  localStorage.removeItem("md_token");
  localStorage.removeItem("md_refresh_token");
  closePresenceSocket();
  document.getElementById("app-screen").classList.add("hidden");
  document.getElementById("auth-screen").classList.remove("hidden");
}

document.getElementById("logout-btn").addEventListener("click", logout);

async function showApp() {
  document.getElementById("auth-screen").classList.add("hidden");
  document.getElementById("app-screen").classList.remove("hidden");
  document.getElementById("user-name").textContent = CURRENT_USER.username;
  document.getElementById("user-role").textContent = CURRENT_USER.role === "admin" ? "Admin" : "Member";
  document.getElementById("user-avatar").textContent = CURRENT_USER.username.charAt(0).toUpperCase();
  initSortAndViewControls();
  await refreshUsage();
  await loadTags();
  await loadFolder(null);
}

// ---------------- Navigation ----------------

document.querySelectorAll(".side-nav-item").forEach(btn => {
  btn.addEventListener("click", () => switchView(btn.dataset.view));
});

function switchView(view) {
  CURRENT_VIEW = view;
  clearSelection();
  document.querySelectorAll(".side-nav-item").forEach(b => b.classList.toggle("active", b.dataset.view === view));
  document.getElementById("view-drive").classList.toggle("hidden", view !== "drive");
  document.getElementById("view-trash").classList.toggle("hidden", view !== "trash");
  document.getElementById("view-activity").classList.toggle("hidden", view !== "activity");
  document.getElementById("bulk-bar").classList.toggle("hidden", true);
  if (view === "drive") {
    loadFolder(CURRENT_FOLDER);
  } else {
    closePresenceSocket();
  }
  if (view === "trash") loadTrash();
  if (view === "activity") loadActivity();
}

async function refreshUsage() {
  const usage = await api("/files/usage");
  document.getElementById("quota-used").textContent = fmtBytes(usage.used_bytes);
  document.getElementById("quota-total").textContent = fmtBytes(usage.quota_bytes);
  const fill = document.getElementById("quota-fill");
  fill.style.width = Math.min(100, usage.percent_used) + "%";
  fill.classList.toggle("quota-warn", usage.percent_used >= 90);
}

// ---------------- Folder browsing ----------------

async function loadFolder(parentId, opts = {}) {
  SEARCH_MODE = false;
  ACTIVE_TAG_FILTER = null;
  if (!opts.isPollRefresh) pendingThumbRetries = 0;
  FOCUSED_CARD_INDEX = -1;
  renderTagFilterList();
  CURRENT_FOLDER = parentId;
  clearSelection();
  const qs = buildFolderQuery(parentId);
  const data = await api(`/files${qs}`);
  LAST_ITEMS = data.items;
  renderBreadcrumbs(data.breadcrumbs);
  renderGrid(data.items);
  connectPresence(parentId);
}

function buildFolderQuery(parentId) {
  const params = new URLSearchParams();
  if (parentId) params.set("parent_id", parentId);
  params.set("sort_by", SORT_BY);
  params.set("order", SORT_ORDER);
  return `?${params.toString()}`;
}

function initSortAndViewControls() {
  const sortSelect = document.getElementById("sort-select");
  const orderBtn = document.getElementById("sort-order-btn");
  sortSelect.value = SORT_BY;
  orderBtn.textContent = SORT_ORDER === "asc" ? "↑" : "↓";
  orderBtn.classList.toggle("desc", SORT_ORDER === "desc");
  applyViewModeButtons();

  sortSelect.addEventListener("change", () => {
    SORT_BY = sortSelect.value;
    localStorage.setItem("md_sort_by", SORT_BY);
    if (!SEARCH_MODE) loadFolder(CURRENT_FOLDER);
  });

  orderBtn.addEventListener("click", () => {
    SORT_ORDER = SORT_ORDER === "asc" ? "desc" : "asc";
    localStorage.setItem("md_sort_order", SORT_ORDER);
    orderBtn.textContent = SORT_ORDER === "asc" ? "↑" : "↓";
    orderBtn.classList.toggle("desc", SORT_ORDER === "desc");
    if (!SEARCH_MODE) loadFolder(CURRENT_FOLDER);
  });

  document.getElementById("view-grid-btn").addEventListener("click", () => setViewMode("grid"));
  document.getElementById("view-list-btn").addEventListener("click", () => setViewMode("list"));
  document.getElementById("shortcuts-help-btn").addEventListener("click", openShortcutsHelpModal);
}

function setViewMode(mode) {
  VIEW_MODE = mode;
  localStorage.setItem("md_view_mode", mode);
  applyViewModeButtons();
  document.getElementById("file-grid").classList.toggle("list-view", mode === "list");
  document.getElementById("trash-list").classList.toggle("list-view", mode === "list");
}

function applyViewModeButtons() {
  document.getElementById("view-grid-btn").classList.toggle("active", VIEW_MODE === "grid");
  document.getElementById("view-list-btn").classList.toggle("active", VIEW_MODE === "list");
  document.getElementById("file-grid").classList.toggle("list-view", VIEW_MODE === "list");
  document.getElementById("trash-list").classList.toggle("list-view", VIEW_MODE === "list");
}

function renderBreadcrumbs(crumbs) {
  const el = document.getElementById("breadcrumbs");
  el.innerHTML = "";
  const rootBtn = document.createElement("button");
  rootBtn.textContent = "My Drive";
  rootBtn.addEventListener("click", () => loadFolder(null));
  el.appendChild(rootBtn);
  crumbs.forEach((c, idx) => {
    const sep = document.createElement("span");
    sep.className = "sep";
    sep.textContent = "/";
    el.appendChild(sep);
    if (idx === crumbs.length - 1) {
      const span = document.createElement("span");
      span.className = "current";
      span.textContent = c.name;
      el.appendChild(span);
    } else {
      const btn = document.createElement("button");
      btn.textContent = c.name;
      btn.addEventListener("click", () => loadFolder(c.id));
      el.appendChild(btn);
    }
  });
}

function renderGrid(items) {
  const grid = document.getElementById("file-grid");
  const empty = document.getElementById("empty-state");
  grid.innerHTML = "";
  grid.classList.toggle("list-view", VIEW_MODE === "list");
  empty.classList.toggle("hidden", items.length > 0 || SEARCH_MODE);
  items.forEach(node => grid.appendChild(buildCard(node)));
  schedulePendingThumbnailRefresh(items);
}

const thumbnailCache = new Map(); // node_id -> blob URL, so re-renders don't re-fetch

async function loadThumbnailInto(iconEl, nodeId) {
  try {
    let url = thumbnailCache.get(nodeId);
    if (!url) {
      const res = await fetch(`${API}/files/${nodeId}/thumbnail`, {
        headers: { Authorization: `Bearer ${TOKEN}` },
      });
      if (!res.ok) return; // fall back to the icon glyph already in place
      const blob = await res.blob();
      url = URL.createObjectURL(blob);
      thumbnailCache.set(nodeId, url);
    }
    iconEl.innerHTML = `<img src="${url}" alt="" class="thumb-img">`;
    iconEl.classList.add("has-thumb");
  } catch (_) {
    // network hiccup: leave the generic icon in place, not worth surfacing a toast for
  }
}

let pendingThumbTimer = null;
let pendingThumbRetries = 0;
const MAX_PENDING_THUMB_RETRIES = 6; // ~15s of polling before giving up quietly

function schedulePendingThumbnailRefresh(items) {
  clearTimeout(pendingThumbTimer);
  const stillWorking = items.some(i =>
    i.type === "file" && (
      i.thumbnail_status === "pending" || i.thumbnail_status === "processing" ||
      i.scan_status === "pending" || i.scan_status === "scanning"
    )
  );
  if (!stillWorking || pendingThumbRetries >= MAX_PENDING_THUMB_RETRIES) {
    pendingThumbRetries = 0;
    return;
  }
  pendingThumbRetries++;
  // One-shot re-fetch: the background worker is usually done well within a couple
  // seconds for typical image/PDF sizes, so a short bounded poll (rather than
  // indefinite polling) is enough to swap in real thumbnails/scan verdicts without
  // hammering the API.
  pendingThumbTimer = setTimeout(() => {
    if (!SEARCH_MODE && CURRENT_VIEW === "drive") loadFolder(CURRENT_FOLDER, { isPollRefresh: true });
  }, 2500);
}

function buildCard(node, opts = {}) {
  const card = document.createElement("div");
  const infected = node.scan_status === "infected";
  card.className = "file-card" + (node.type === "folder" ? " folder" : "") + (infected ? " infected" : "");
  card.dataset.id = node.id;
  const tagChips = (node.tags || [])
    .map(t => `<span class="tag-chip" style="background:${escapeHtml(t.color)}" title="${escapeHtml(t.name)}">${escapeHtml(t.name)}</span>`)
    .join("");
  const scanBadge = infected
    ? `<span class="scan-badge scan-infected" title="${escapeHtml(node.scan_detail || 'Flagged as unsafe')}">⚠ Unsafe</span>`
    : (node.scan_status === "pending" || node.scan_status === "scanning")
      ? `<span class="scan-badge scan-pending" title="Malware scan in progress">Scanning…</span>`
      : "";
  card.innerHTML = `
    ${opts.trashed ? "" : `<input type="checkbox" class="select-box" title="Select">`}
    <div class="icon">${iconFor(node)}</div>
    <div class="name">${escapeHtml(node.name)}</div>
    <div class="meta">${node.type === "folder" ? "Folder" : fmtBytes(node.size_bytes)} · ${fmtDate(node.updated_at)}</div>
    ${scanBadge}
    ${tagChips ? `<div class="tag-chips">${tagChips}</div>` : ""}
    <button class="menu-btn">⋯</button>
  `;
  if (node.type === "file" && node.thumbnail_status === "ready") {
    loadThumbnailInto(card.querySelector(".icon"), node.id);
  } else if (node.type === "file" && (node.thumbnail_status === "pending" || node.thumbnail_status === "processing")) {
    card.querySelector(".icon").classList.add("thumb-generating");
  }
  if (!opts.trashed) {
    const checkbox = card.querySelector(".select-box");
    checkbox.addEventListener("click", (e) => {
      e.stopPropagation();
      toggleSelection(node.id, checkbox.checked);
    });
  }
  card.addEventListener("click", (e) => {
    if (e.target.classList.contains("menu-btn") || e.target.classList.contains("select-box")) return;
    if (opts.trashed) return;
    if (SELECTED_IDS.size > 0) {
      // while items are selected, clicking a card toggles its selection instead of navigating
      const checkbox = card.querySelector(".select-box");
      checkbox.checked = !checkbox.checked;
      toggleSelection(node.id, checkbox.checked);
      return;
    }
    if (node.type === "folder") {
      loadFolder(node.id);
    } else if (infected) {
      showToast(`This file was flagged as unsafe (${node.scan_detail || "malware scan"}) and can't be previewed.`, true);
    } else {
      openPreviewModal(node);
    }
  });
  card.querySelector(".menu-btn").addEventListener("click", (e) => {
    e.stopPropagation();
    if (opts.trashed) openTrashMenu(node, e.currentTarget);
    else openContextMenu(node, e.currentTarget);
  });
  return card;
}

function escapeHtml(s) {
  const div = document.createElement("div");
  div.textContent = s;
  return div.innerHTML;
}

// ---------------- Selection & bulk actions ----------------

function toggleSelection(nodeId, selected) {
  if (selected) SELECTED_IDS.add(nodeId);
  else SELECTED_IDS.delete(nodeId);
  const card = document.querySelector(`.file-card[data-id="${nodeId}"]`);
  if (card) {
    card.classList.toggle("selected", selected);
    const checkbox = card.querySelector(".select-box");
    if (checkbox) checkbox.checked = selected;
  }
  updateBulkBar();
}

function clearSelection() {
  SELECTED_IDS.clear();
  document.querySelectorAll(".file-card.selected").forEach(c => {
    c.classList.remove("selected");
    const checkbox = c.querySelector(".select-box");
    if (checkbox) checkbox.checked = false;
  });
  updateBulkBar();
}

function updateBulkBar() {
  const bar = document.getElementById("bulk-bar");
  const count = SELECTED_IDS.size;
  bar.classList.toggle("hidden", count === 0);
  document.getElementById("bulk-count").textContent = `${count} selected`;
}

document.getElementById("bulk-clear-btn").addEventListener("click", clearSelection);

document.getElementById("bulk-trash-btn").addEventListener("click", async () => {
  const ids = Array.from(SELECTED_IDS);
  if (ids.length === 0) return;
  try {
    await api("/files/bulk/trash", { method: "POST", body: JSON.stringify({ node_ids: ids }) });
    showToast(`${ids.length} item(s) moved to trash`);
    clearSelection();
    loadFolder(CURRENT_FOLDER);
    refreshUsage();
  } catch (err) {
    showToast(err.message, true);
  }
});

document.getElementById("bulk-move-btn").addEventListener("click", async () => {
  const ids = Array.from(SELECTED_IDS);
  if (ids.length === 0) return;
  const folders = await collectAllFolders();
  const options = [`<option value="">My Drive (root)</option>`]
    .concat(folders.filter(f => !ids.includes(f.id)).map(f => `<option value="${f.id}">${escapeHtml(f.path)}</option>`));
  openModal(`
    <h3>Move ${ids.length} item(s)</h3>
    <label>Destination<select id="modal-bulk-move-select">${options.join("")}</select></label>
    <div class="modal-actions">
      <button class="btn-outline" id="modal-cancel">Cancel</button>
      <button class="btn-primary" id="modal-bulk-move-confirm">Move</button>
    </div>
  `);
  document.getElementById("modal-cancel").addEventListener("click", closeModal);
  document.getElementById("modal-bulk-move-confirm").addEventListener("click", async () => {
    const val = document.getElementById("modal-bulk-move-select").value || null;
    try {
      await api("/files/bulk/move", {
        method: "POST",
        body: JSON.stringify({ node_ids: ids, new_parent_id: val }),
      });
      closeModal();
      showToast(`${ids.length} item(s) moved`);
      clearSelection();
      loadFolder(CURRENT_FOLDER);
    } catch (err) {
      showToast(err.message, true);
    }
  });
});

// ---------------- Search ----------------

let searchTimer = null;
document.getElementById("search-input").addEventListener("input", (e) => {
  clearTimeout(searchTimer);
  const q = e.target.value.trim();
  if (!q) {
    SEARCH_MODE = false;
    loadFolder(CURRENT_FOLDER);
    return;
  }
  searchTimer = setTimeout(async () => {
    SEARCH_MODE = true;
    ACTIVE_TAG_FILTER = null;
    clearSelection();
    closePresenceSocket();

    // Switch to the drive pane without calling switchView(), since that would
    // immediately call loadFolder() and race with (and clobber) these search results.
    CURRENT_VIEW = "drive";
    document.querySelectorAll(".side-nav-item").forEach(b => b.classList.toggle("active", b.dataset.view === "drive"));
    document.getElementById("view-drive").classList.remove("hidden");
    document.getElementById("view-trash").classList.add("hidden");
    document.getElementById("view-activity").classList.add("hidden");

    const results = await api(`/files/search?q=${encodeURIComponent(q)}`);
    LAST_ITEMS = results;
    renderTagFilterList();
    document.getElementById("breadcrumbs").innerHTML = `<span class="current">Search results for "${escapeHtml(q)}"</span>`;
    renderGrid(results);
  }, 300);
});

// ---------------- New folder ----------------

document.getElementById("new-folder-btn").addEventListener("click", () => {
  openModal(`
    <h3>New folder</h3>
    <label>Folder name<input type="text" id="modal-folder-name" autofocus></label>
    <div class="modal-actions">
      <button class="btn-outline" id="modal-cancel">Cancel</button>
      <button class="btn-primary" id="modal-create">Create</button>
    </div>
  `);
  document.getElementById("modal-cancel").addEventListener("click", closeModal);
  document.getElementById("modal-create").addEventListener("click", async () => {
    const name = document.getElementById("modal-folder-name").value.trim();
    if (!name) return;
    try {
      await api("/files/folders", {
        method: "POST",
        body: JSON.stringify({ name, parent_id: CURRENT_FOLDER }),
      });
      closeModal();
      loadFolder(CURRENT_FOLDER);
      showToast("Folder created");
    } catch (err) {
      showToast(err.message, true);
    }
  });
});

// ---------------- Upload ----------------

document.getElementById("file-input").addEventListener("change", (e) => {
  uploadFiles(e.target.files);
  e.target.value = "";
});

const dropZone = document.getElementById("drop-zone");
let dragCounter = 0;
document.addEventListener("dragenter", (e) => {
  if (document.getElementById("app-screen").classList.contains("hidden")) return;
  dragCounter++;
  dropZone.classList.remove("hidden");
});
document.addEventListener("dragleave", () => {
  dragCounter--;
  if (dragCounter <= 0) { dragCounter = 0; dropZone.classList.add("hidden"); }
});
document.addEventListener("dragover", (e) => e.preventDefault());
document.addEventListener("drop", (e) => {
  e.preventDefault();
  dragCounter = 0;
  dropZone.classList.add("hidden");
  if (document.getElementById("app-screen").classList.contains("hidden")) return;
  if (e.dataTransfer.files.length) uploadFiles(e.dataTransfer.files);
});

function uploadFiles(fileList) {
  Array.from(fileList).forEach(file => uploadOne(file));
}

async function uploadOne(file, retryItem = null) {
  const container = document.getElementById("upload-progress-list");
  const item = retryItem || document.createElement("div");
  if (!retryItem) {
    item.className = "upload-progress-item";
    item.innerHTML = `
      <div class="name">${escapeHtml(file.name)}</div>
      <div class="bar"><div class="fill"></div></div>
      <div class="upload-actions">
        <button class="cancel-btn" title="Cancel">✕</button>
      </div>
    `;
    container.appendChild(item);
  }
  item.classList.remove("error", "done");
  const fill = item.querySelector(".fill");
  const cancelBtn = item.querySelector(".cancel-btn");

  let uploadId = null;
  let aborted = false;
  if (cancelBtn) {
    cancelBtn.onclick = async () => {
      aborted = true;
      if (uploadId) {
        try { await api(`/files/upload/${uploadId}`, { method: "DELETE" }); } catch (_) { /* best effort */ }
      }
      item.remove();
    };
  }

  try {
    // 1. Init (or resume, if a matching in-progress session already exists server-side)
    const initResp = await api("/files/upload/init", {
      method: "POST",
      body: JSON.stringify({
        filename: file.name,
        total_size: file.size,
        parent_id: CURRENT_FOLDER || null,
        content_type: file.type || null,
      }),
    });
    uploadId = initResp.upload_id;
    const { chunk_size, total_chunks } = initResp;
    const alreadyReceived = new Set(initResp.received_chunks);

    if (alreadyReceived.size > 0) {
      fill.style.width = `${Math.round((alreadyReceived.size / total_chunks) * 100)}%`;
    }

    // 2. Upload whatever chunks are still missing (this is what makes it resumable:
    // re-running uploadOne with the same file/size/folder just picks up where it left off)
    for (let i = 0; i < total_chunks; i++) {
      if (aborted) return;
      if (alreadyReceived.has(i)) continue;

      const start = i * chunk_size;
      const end = Math.min(start + chunk_size, file.size);
      const blob = file.slice(start, end);

      const ack = await uploadChunkWithRetry(uploadId, i, blob);
      fill.style.width = `${ack.progress_percent}%`;
    }
    if (aborted) return;

    // 3. Assemble server-side, dedup, create the Node
    await api(`/files/upload/${uploadId}/complete`, { method: "POST" });

    item.classList.add("done");
    fill.style.width = "100%";
    if (!SEARCH_MODE) loadFolder(CURRENT_FOLDER);
    refreshUsage();
    setTimeout(() => item.remove(), 3000);
  } catch (err) {
    if (aborted) return;
    item.classList.add("error");
    item.querySelector(".name").textContent = `${file.name} — ${err.message}`;
    if (!item.querySelector(".retry-btn")) {
      const retryBtn = document.createElement("button");
      retryBtn.className = "retry-btn";
      retryBtn.textContent = "Retry";
      retryBtn.addEventListener("click", () => uploadOne(file, item));
      item.querySelector(".upload-actions").prepend(retryBtn);
    }
  }
}

async function uploadChunkWithRetry(uploadId, chunkIndex, blob, attempt = 1) {
  const MAX_ATTEMPTS = 3;
  try {
    const res = await fetch(`${API}/files/upload/${uploadId}/chunk/${chunkIndex}`, {
      method: "PUT",
      headers: {
        Authorization: `Bearer ${TOKEN}`,
        "Content-Type": "application/octet-stream",
      },
      body: blob,
    });
    if (res.status === 401 && attempt === 1) {
      // access token likely expired mid-upload (large file, slow connection) --
      // refresh once and retry with the new token, rather than burning retries
      // resending with the same stale token.
      if (await tryRefreshToken()) {
        return uploadChunkWithRetry(uploadId, chunkIndex, blob, attempt + 1);
      }
    }
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      throw new Error(data.detail || `Chunk ${chunkIndex} failed`);
    }
    return await res.json();
  } catch (err) {
    if (attempt < MAX_ATTEMPTS) {
      await new Promise(r => setTimeout(r, 500 * attempt));
      return uploadChunkWithRetry(uploadId, chunkIndex, blob, attempt + 1);
    }
    throw err;
  }
}

// ---------------- Context menu (drive items) ----------------

function closeContextMenus() {
  document.getElementById("context-menu").classList.add("hidden");
}
document.addEventListener("click", closeContextMenus);

function openContextMenu(node, anchor) {
  closeContextMenus();
  const menu = document.getElementById("context-menu");
  const rect = anchor.getBoundingClientRect();
  menu.style.top = `${rect.bottom + 4}px`;
  menu.style.left = `${Math.min(rect.left, window.innerWidth - 190)}px`;

  const infected = node.scan_status === "infected";
  const items = [];
  if (node.type === "file") {
    items.push(["Download", () => downloadNode(node), infected ? "disabled" : null]);
  }
  items.push(["Share…", () => openShareModal(node), infected ? "disabled" : null]);
  items.push(["Rename", () => openRenameModal(node)]);
  items.push(["Move…", () => openMoveModal(node)]);
  items.push(["Duplicate", () => duplicateNode(node), infected ? "disabled" : null]);
  items.push(["Tags…", () => openTagPickerModal(node)]);
  items.push(["__divider__"]);
  items.push(["Move to trash", () => trashNode(node), "danger"]);

  menu.innerHTML = "";
  items.forEach(([label, fn, cls]) => {
    if (label === "__divider__") {
      const d = document.createElement("div");
      d.className = "divider";
      menu.appendChild(d);
      return;
    }
    const b = document.createElement("button");
    b.textContent = label;
    if (cls === "disabled") {
      b.className = "disabled";
      b.disabled = true;
      b.title = "Unavailable: this file was flagged as unsafe by malware scanning";
    } else {
      if (cls) b.className = cls;
      b.addEventListener("click", (e) => { e.stopPropagation(); closeContextMenus(); fn(); });
    }
    menu.appendChild(b);
  });
  menu.classList.remove("hidden");
}

function openTrashMenu(node, anchor) {
  closeContextMenus();
  const menu = document.getElementById("context-menu");
  const rect = anchor.getBoundingClientRect();
  menu.style.top = `${rect.bottom + 4}px`;
  menu.style.left = `${Math.min(rect.left, window.innerWidth - 190)}px`;
  menu.innerHTML = "";

  const restoreBtn = document.createElement("button");
  restoreBtn.textContent = "Restore";
  restoreBtn.addEventListener("click", async (e) => {
    e.stopPropagation();
    closeContextMenus();
    try {
      await api(`/files/${node.id}/restore`, { method: "POST" });
      loadTrash();
      showToast("Restored");
    } catch (err) { showToast(err.message, true); }
  });
  menu.appendChild(restoreBtn);

  const delBtn = document.createElement("button");
  delBtn.className = "danger";
  delBtn.textContent = "Delete permanently";
  delBtn.addEventListener("click", async (e) => {
    e.stopPropagation();
    closeContextMenus();
    if (!confirm(`Permanently delete "${node.name}"? This cannot be undone.`)) return;
    try {
      await api(`/files/${node.id}`, { method: "DELETE" });
      loadTrash();
      refreshUsage();
      showToast("Deleted permanently");
    } catch (err) { showToast(err.message, true); }
  });
  menu.appendChild(delBtn);
  menu.classList.remove("hidden");
}

async function downloadNode(node) {
  const a = document.createElement("a");
  a.href = `${API}/files/${node.id}/download`;
  // inject auth via fetch+blob since anchor can't send headers
  try {
    const res = await fetch(a.href, { headers: { Authorization: `Bearer ${TOKEN}` } });
    if (!res.ok) throw new Error("Download failed");
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = node.name;
    link.click();
    URL.revokeObjectURL(url);
  } catch (err) {
    showToast(err.message, true);
  }
}

// ---------------- File preview ----------------

const PREVIEWABLE_TEXT_EXTENSIONS = [
  ".txt", ".md", ".csv", ".json", ".log", ".py", ".js", ".ts", ".html", ".css",
  ".yml", ".yaml", ".xml", ".sh", ".sql",
];

function previewKindFor(node) {
  const mime = node.mime_type || "";
  const ext = "." + (node.name.split(".").pop() || "").toLowerCase();
  if (mime.startsWith("image/")) return "image";
  if (mime === "application/pdf") return "pdf";
  if (mime.startsWith("video/")) return "video";
  if (mime.startsWith("audio/")) return "audio";
  if (mime.startsWith("text/") || PREVIEWABLE_TEXT_EXTENSIONS.includes(ext)) return "text";
  return "none";
}

async function openPreviewModal(node) {
  const kind = previewKindFor(node);

  openModal(`
    <div class="preview-header">
      <div class="preview-title" title="${escapeHtml(node.name)}">${escapeHtml(node.name)}</div>
      <div class="preview-actions">
        <button class="btn-icon" id="preview-download-btn" title="Download">⭳</button>
        <button class="btn-icon" id="preview-more-btn" title="More actions">⋯</button>
        <button class="btn-icon" id="modal-cancel" title="Close">✕</button>
      </div>
    </div>
    <div class="preview-body" id="preview-body">
      <div class="preview-loading">Loading preview…</div>
    </div>
  `, { size: "preview" });

  document.getElementById("modal-cancel").addEventListener("click", closeModal);
  document.getElementById("preview-download-btn").addEventListener("click", () => downloadNode(node));
  document.getElementById("preview-more-btn").addEventListener("click", (e) => {
    e.stopPropagation();
    openContextMenu(node, e.currentTarget);
  });

  const body = document.getElementById("preview-body");

  if (kind === "none") {
    body.innerHTML = `
      <div class="preview-fallback">
        <div class="preview-fallback-icon">${iconFor(node)}</div>
        <p>No inline preview for this file type.</p>
        <button class="btn-primary" id="preview-fallback-download">Download "${escapeHtml(node.name)}"</button>
      </div>
    `;
    document.getElementById("preview-fallback-download").addEventListener("click", () => downloadNode(node));
    return;
  }

  try {
    const res = await fetch(`${API}/files/${node.id}/preview`, {
      headers: { Authorization: `Bearer ${TOKEN}` },
    });
    if (!res.ok) throw new Error("Couldn't load preview");
    const blob = await res.blob();

    // If the server declined to serve this inline (e.g. mime_type didn't pass the
    // safe-preview allowlist server-side, even though our client-side kind guess
    // thought it should), fall back gracefully instead of trying to render it.
    const disposition = res.headers.get("content-disposition") || "";
    if (!disposition.includes("inline")) {
      body.innerHTML = `
        <div class="preview-fallback">
          <div class="preview-fallback-icon">${iconFor(node)}</div>
          <p>This file can't be previewed inline.</p>
          <button class="btn-primary" id="preview-fallback-download">Download "${escapeHtml(node.name)}"</button>
        </div>
      `;
      document.getElementById("preview-fallback-download").addEventListener("click", () => downloadNode(node));
      return;
    }

    const url = URL.createObjectURL(blob);
    activePreviewBlobUrl = url;

    if (kind === "image") {
      body.innerHTML = `<img src="${url}" alt="${escapeHtml(node.name)}" class="preview-image">`;
    } else if (kind === "pdf") {
      body.innerHTML = `<iframe src="${url}" class="preview-pdf" title="${escapeHtml(node.name)}"></iframe>`;
    } else if (kind === "video") {
      body.innerHTML = `<video src="${url}" controls autoplay class="preview-video"></video>`;
    } else if (kind === "audio") {
      body.innerHTML = `<div class="preview-audio-wrap"><div class="preview-fallback-icon">${iconFor(node)}</div><audio src="${url}" controls autoplay class="preview-audio"></audio></div>`;
    } else if (kind === "text") {
      const text = await blob.text();
      const pre = document.createElement("pre");
      pre.className = "preview-text";
      pre.textContent = text.length > 300_000 ? text.slice(0, 300_000) + "\n\n… (truncated)" : text;
      body.innerHTML = "";
      body.appendChild(pre);
    }
  } catch (err) {
    body.innerHTML = `
      <div class="preview-fallback">
        <div class="preview-fallback-icon">${iconFor(node)}</div>
        <p>${escapeHtml(err.message)}</p>
        <button class="btn-primary" id="preview-fallback-download">Download "${escapeHtml(node.name)}"</button>
      </div>
    `;
    document.getElementById("preview-fallback-download").addEventListener("click", () => downloadNode(node));
  }
}

async function trashNode(node) {
  try {
    await api(`/files/${node.id}/trash`, { method: "POST" });
    loadFolder(CURRENT_FOLDER);
    refreshUsage();
    showToast(`"${node.name}" moved to trash`);
  } catch (err) {
    showToast(err.message, true);
  }
}

async function duplicateNode(node) {
  try {
    const copy = await api(`/files/${node.id}/duplicate`, { method: "POST", body: JSON.stringify({}) });
    loadFolder(CURRENT_FOLDER);
    refreshUsage();
    showToast(`Duplicated as "${copy.name}"`);
  } catch (err) {
    showToast(err.message, true);
  }
}

// ---------------- Modals: rename / move / share ----------------

let activePreviewBlobUrl = null;

function openModal(html, opts = {}) {
  const content = document.getElementById("modal-content");
  content.className = "modal-content" + (opts.size ? ` modal-${opts.size}` : "");
  content.innerHTML = html;
  document.getElementById("modal-backdrop").classList.remove("hidden");
}
function closeModal() {
  document.getElementById("modal-backdrop").classList.add("hidden");
  // stop any playing media and release the blob URL from a preview modal
  document.querySelectorAll("#modal-content video, #modal-content audio").forEach(el => el.pause());
  if (activePreviewBlobUrl) {
    URL.revokeObjectURL(activePreviewBlobUrl);
    activePreviewBlobUrl = null;
  }
}
document.getElementById("modal-backdrop").addEventListener("click", (e) => {
  if (e.target.id === "modal-backdrop") closeModal();
});

// ---------------- Keyboard shortcuts ----------------

function isTypingContext() {
  const el = document.activeElement;
  if (!el) return false;
  const tag = el.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || el.isContentEditable;
}

function isModalOpen() {
  return !document.getElementById("modal-backdrop").classList.contains("hidden");
}

function computeGridColumns() {
  const grid = document.getElementById("file-grid");
  if (!grid || VIEW_MODE === "list") return 1;
  const cards = grid.querySelectorAll(".file-card");
  if (cards.length < 2) return 1;
  const firstTop = cards[0].offsetTop;
  let count = 1;
  for (let i = 1; i < cards.length; i++) {
    if (cards[i].offsetTop !== firstTop) break;
    count++;
  }
  return count;
}

function updateCardFocusVisual() {
  document.querySelectorAll(".file-card.kbd-focused").forEach(c => c.classList.remove("kbd-focused"));
  if (FOCUSED_CARD_INDEX < 0 || FOCUSED_CARD_INDEX >= LAST_ITEMS.length) return;
  const node = LAST_ITEMS[FOCUSED_CARD_INDEX];
  const card = document.querySelector(`.file-card[data-id="${node.id}"]`);
  if (card) {
    card.classList.add("kbd-focused");
    card.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
}

function openShortcutsHelpModal() {
  const rows = [
    ["/", "Focus search"],
    ["↑ ↓ ← →", "Move between files/folders"],
    ["Enter", "Open the focused item"],
    ["Space", "Select/deselect the focused item"],
    ["Delete / Backspace", "Trash the selected (or focused) item"],
    ["Ctrl/Cmd + A", "Select all items in this folder"],
    ["Esc", "Close dialog, clear selection, or clear search"],
    ["?", "Show this list"],
  ];
  openModal(`
    <h3>Keyboard shortcuts</h3>
    <div class="shortcuts-list">
      ${rows.map(([key, desc]) => `
        <div class="shortcuts-row">
          <kbd class="shortcut-key">${escapeHtml(key)}</kbd>
          <span>${escapeHtml(desc)}</span>
        </div>
      `).join("")}
    </div>
    <div class="modal-actions">
      <button class="btn-primary" id="modal-cancel">Got it</button>
    </div>
  `);
  document.getElementById("modal-cancel").addEventListener("click", closeModal);
}

document.addEventListener("keydown", (e) => {
  // Escape works everywhere, even mid-typing, so it can always back you out of something.
  if (e.key === "Escape") {
    if (isModalOpen()) { closeModal(); return; }
    if (SELECTED_IDS.size > 0) { clearSelection(); return; }
    const search = document.getElementById("search-input");
    if (document.activeElement === search && search.value) {
      search.value = "";
      search.blur();
      SEARCH_MODE = false;
      loadFolder(CURRENT_FOLDER);
      return;
    }
    return;
  }

  if (isModalOpen() || isTypingContext()) return;

  // "/" jumps to search from anywhere in the app
  if (e.key === "/") {
    e.preventDefault();
    document.getElementById("search-input").focus();
    return;
  }

  if (e.key === "?") {
    e.preventDefault();
    openShortcutsHelpModal();
    return;
  }

  // "Ctrl/Cmd+A" selects everything in the current folder listing
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "a" && CURRENT_VIEW === "drive") {
    e.preventDefault();
    LAST_ITEMS.forEach(n => toggleSelection(n.id, true));
    return;
  }

  // Grid navigation only makes sense in the live drive listing
  if (CURRENT_VIEW !== "drive" || LAST_ITEMS.length === 0) return;

  const cols = computeGridColumns();

  if (e.key === "ArrowRight") {
    e.preventDefault();
    FOCUSED_CARD_INDEX = Math.min(LAST_ITEMS.length - 1, FOCUSED_CARD_INDEX + 1);
    updateCardFocusVisual();
  } else if (e.key === "ArrowLeft") {
    e.preventDefault();
    FOCUSED_CARD_INDEX = Math.max(0, FOCUSED_CARD_INDEX - 1);
    updateCardFocusVisual();
  } else if (e.key === "ArrowDown") {
    e.preventDefault();
    FOCUSED_CARD_INDEX = FOCUSED_CARD_INDEX < 0
      ? 0
      : Math.min(LAST_ITEMS.length - 1, FOCUSED_CARD_INDEX + cols);
    updateCardFocusVisual();
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    FOCUSED_CARD_INDEX = Math.max(0, FOCUSED_CARD_INDEX - cols);
    updateCardFocusVisual();
  } else if (e.key === "Enter" && FOCUSED_CARD_INDEX >= 0) {
    e.preventDefault();
    const node = LAST_ITEMS[FOCUSED_CARD_INDEX];
    if (node.type === "folder") loadFolder(node.id);
    else openPreviewModal(node);
  } else if (e.key === " " && FOCUSED_CARD_INDEX >= 0) {
    e.preventDefault();
    const node = LAST_ITEMS[FOCUSED_CARD_INDEX];
    toggleSelection(node.id, !SELECTED_IDS.has(node.id));
  } else if (e.key === "Delete" || e.key === "Backspace") {
    if (SELECTED_IDS.size > 0) {
      e.preventDefault();
      document.getElementById("bulk-trash-btn").click();
    } else if (FOCUSED_CARD_INDEX >= 0) {
      e.preventDefault();
      trashNode(LAST_ITEMS[FOCUSED_CARD_INDEX]);
    }
  }
});

function openRenameModal(node) {
  openModal(`
    <h3>Rename</h3>
    <label>New name<input type="text" id="modal-rename-input" value="${escapeHtml(node.name)}" autofocus></label>
    <div class="modal-actions">
      <button class="btn-outline" id="modal-cancel">Cancel</button>
      <button class="btn-primary" id="modal-save">Save</button>
    </div>
  `);
  document.getElementById("modal-cancel").addEventListener("click", closeModal);
  document.getElementById("modal-save").addEventListener("click", async () => {
    const name = document.getElementById("modal-rename-input").value.trim();
    if (!name) return;
    try {
      await api(`/files/${node.id}/rename`, { method: "PATCH", body: JSON.stringify({ name }) });
      closeModal();
      loadFolder(CURRENT_FOLDER);
      showToast("Renamed");
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

async function openMoveModal(node) {
  const folders = await collectAllFolders();
  const options = [`<option value="">My Drive (root)</option>`]
    .concat(folders.filter(f => f.id !== node.id).map(f => `<option value="${f.id}">${escapeHtml(f.path)}</option>`));
  openModal(`
    <h3>Move "${escapeHtml(node.name)}"</h3>
    <label>Destination<select id="modal-move-select">${options.join("")}</select></label>
    <div class="modal-actions">
      <button class="btn-outline" id="modal-cancel">Cancel</button>
      <button class="btn-primary" id="modal-move-confirm">Move</button>
    </div>
  `);
  document.getElementById("modal-cancel").addEventListener("click", closeModal);
  document.getElementById("modal-move-confirm").addEventListener("click", async () => {
    const val = document.getElementById("modal-move-select").value || null;
    try {
      await api(`/files/${node.id}/move`, { method: "PATCH", body: JSON.stringify({ new_parent_id: val }) });
      closeModal();
      loadFolder(CURRENT_FOLDER);
      showToast("Moved");
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

async function collectAllFolders(parentId = null, prefix = "") {
  const qs = parentId ? `?parent_id=${parentId}` : "";
  const data = await api(`/files${qs}`);
  let result = [];
  for (const item of data.items) {
    if (item.type === "folder") {
      const path = prefix + "/" + item.name;
      result.push({ id: item.id, path });
      result = result.concat(await collectAllFolders(item.id, path));
    }
  }
  return result;
}

function openShareModal(node) {
  openModal(`
    <h3>Share "${escapeHtml(node.name)}"</h3>
    <label>Link expires
      <select id="modal-share-expiry">
        <option value="">Never</option>
        <option value="1">1 hour</option>
        <option value="24">24 hours</option>
        <option value="168">7 days</option>
        <option value="720">30 days</option>
      </select>
    </label>
    <div class="modal-actions">
      <button class="btn-outline" id="modal-cancel">Cancel</button>
      <button class="btn-primary" id="modal-share-create">Create link</button>
    </div>
    <div id="modal-share-result"></div>
  `);
  document.getElementById("modal-cancel").addEventListener("click", closeModal);
  document.getElementById("modal-share-create").addEventListener("click", async () => {
    const hours = document.getElementById("modal-share-expiry").value;
    try {
      const share = await api(`/shares/${node.id}`, {
        method: "POST",
        body: JSON.stringify({ expires_in_hours: hours ? parseInt(hours) : null, can_edit: false }),
      });
      document.getElementById("modal-share-result").innerHTML = `
        <div class="share-url-box">
          <span style="flex:1">${share.url}</span>
          <button class="btn-text" id="copy-share-link">Copy</button>
        </div>
      `;
      document.getElementById("copy-share-link").addEventListener("click", () => {
        navigator.clipboard.writeText(share.url);
        showToast("Link copied");
      });
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

// ---------------- Trash ----------------

async function loadTrash() {
  const items = await api("/files/trash/list");
  const grid = document.getElementById("trash-list");
  grid.innerHTML = "";
  if (items.length === 0) {
    grid.innerHTML = `<div class="empty-state">Trash is empty.</div>`;
    return;
  }
  items.forEach(node => grid.appendChild(buildCard(node, { trashed: true })));
}

// ---------------- Activity ----------------

async function loadActivity() {
  const entries = await api("/activity");
  const list = document.getElementById("activity-list");
  list.innerHTML = "";
  if (entries.length === 0) {
    list.innerHTML = `<div class="empty-state">No activity yet.</div>`;
    return;
  }
  entries.forEach(e => {
    const row = document.createElement("div");
    row.className = "activity-row";
    row.innerHTML = `
      <span class="action-tag">${e.action}</span>
      <span class="target">${escapeHtml(e.target_name || "")}</span>
      <span class="time">${new Date(e.created_at).toLocaleString()}</span>
    `;
    list.appendChild(row);
  });
}

// ---------------- Tags ----------------

async function loadTags() {
  try {
    ALL_TAGS = await api("/tags");
  } catch (_) {
    ALL_TAGS = [];
  }
  renderTagFilterList();
}

function renderTagFilterList() {
  const list = document.getElementById("tag-filter-list");
  list.innerHTML = "";
  if (ALL_TAGS.length === 0) {
    list.innerHTML = `<div class="tag-filter-empty">No tags yet</div>`;
    return;
  }
  ALL_TAGS.forEach(tag => {
    const btn = document.createElement("button");
    btn.className = "tag-filter-item" + (ACTIVE_TAG_FILTER === tag.id ? " active" : "");
    btn.innerHTML = `<span class="tag-filter-dot" style="background:${escapeHtml(tag.color)}"></span><span>${escapeHtml(tag.name)}</span>`;
    btn.addEventListener("click", () => filterByTag(tag.id));
    list.appendChild(btn);
  });
}

async function filterByTag(tagId) {
  if (ACTIVE_TAG_FILTER === tagId) {
    // toggle off, back to normal folder view
    ACTIVE_TAG_FILTER = null;
    renderTagFilterList();
    loadFolder(CURRENT_FOLDER);
    return;
  }
  ACTIVE_TAG_FILTER = tagId;
  SEARCH_MODE = true; // reuse search-mode rendering (no empty-state flash, no folder nav needed)
  clearSelection();
  closePresenceSocket();

  // Switch to the drive pane without calling switchView(), since that would
  // immediately call loadFolder() and clobber this tag-filtered result.
  CURRENT_VIEW = "drive";
  document.querySelectorAll(".side-nav-item").forEach(b => b.classList.toggle("active", b.dataset.view === "drive"));
  document.getElementById("view-drive").classList.remove("hidden");
  document.getElementById("view-trash").classList.add("hidden");
  document.getElementById("view-activity").classList.add("hidden");

  const items = await api(`/tags/${tagId}/nodes`);
  LAST_ITEMS = items;
  renderTagFilterList();
  const tag = ALL_TAGS.find(t => t.id === tagId);
  document.getElementById("breadcrumbs").innerHTML = `<span class="current">Tagged: ${escapeHtml(tag ? tag.name : "")}</span>`;
  renderGrid(items);
}

document.getElementById("manage-tags-btn").addEventListener("click", openManageTagsModal);

function openManageTagsModal() {
  openModal(`
    <h3>Manage tags</h3>
    <div id="tag-manage-list"></div>
    <div class="tag-create-row">
      <input type="text" id="new-tag-name" placeholder="New tag name" maxlength="40">
      <input type="color" id="new-tag-color" value="#6366f1">
      <button class="btn-primary" id="new-tag-create">Add</button>
    </div>
    <div class="modal-actions">
      <button class="btn-outline" id="modal-cancel">Done</button>
    </div>
  `);
  document.getElementById("modal-cancel").addEventListener("click", closeModal);
  renderTagManageList();
  document.getElementById("new-tag-create").addEventListener("click", async () => {
    const name = document.getElementById("new-tag-name").value.trim();
    const color = document.getElementById("new-tag-color").value;
    if (!name) return;
    try {
      await api("/tags", { method: "POST", body: JSON.stringify({ name, color }) });
      await loadTags();
      document.getElementById("new-tag-name").value = "";
      renderTagManageList();
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

function renderTagManageList() {
  const list = document.getElementById("tag-manage-list");
  if (!list) return;
  list.innerHTML = "";
  if (ALL_TAGS.length === 0) {
    list.innerHTML = `<p class="hint">No tags yet — create one below.</p>`;
    return;
  }
  ALL_TAGS.forEach(tag => {
    const row = document.createElement("div");
    row.className = "tag-manage-row";
    row.innerHTML = `
      <span class="swatch" style="background:${escapeHtml(tag.color)}"></span>
      <span class="name">${escapeHtml(tag.name)}</span>
      <button class="btn-text small danger-text" data-id="${tag.id}">Delete</button>
    `;
    row.querySelector("button").addEventListener("click", async (e) => {
      try {
        await api(`/tags/${e.currentTarget.dataset.id}`, { method: "DELETE" });
        await loadTags();
        renderTagManageList();
        if (!SEARCH_MODE) loadFolder(CURRENT_FOLDER);
        showToast("Tag deleted");
      } catch (err) {
        showToast(err.message, true);
      }
    });
    list.appendChild(row);
  });
}

function openTagPickerModal(node) {
  const currentIds = new Set((node.tags || []).map(t => t.id));
  openModal(`
    <h3>Tags for "${escapeHtml(node.name)}"</h3>
    <div class="tag-picker-list" id="tag-picker-list"></div>
    <p class="hint">Need a new tag? <button class="btn-text small" id="picker-manage-tags">Manage tags</button></p>
    <div class="modal-actions">
      <button class="btn-outline" id="modal-cancel">Cancel</button>
      <button class="btn-primary" id="tag-picker-save">Save</button>
    </div>
  `);
  const listEl = document.getElementById("tag-picker-list");
  if (ALL_TAGS.length === 0) {
    listEl.innerHTML = `<p class="hint">No tags yet.</p>`;
  } else {
    ALL_TAGS.forEach(tag => {
      const row = document.createElement("label");
      row.className = "tag-picker-item";
      row.innerHTML = `
        <input type="checkbox" value="${tag.id}" ${currentIds.has(tag.id) ? "checked" : ""}>
        <span class="tag-filter-dot" style="background:${escapeHtml(tag.color)}"></span>
        <span>${escapeHtml(tag.name)}</span>
      `;
      listEl.appendChild(row);
    });
  }
  document.getElementById("modal-cancel").addEventListener("click", closeModal);
  document.getElementById("picker-manage-tags").addEventListener("click", openManageTagsModal);
  document.getElementById("tag-picker-save").addEventListener("click", async () => {
    const tagIds = Array.from(listEl.querySelectorAll("input[type=checkbox]:checked")).map(i => i.value);
    try {
      await api(`/files/${node.id}/tags`, { method: "PUT", body: JSON.stringify({ tag_ids: tagIds }) });
      closeModal();
      if (!SEARCH_MODE) loadFolder(CURRENT_FOLDER);
      showToast("Tags updated");
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

// ---------------- Presence (collaborative viewing indicator) ----------------

function connectPresence(folderId) {
  if (!TOKEN) return;
  const wsProtocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  const folderParam = folderId ? encodeURIComponent(folderId) : "";

  if (presenceSocket && presenceSocket.readyState === WebSocket.OPEN) {
    // already connected: just switch rooms over the existing socket
    presenceSocket.send(JSON.stringify({ folder_id: folderId || null }));
    return;
  }

  closePresenceSocket();
  const url = `${wsProtocol}//${window.location.host}/ws/presence?token=${encodeURIComponent(TOKEN)}&folder_id=${folderParam}`;
  try {
    presenceSocket = new WebSocket(url);
    presenceSocket.addEventListener("message", (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === "presence") renderPresence(msg.viewers);
        if (msg.type === "folder_changed") handleFolderChangedBroadcast(msg);
      } catch (_) { /* ignore malformed frames */ }
    });
    presenceSocket.addEventListener("close", () => { presenceSocket = null; });
    presenceSocket.addEventListener("error", () => { presenceSocket = null; });
  } catch (_) {
    presenceSocket = null;
  }
}

function closePresenceSocket() {
  if (presenceSocket) {
    try { presenceSocket.close(); } catch (_) { /* noop */ }
  }
  presenceSocket = null;
  renderPresence([]);
}

function renderPresence(viewers) {
  const bar = document.getElementById("presence-bar");
  if (!bar) return;
  const others = viewers.filter(v => !CURRENT_USER || v.user_id !== CURRENT_USER.id);
  if (others.length === 0) {
    bar.innerHTML = "";
    return;
  }
  const avatars = others.slice(0, 5).map(v => {
    const initial = (v.username || "?").charAt(0).toUpperCase();
    return `<span class="presence-avatar" title="${escapeHtml(v.username)} is viewing this folder">${escapeHtml(initial)}</span>`;
  }).join("");
  const label = others.length === 1
    ? `${escapeHtml(others[0].username)} is here`
    : `${others.length} others here`;
  bar.innerHTML = `${avatars}<span class="presence-label">${label}</span>`;
}

// ---------------- Real-time collaboration: live folder updates ----------------

let folderChangedDebounceTimer = null;

function handleFolderChangedBroadcast(msg) {
  // Only matters if we're actually looking at a live folder listing right now
  // (not mid-search, not viewing a tag filter, not on the trash/activity panes).
  if (SEARCH_MODE || CURRENT_VIEW !== "drive") return;
  if ((msg.folder_id || null) !== (CURRENT_FOLDER || null)) return;

  flashLiveUpdateIndicator();

  // Debounce: a bulk operation broadcasts one event per affected item/folder in
  // quick succession -- coalesce those into a single refetch instead of
  // reloading the grid repeatedly within the same burst.
  clearTimeout(folderChangedDebounceTimer);
  folderChangedDebounceTimer = setTimeout(() => {
    loadFolder(CURRENT_FOLDER, { isPollRefresh: true });
  }, 400);
}

function flashLiveUpdateIndicator() {
  const bar = document.getElementById("presence-bar");
  if (!bar) return;
  const dot = document.createElement("span");
  dot.className = "live-update-dot";
  dot.title = "Someone else just updated this folder";
  bar.appendChild(dot);
  setTimeout(() => dot.remove(), 1200);
}

// ---------------- Boot ----------------

(async function boot() {
  if (TOKEN) {
    try {
      CURRENT_USER = await api("/auth/me");
      showApp();
    } catch (_) {
      logout();
    }
  }
})();
