import hashlib
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.models import UploadSession, UploadSessionStatus
from app.repositories.upload_session_repo import UploadSessionRepository
from app.repositories.node_repo import NodeRepository
from app.repositories.user_repo import UserRepository
from app.schemas.schemas import UploadInitRequest
from app.services.file_service import FileService
from app.utils.sanitize import sanitize_filename

logger = logging.getLogger("minidrive")

STALE_SESSION_HOURS = 24


class ChunkedUploadService:
    def __init__(self, db: Session):
        self.db = db
        self.sessions = UploadSessionRepository(db)
        self.nodes = NodeRepository(db)
        self.users = UserRepository(db)
        self.file_service = FileService(db)

    def _session_dir(self, upload_id: str) -> Path:
        d = settings.CHUNK_TEMP_ROOT / upload_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def init_upload(self, owner, data: UploadInitRequest) -> UploadSession:
        self.file_service._validate_parent(owner, data.parent_id)

        filename = sanitize_filename(data.filename)
        ext = Path(filename).suffix.lower()
        if ext in settings.BLOCKED_EXTENSIONS:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"File type '{ext}' is not allowed")
        if data.total_size > settings.MAX_FILE_SIZE:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE,
                f"File exceeds max size of {settings.MAX_FILE_SIZE // (1024*1024)} MB",
            )
        # Preliminary quota check. Dedup at completion time may reduce the actual
        # disk footprint needed, but we still hold the user to their logical usage
        # limit -- the same rule applied by the direct-upload path.
        if owner.used_bytes + data.total_size > owner.quota_bytes:
            raise HTTPException(status.HTTP_507_INSUFFICIENT_STORAGE, "Storage quota exceeded")

        # Resume support: if there's already an in-progress session for this exact
        # (owner, folder, filename, size) combination, hand it back instead of
        # starting over -- this is what lets a page refresh resume mid-upload.
        existing = (
            self.db.query(UploadSession)
            .filter(
                UploadSession.owner_id == owner.id,
                UploadSession.parent_id == data.parent_id,
                UploadSession.filename == filename,
                UploadSession.total_size == data.total_size,
                UploadSession.status == UploadSessionStatus.IN_PROGRESS,
            )
            .first()
        )
        if existing:
            return existing

        chunk_size = settings.DEFAULT_CHUNK_SIZE
        total_chunks = max(1, (data.total_size + chunk_size - 1) // chunk_size)

        session = UploadSession(
            owner_id=owner.id,
            parent_id=data.parent_id,
            filename=filename,
            content_type=data.content_type,
            total_size=data.total_size,
            chunk_size=chunk_size,
            total_chunks=total_chunks,
            received_chunks="[]",
        )
        session = self.sessions.create(session)
        self._session_dir(session.id)
        return session

    def get_status(self, owner, upload_id: str) -> UploadSession:
        session = self.sessions.get_owned(upload_id, owner.id)
        if not session:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Upload session not found")
        return session

    def save_chunk(self, owner, upload_id: str, chunk_index: int, chunk_bytes: bytes) -> UploadSession:
        session = self.get_status(owner, upload_id)
        if session.status != UploadSessionStatus.IN_PROGRESS:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Upload session is {session.status.value}")
        if chunk_index < 0 or chunk_index >= session.total_chunks:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Chunk index out of range")

        expected_size = (
            session.chunk_size
            if chunk_index < session.total_chunks - 1
            else session.total_size - session.chunk_size * (session.total_chunks - 1)
        )
        if len(chunk_bytes) != expected_size:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Chunk {chunk_index} has wrong size: expected {expected_size} bytes, got {len(chunk_bytes)}",
            )

        chunk_path = self._session_dir(upload_id) / f"{chunk_index}.part"
        chunk_path.write_bytes(chunk_bytes)

        received = set(self.sessions.get_received_chunks(session))
        received.add(chunk_index)
        self.sessions.set_received_chunks(session, list(received))
        return self.sessions.save(session)

    def complete_upload(self, owner, upload_id: str):
        session = self.get_status(owner, upload_id)
        if session.status != UploadSessionStatus.IN_PROGRESS:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Upload session is {session.status.value}")

        received = set(self.sessions.get_received_chunks(session))
        missing = [i for i in range(session.total_chunks) if i not in received]
        if missing:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Missing {len(missing)} chunk(s): {missing[:10]}{'…' if len(missing) > 10 else ''}",
            )

        session_dir = self._session_dir(upload_id)
        tmp_path = settings.STORAGE_ROOT / f"_tmp_chunked_{owner.id}_{session.id}.part"
        hasher = hashlib.sha256()
        total_written = 0
        try:
            with open(tmp_path, "wb") as out:
                for i in range(session.total_chunks):
                    part_path = session_dir / f"{i}.part"
                    data = part_path.read_bytes()
                    hasher.update(data)
                    out.write(data)
                    total_written += len(data)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

        if total_written != session.total_size:
            tmp_path.unlink(missing_ok=True)
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Assembled file size mismatch: expected {session.total_size}, got {total_written}",
            )

        node = self.file_service._finalize_upload(
            owner=owner,
            parent_id=session.parent_id,
            filename=session.filename,
            content_type=session.content_type,
            tmp_path=tmp_path,
            content_hash=hasher.hexdigest(),
            size=total_written,
        )

        session.status = UploadSessionStatus.COMPLETED
        self.sessions.save(session)
        self._cleanup_session_dir(upload_id)
        return node

    def abort_upload(self, owner, upload_id: str):
        session = self.get_status(owner, upload_id)
        session.status = UploadSessionStatus.ABORTED
        self.sessions.save(session)
        self._cleanup_session_dir(upload_id)

    def _cleanup_session_dir(self, upload_id: str):
        session_dir = settings.CHUNK_TEMP_ROOT / upload_id
        if session_dir.exists():
            for f in session_dir.glob("*"):
                f.unlink(missing_ok=True)
            try:
                session_dir.rmdir()
            except OSError:
                pass


def cleanup_stale_sessions(db: Session):
    """
    Sweeps upload sessions that have been in-progress for too long (dropped
    connections, abandoned uploads) and frees their temp chunk storage. Called
    once at app startup -- fine for a demo app; a real deployment would run this
    on a schedule (cron / APScheduler) rather than only at boot.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(hours=STALE_SESSION_HOURS)
    stale = db.query(UploadSession).filter(
        UploadSession.status == UploadSessionStatus.IN_PROGRESS,
        UploadSession.updated_at < cutoff,
    ).all()
    for session in stale:
        session.status = UploadSessionStatus.ABORTED
        session_dir = settings.CHUNK_TEMP_ROOT / session.id
        if session_dir.exists():
            for f in session_dir.glob("*"):
                f.unlink(missing_ok=True)
            try:
                session_dir.rmdir()
            except OSError:
                pass
    if stale:
        db.commit()
        logger.info(f"Cleaned up {len(stale)} stale upload session(s)")
