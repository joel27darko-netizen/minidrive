
# MiniDrive

[![CI](https://github.com/joel27darko-netizen/minidrive/actions/workflows/ci.yml/badge.svg)](https://github.com/joel27darko-netizen/minidrive/actions/workflows/ci.yml)

A Google Drive clone I built from scratch — FastAPI backend, SQLite, vanilla JS on the frontend (no React, no build step, just HTML/CSS/JS talking to a REST API). I built this to actually learn how a real file storage system works under the hood ,so most of the interesting parts here came from hitting a real problem, thinking about it properly, and fixing it.

Log in, drag files in, make folders, share stuff — it works pretty much like you'd expect. The parts worth actually looking at are underneath: dedup, auth, malware scanning, real-time updates, and a security bug I found and fixed partway through.

<img width="951" height="456" alt="mini" src="https://github.com/user-attachments/assets/534cb3c9-d51d-43d8-ad9c-3f76d199284e" />

## What it does

- **Auth** that isn't just a JWT in local storage — access tokens expire in 15 minutes, refresh tokens rotate on every use, and if someone ever replays an old refresh token (a sign it might've been stolen), the whole session gets killed, not just that one token.
- **Upload, organize, move, rename, download** — the basics, done properly. Large files upload in chunks and can resume if your connection drops.
- **Files are deduplicated on disk.** Upload the same file twice (or have two different users upload the same file) and it's only stored once physically, even though each person sees their own copy in their own drive.
- **Every upload gets scanned** before you can download, preview, duplicate, or share it. I didn't want to fake this, so it actually detects the industry-standard EICAR test file (the safe string antivirus software is designed to catch) plus disguised executables, and there's a real ClamAV integration ready to switch on if you want a proper virus database behind it.
- **Sharing** works for files and folders, with expiry and revocation. Folder shares let people browse into subfolders publicly without ever seeing what's *above* the folder you actually shared.
- **Thumbnails** generate in the background after a file's been scanned clean.
- **Real-time-ish collaboration** — if you're looking at a folder and someone else uploads or deletes something in it, your view updates without a refresh.
- Plus the stuff you'd expect: tags, trash with restore, activity log, keyboard shortcuts, storage quotas, full-text search inside files.

## Why it's built the way it is

**Files and folders are the same database table.** A `Node` can be a file or a folder, and folders are just nodes that other nodes point back to as their parent. This is what makes moving a whole folder tree, or building breadcrumbs, one simple recursive function instead of two separate systems that both have to stay in sync.

**Storage is content-addressed.** A file's name on disk isn't its filename — it's the SHA-256 hash of its contents. That's the whole trick behind dedup: two nodes with the same hash point at the same physical file, so I don't waste disk space, and checking "do we already have this file" is a hash lookup instead of comparing bytes. Deleting a file only actually removes it from disk once nothing else references that hash anymore — basically reference counting, same idea garbage collectors use.

**Malware scanning happens before thumbnails, not alongside them.** I originally had these running at the same time, which meant a thumbnail could theoretically get generated from a file before the scan had actually cleared it. Once I noticed that, I chained them — scan first, thumbnail only after a clean verdict. Small thing, but it's the kind of bug that's easy to miss and annoying to explain later if you don't catch it early.

**Routers stay thin.** All the actual logic — quota checks, permission checks, dedup, tree traversal — lives in a `services/` layer. The HTTP layer just calls into it. Makes the business logic testable without spinning up a server, and it's the pattern most real backends use once they outgrow "just put everything in the route handler."

## Architecture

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

## Running it

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open `http://localhost:8000`. The database and storage folders get created automatically the first time you run it.

Whoever registers the first account becomes an admin.

If you're putting this somewhere other people can reach, set a real secret key first — the app will yell at you in the logs if you skip this:

```bash
export MINIDRIVE_SECRET_KEY=$(python3 -c "import secrets; print(secrets.token_hex(32))")
```

(There's also a `.env.example` if you'd rather keep config in a file than export vars by hand.)

### Running the tests

```bash
pip install -r requirements-dev.txt
pytest
```

133 tests, and they don't touch your real data — each run gets its own throwaway SQLite database and storage folders. CI runs the same suite on every push against Python 3.11 and 3.12.

## API docs

FastAPI generates interactive docs for free — once it's running, go to `http://localhost:8000/docs`.

## Bugs I actually found while building this

I'd rather be upfront about this than pretend the code was perfect on the first pass, because honestly it wasn't, and I think the fixes are more interesting than if it had been.

- **Path traversal in uploaded filenames.** Early on, an uploaded filename got dropped straight into a temp file path. If you uploaded a file literally named `../../etc/passwd`, that `..` would've actually been interpreted by the OS when the path got opened. Fixed by sanitizing filenames before they ever touch the filesystem, and there's a regression test that uploads exactly that filename and checks nothing escapes the storage folder.
- **Stored XSS via file preview.** The `/preview` endpoint trusted whatever `Content-Type` the browser said the upload was, and rendered it inline. So a file could be genuinely a `.txt` but claim `text/html` on upload, and it would render as live HTML — including any `<script>` tag inside it — right there on the app's own domain. Fixed with a strict allowlist of MIME types that are actually safe to render inline (SVG is deliberately excluded — it can carry `<script>` even though it "is" an image).
- **A race between scanning and thumbnails**, mentioned above — not a security bug, but the kind of ordering mistake that's easy to make and worth catching.

Both security fixes have permanent tests in `tests/test_security.py`, specifically so they can't quietly come back later.

## Stuff I know is missing

Being honest about the gaps feels more useful than pretending they don't exist:

- SQLite and local disk storage are fine for a demo, but a real deployment would use Postgres and S3 (or similar) instead.
- Trash doesn't actually get purged after 30 days yet — the retention period is defined in config but nothing acts on it.
- The rate limiter and both background workers (thumbnails, malware scanning) live in-process, in memory. That's fine running as one instance, but the moment you scale to multiple workers or multiple machines, all three need to move to something shared — Redis and a real task queue, most likely.
- The malware scanner defaults to a heuristic check (EICAR signature + disguised executables) rather than a real antivirus engine, on purpose — it means the scanning pipeline actually works in any environment, including CI, without depending on a live virus database being present somewhere. Real ClamAV support is implemented and one environment variable away (`MINIDRIVE_SCAN_PROVIDER=clamav`), it's just not the default.
- There's a `role: admin` on users and an endpoint for listing them, but no actual admin dashboard UI yet.

If you want to poke around, clone it, break it, or tell me what you'd have done differently — that's genuinely the point of putting it up here.
