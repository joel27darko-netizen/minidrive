function fmtBytes(bytes) {
  if (bytes === 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.floor(Math.log(bytes) / Math.log(1024));
  return `${(bytes / Math.pow(1024, i)).toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

function iconFor(node) {
  if (node.type === "folder") return "▸";
  const mime = node.mime_type || "";
  if (mime.startsWith("image/")) return "◧";
  if (mime === "application/pdf") return "▤";
  return "▦";
}

function escapeHtml(s) {
  const div = document.createElement("div");
  div.textContent = s;
  return div.innerHTML;
}

const TOKEN = window.location.pathname.split("/share/")[1];
const card = document.getElementById("share-card");
const body = document.getElementById("share-body");

async function apiGet(path) {
  const res = await fetch(path);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Something went wrong" }));
    throw new Error(err.detail || "Something went wrong");
  }
  return res.json();
}

function renderError(message) {
  card.classList.remove("folder-mode");
  body.innerHTML = `<p style="color:var(--danger)">${escapeHtml(message)}</p>`;
}

function renderSingleFile(node) {
  card.classList.remove("folder-mode");
  const infected = node.scan_status === "infected";
  body.innerHTML = `
    <div class="icon-big">${iconFor(node)}</div>
    <div class="file-name">${escapeHtml(node.name)}</div>
    <div class="file-meta">${node.type === "folder" ? "Folder" : fmtBytes(node.size_bytes)}</div>
    ${infected
      ? `<p style="color:var(--danger);font-size:13px">This file was flagged as unsafe and is unavailable for download.</p>`
      : `<a class="btn-primary full" style="display:block;text-decoration:none;box-sizing:border-box" href="/api/public/share/${TOKEN}/download">Download</a>`}
  `;
}

async function renderFolder(folderId) {
  card.classList.add("folder-mode");
  body.innerHTML = `<p class="hint">Loading…</p>`;
  try {
    const data = await apiGet(`/api/public/share/${TOKEN}/browse${folderId ? `?folder_id=${folderId}` : ""}`);
    const crumbs = data.breadcrumbs
      .map((c, i) => {
        const isLast = i === data.breadcrumbs.length - 1;
        return isLast
          ? `<span class="current">${escapeHtml(c.name)}</span>`
          : `<a href="#" data-folder="${c.id}">${escapeHtml(c.name)}</a>`;
      })
      .join(`<span class="sep">/</span>`);

    const rows = data.items.length
      ? data.items.map(item => {
          const infected = item.scan_status === "infected";
          if (item.type === "folder") {
            return `
              <div class="shared-row" data-folder="${item.id}">
                <span class="shared-icon">${iconFor(item)}</span>
                <span class="shared-name">${escapeHtml(item.name)}</span>
                <span class="shared-meta">Folder</span>
              </div>`;
          }
          return `
            <div class="shared-row">
              <span class="shared-icon">${iconFor(item)}</span>
              <span class="shared-name">${escapeHtml(item.name)}</span>
              <span class="shared-meta">${fmtBytes(item.size_bytes)}</span>
              ${infected
                ? `<span class="shared-blocked" title="Flagged as unsafe">⚠ unavailable</span>`
                : `<a class="shared-download" href="/api/public/share/${TOKEN}/download?node_id=${item.id}" title="Download">⭳</a>`}
            </div>`;
        }).join("")
      : `<p class="hint" style="padding:16px 0">This folder is empty.</p>`;

    body.innerHTML = `
      <div class="shared-breadcrumbs">${crumbs}</div>
      <div class="shared-list">${rows}</div>
    `;

    body.querySelectorAll("[data-folder]").forEach(el => {
      el.addEventListener("click", (e) => {
        e.preventDefault();
        renderFolder(el.dataset.folder);
      });
    });
  } catch (err) {
    renderError(err.message);
  }
}

(async function load() {
  try {
    const node = await apiGet(`/api/public/share/${TOKEN}`);
    if (node.type === "folder") {
      await renderFolder(null);
    } else {
      renderSingleFile(node);
    }
  } catch (err) {
    renderError(err.message);
  }
})();
