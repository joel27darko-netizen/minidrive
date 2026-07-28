# MiniDrive

[![CI](https://github.com/YOUR_USERNAME/YOUR_REPO/actions/workflows/ci.yml/badge.svg)](https://github.com/YOUR_USERNAME/YOUR_REPO/actions/workflows/ci.yml)

> Replace `YOUR_USERNAME/YOUR_REPO` above with your actual GitHub path once you push this — the badge is already wired up in `.github/workflows/ci.yml`, it just needs a real repo to point at.

A simplified Google Drive clone built with FastAPI, SQLite, and vanilla JS. Built as a portfolio-worthy demonstration of layered backend architecture, authentication, file handling, and clean frontend engineering — no frameworks, no magic.

## Features

- **Auth** — registration, login, short-lived JWT access tokens + rotating refresh tokens (with reuse detection: a replayed refresh token revokes the whole session family), User/Admin roles (first registered user becomes admin)
- **Files & folders** — nested folder tree, drag-and-drop multi-file upload with progress bars, rename, move, download, real inline preview (images, PDF, text, audio, video)
- **Chunked/resumable uploads** — large files upload in 4MB chunks with per-chunk retry and true resume (re-selecting the same file picks up only the missing chunks)
- **Background thumbnail generation** — async worker generates image/PDF thumbnails after upload, status-polled by the frontend
- **Content-addressed storage + dedup** — files are hashed (SHA-256) on upload; identical content is stored once on disk regardless of how many logical copies/names reference it, while each user's quota still counts their own logical usage
- **Versioning** — re-uploading a file to the same location archives the previous version instead of just overwriting it
- **Sharing** — generate public shareable links per file *or folder*, with optional expiration and revocation. Folder shares support public browsing into subfolders, scoped strictly to the shared subtree (breadcrumbs never leak the real folder structure above what was shared)
- **Malware scanning** — every upload is scanned asynchronously before it's downloadable/previewable/shareable; infected files are quarantined (moved out of normal storage) and blocked everywhere, including from public share links. Pluggable: a zero-dependency heuristic scanner (EICAR industry-test-signature + disguised-executable detection) by default, with a real ClamAV/clamd integration ready to switch on
- **Tags** — colored labels, per-owner, filterable from the sidebar
- **Bulk actions** — multi-select trash/restore/move/delete
- **Real-time collaboration** — presence ("who's viewing this folder") plus live folder updates over the same websocket: if someone else uploads/renames/moves/trashes something in a folder you're viewing, your listing updates automatically
- **Keyboard shortcuts** — `/` to search, arrow keys + Enter/Space to navigate and select, Delete to trash, Ctrl/Cmd+A to select all, `?` for the full list
- **Storage quota** — per-user byte quota with usage bar
- **Trash** — soft delete with restore; permanent delete only frees disk space once no other file references that content
- **Activity log** — audit trail of uploads, downloads, renames, moves, deletes
- **Search** — filename and full-text file-content search

## Architecture

Routers → Services → Repositories → Models, a classic layered backend:


```
app/
  core/           config, database session, JWT/password hashing, auth dependency
  models/         SQLAlchemy ORM models (User, Node, FileVersion, ShareLink, ActivityLog)
  schemas/        Pydantic request/response schemas
  repositories/   raw DB access, no business logic
  services/       business logic: quota checks, dedup, permission checks, tree traversal
  routers/        HTTP layer only — thin, delegates to services
  main.py         app wiring, static files, error handlers
static/           vanilla JS/CSS frontend (no build step)
templates/        the two HTML shells (app + public share page)
storage/
  uploads/        content-addressed blob storage (sharded by hash prefix)
```

### Data model notes

Files and folders share a single `Node` table (self-referencing tree via `parent_id`), which is what makes "move a folder into another folder" and breadcrumb traversal a single recursive concern instead of two parallel implementations.

`Node.storage_path` and `Node.content_hash` point at a **shared physical blob**. Two users (or the same user, twice) uploading the same file content end up as two `Node` rows pointing at one file on disk. Deleting one node only removes the underlying blob once `count_hash_references()` confirms nothing else points at it — same idea as reference counting / garbage collection.

## Running it

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Then open `http://localhost:8000`. The database (`minidrive.db`, SQLite) and `storage/` directory are created automatically on first run.

The **first account you register becomes an admin** (role only currently exposed via `/api/admin/users`, a stub for future admin tooling).

Before deploying this anywhere reachable by other people, set a real secret key (the app logs a loud warning at startup if you don't):

```bash
export MINIDRIVE_SECRET_KEY=$(python3 -c "import secrets; print(secrets.token_hex(32))")
```

### Running the tests

```bash
pip install -r requirements-dev.txt
pytest
```

133 tests, fully isolated (own temp SQLite DB + storage dirs per run — never touches your real data). CI runs this same suite on every push via GitHub Actions (`.github/workflows/ci.yml`) against Python 3.11 and 3.12.

## API

Interactive docs at `http://localhost:8000/docs` once running (FastAPI's automatic OpenAPI/Swagger UI).

## Things worth discussing in an interview

- **Why content-addressed storage?** Avoids storing duplicate bytes, and makes "does this file already exist" an O(1) hash lookup instead of a byte-for-byte comparison.
- **Why soft-delete then reference-counted hard-delete?** Trash needs the node to still "exist" for restore, but you don't want to keep n physical copies of the same 2GB video just because 5 users each have a "copy" in their trash.
- **Streaming uploads with a size cap enforced mid-stream** — the upload handler hashes and writes in 1MB chunks and aborts if `MAX_FILE_SIZE` is exceeded, rather than loading the whole file into memory first.
- **Move-into-own-subfolder prevention** — the move endpoint walks descendants to reject cycles in the folder tree.
- **Quota vs. disk usage are different numbers on purpose** — quota tracks a user's logical usage (what they'd see as "my stuff"), not physical disk consumption, which is intentionally decoupled via dedup.
- **Refresh token rotation with reuse detection** — access tokens are short-lived (15 min); refresh tokens are long-lived but single-use. Presenting an already-used refresh token is treated as a possible theft signal and revokes the entire session family, not just that one token.
- **Path traversal / stored XSS fixes** — found and fixed during development, not designed in from the start: uploaded filenames were originally interpolated unsanitized into filesystem paths (`../../etc/passwd`), and the `/preview` endpoint originally trusted the client-supplied `Content-Type` for inline rendering (a file uploaded with a spoofed `text/html` type would execute as HTML). Both are covered by permanent regression tests in `tests/test_security.py` — a good story about finding and closing real vulnerabilities, not just avoiding them by luck.
- **Real-time updates are "refetch," not "diff"** — the websocket layer broadcasts a lightweight "this folder changed" signal rather than trying to keep every client's in-memory state patched to match every mutation shape. Simpler, more robust, and the actor's own sockets are excluded so they don't get a redundant self-notification.
- **Scanning gates preview generation, not the other way around** — thumbnails only start generating *after* a file's malware scan resolves clean, not in parallel with it. Originally these ran concurrently; chaining them closes a real race window where a thumbnail could render content before it was confirmed safe.
- **Malware scan verdicts are dedup-aware** — since content-addressed storage means identical bytes are identically (in)fected, a verdict is looked up by content hash before scanning runs at all, and propagates to every node (across every user) that shares that hash. Re-uploading already-known-infected content is instant, not a re-scan.

## Known simplifications (good "next steps" to mention)

- SQLite is fine for a demo; a real deployment would want Postgres + S3-compatible object storage instead of local disk.
- No background job purges trashed items after the 30-day retention window yet — `TRASH_RETENTION_DAYS` is defined in config but not yet wired to a scheduler.
- The rate limiter, thumbnail worker, and malware scan worker are all in-process/in-memory by design — correct for a single instance, but a multi-worker/multi-instance deployment would need to move all three to a shared store (Redis + a real task queue, most commonly).
- Malware scanning defaults to a heuristic scanner (EICAR test-signature + disguised-executable magic bytes) with zero external dependencies, so it actually works in any environment including CI. Real ClamAV integration is implemented (`app/services/scan_providers.py::ClamAVScanProvider`, talks to a local clamd over the INSTREAM protocol) and switches on via `MINIDRIVE_SCAN_PROVIDER=clamav`, but isn't the default since it depends on a clamd daemon with live virus definitions actually being present.
- No admin UI yet for the `role: admin` / `/api/admin/users` groundwork that already exists.
