from fastapi import APIRouter, Depends, Request, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.models import User, ActivityLog
from app.schemas.schemas import (
    UploadInitRequest, UploadInitResponse, UploadStatusResponse, ChunkAck, NodeOut,
)
from app.services.chunked_upload_service import ChunkedUploadService
from app.services.file_service import FileService
from app.repositories.upload_session_repo import UploadSessionRepository
from app.repositories.share_repo import ActivityRepository

router = APIRouter(prefix="/api/files/upload", tags=["chunked-upload"])


def _log(db: Session, user: User, action: str, target_name: str, detail: str = None):
    ActivityRepository(db).log(ActivityLog(user_id=user.id, action=action, target_name=target_name, detail=detail))


@router.post("/init", response_model=UploadInitResponse)
def init_upload(data: UploadInitRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    service = ChunkedUploadService(db)
    session = service.init_upload(user, data)
    received = UploadSessionRepository.get_received_chunks(session)
    return UploadInitResponse(
        upload_id=session.id,
        chunk_size=session.chunk_size,
        total_chunks=session.total_chunks,
        received_chunks=received,
    )


@router.get("/{upload_id}/status", response_model=UploadStatusResponse)
def upload_status(upload_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    service = ChunkedUploadService(db)
    session = service.get_status(user, upload_id)
    return UploadStatusResponse(
        upload_id=session.id,
        total_chunks=session.total_chunks,
        received_chunks=UploadSessionRepository.get_received_chunks(session),
        status=session.status.value,
    )


@router.put("/{upload_id}/chunk/{chunk_index}", response_model=ChunkAck)
async def upload_chunk(
    upload_id: str, chunk_index: int, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    body = await request.body()
    service = ChunkedUploadService(db)
    session = service.save_chunk(user, upload_id, chunk_index, body)
    received = UploadSessionRepository.get_received_chunks(session)
    progress = round(len(received) / session.total_chunks * 100, 1)
    return ChunkAck(
        upload_id=session.id,
        received_chunks=received,
        total_chunks=session.total_chunks,
        progress_percent=progress,
    )


@router.post("/{upload_id}/complete", response_model=NodeOut)
def complete_upload(upload_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    service = ChunkedUploadService(db)
    node = service.complete_upload(user, upload_id)
    _log(db, user, "upload", node.name, f"{node.size_bytes} bytes (chunked)")
    return node


@router.delete("/{upload_id}")
def abort_upload(upload_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    service = ChunkedUploadService(db)
    service.abort_upload(user, upload_id)
    return {"status": "aborted"}


# ---------------- Thumbnails ----------------
# Registered under a separate prefix since it addresses nodes, not upload sessions.
thumb_router = APIRouter(prefix="/api/files", tags=["files"])


@thumb_router.get("/{node_id}/thumbnail")
def get_thumbnail(node_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    node = FileService(db).get_downloadable(user, node_id)
    if node.thumbnail_status.value != "ready" or not node.thumbnail_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Thumbnail not available")
    return FileResponse(node.thumbnail_path, media_type="image/jpeg")
