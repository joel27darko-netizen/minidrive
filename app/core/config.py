import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(BASE_DIR / ".env")  # no-op if the file doesn't exist -- real env vars always take precedence

DEFAULT_DEV_SECRET_KEY = "dev-secret-change-in-production-please"


class Settings:
    APP_NAME: str = "MiniDrive"
    SECRET_KEY: str = os.environ.get("MINIDRIVE_SECRET_KEY", DEFAULT_DEV_SECRET_KEY)
    ALGORITHM: str = "HS256"
    # Short-lived by design -- refresh tokens are what keep the session alive
    # long-term, so a leaked access token is only useful for a limited window.
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30

    DATABASE_URL: str = os.environ.get("MINIDRIVE_DATABASE_URL", f"sqlite:///{BASE_DIR / 'minidrive.db'}")

    STORAGE_ROOT: Path = Path(os.environ["MINIDRIVE_STORAGE_ROOT"]) if os.environ.get("MINIDRIVE_STORAGE_ROOT") else BASE_DIR / "storage" / "uploads"
    TRASH_ROOT: Path = Path(os.environ["MINIDRIVE_TRASH_ROOT"]) if os.environ.get("MINIDRIVE_TRASH_ROOT") else BASE_DIR / "storage" / "trash"
    CHUNK_TEMP_ROOT: Path = Path(os.environ["MINIDRIVE_CHUNK_ROOT"]) if os.environ.get("MINIDRIVE_CHUNK_ROOT") else BASE_DIR / "storage" / "_chunks"
    QUARANTINE_ROOT: Path = Path(os.environ["MINIDRIVE_QUARANTINE_ROOT"]) if os.environ.get("MINIDRIVE_QUARANTINE_ROOT") else BASE_DIR / "storage" / "_quarantine"

    # "heuristic" (default, zero external dependencies -- detects the EICAR
    # industry-standard AV test file plus disguised-executable magic bytes) or
    # "clamav" (talks to a local clamd daemon over a unix/tcp socket; falls back
    # to the heuristic scanner automatically if clamd isn't reachable when a scan
    # runs, logging a warning rather than silently skipping the scan).
    SCAN_PROVIDER: str = os.environ.get("MINIDRIVE_SCAN_PROVIDER", "heuristic")
    CLAMD_HOST: str = os.environ.get("MINIDRIVE_CLAMD_HOST", "127.0.0.1")
    CLAMD_PORT: int = int(os.environ.get("MINIDRIVE_CLAMD_PORT", "3310"))

    # Default chunk size for resumable uploads (4 MB). Smaller chunks resume more
    # granularly after a dropped connection but add per-chunk request overhead.
    DEFAULT_CHUNK_SIZE: int = 4 * 1024 * 1024

    # Default quota per user in bytes (500 MB)
    DEFAULT_QUOTA_BYTES: int = 500 * 1024 * 1024

    # Max single file size (100 MB)
    MAX_FILE_SIZE: int = 100 * 1024 * 1024

    # Allowed extensions (blocklist approach for dangerous types instead)
    BLOCKED_EXTENSIONS = {
        ".exe", ".bat", ".cmd", ".sh", ".msi", ".dll", ".com", ".scr",
        ".ps1", ".vbs", ".jar", ".apk", ".app", ".wsf", ".hta",
    }

    # How long trashed items are kept before permanent purge (days)
    TRASH_RETENTION_DAYS: int = 30

    # Days a share link is valid for if no expiry given (None = never auto expire)
    DEFAULT_SHARE_EXPIRY_DAYS = None

    # No email provider is wired up in this project. When True, the forgot-password
    # endpoint returns the reset token directly in the API response (and logs it),
    # which is convenient for local dev/demo but NOT something you'd want in production.
    # Wire up real email sending and flip this to False before deploying anywhere real.
    EXPOSE_RESET_TOKEN_IN_RESPONSE: bool = os.environ.get("MINIDRIVE_EXPOSE_RESET_TOKEN", "true").lower() == "true"

settings = Settings()
settings.STORAGE_ROOT.mkdir(parents=True, exist_ok=True)
settings.TRASH_ROOT.mkdir(parents=True, exist_ok=True)
settings.CHUNK_TEMP_ROOT.mkdir(parents=True, exist_ok=True)
settings.QUARANTINE_ROOT.mkdir(parents=True, exist_ok=True)
