from typing import List, Optional

from fastapi import APIRouter, Depends, Request, Query
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.models import User
from app.schemas.schemas import ShareCreate, ShareOut, NodeOut, FolderContents, BreadcrumbItem
from app.services.share_service import ShareService
from app.utils.sanitize import SAFE_INLINE_MIME_TYPES

router = APIRouter(prefix="/api/shares", tags=["shares"])


def _to_share_out(share, request: Request) -> ShareOut:
    base = str(request.base_url).rstrip("/")
    return ShareOut(
        id=share.id,
        token=share.token,
        node_id=share.node_id,
        can_edit=share.can_edit,
        expires_at=share.expires_at,
        created_at=share.created_at,
        revoked=share.revoked,
        url=f"{base}/share/{share.token}",
    )


@router.post("/{node_id}", response_model=ShareOut)
def create_share(
    node_id: str, data: ShareCreate, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    share = ShareService(db).create_share(user, node_id, data.can_edit, data.expires_in_hours)
    return _to_share_out(share, request)


@router.get("/node/{node_id}", response_model=List[ShareOut])
def list_shares(node_id: str, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    shares = ShareService(db).list_for_node(user, node_id)
    return [_to_share_out(s, request) for s in shares]


@router.delete("/{share_id}")
def revoke_share(share_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ShareService(db).revoke(user, share_id)
    return {"status": "revoked"}


# ---------------- Public (unauthenticated) share access ----------------

public_router = APIRouter(prefix="/api/public", tags=["public"])


@public_router.get("/share/{token}", response_model=NodeOut)
def get_shared_node(token: str, db: Session = Depends(get_db)):
    node = ShareService(db).resolve_token(token)
    return NodeOut.model_validate(node)


@public_router.get("/share/{token}/browse", response_model=FolderContents)
def browse_shared_folder(token: str, folder_id: Optional[str] = Query(default=None), db: Session = Depends(get_db)):
    """
    Browses inside a folder share. `folder_id` navigates into a subfolder of the
    shared tree; omitted, it browses the shared folder's own top level. Breadcrumbs
    are scoped to the shared subtree only -- never revealing the real folder
    structure above what was actually shared.
    """
    current, breadcrumbs, items = ShareService(db).browse_shared_folder(token, folder_id or None)
    return FolderContents(
        current=NodeOut.model_validate(current),
        breadcrumbs=[BreadcrumbItem(id=c.id, name=c.name) for c in breadcrumbs],
        items=[NodeOut.model_validate(i) for i in items],
    )


@public_router.get("/share/{token}/download")
def download_shared(token: str, node_id: Optional[str] = Query(default=None), db: Session = Depends(get_db)):
    """
    Downloads a file from a share. For a plain file share, `node_id` is omitted
    and the shared file itself is served. For a folder share, `node_id` selects
    a specific file somewhere inside the shared subtree.
    """
    node = ShareService(db).resolve_shared_file(token, node_id or None)
    return FileResponse(node.storage_path, filename=node.name, media_type=node.mime_type or "application/octet-stream")


@public_router.get("/share/{token}/preview")
def preview_shared(token: str, node_id: Optional[str] = Query(default=None), db: Session = Depends(get_db)):
    node = ShareService(db).resolve_shared_file(token, node_id or None)
    if node.mime_type in SAFE_INLINE_MIME_TYPES:
        return FileResponse(
            node.storage_path,
            media_type=node.mime_type,
            headers={"Content-Disposition": "inline"},
        )
    # Same stored-XSS defense as the authenticated /preview endpoint: only a
    # strict allowlist of MIME types render inline, everything else downloads.
    return FileResponse(node.storage_path, filename=node.name, media_type="application/octet-stream")
