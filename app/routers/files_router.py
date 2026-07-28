from typing import Optional, List

from fastapi import APIRouter, Depends, UploadFile, File, Query
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.models import User, ActivityLog
from app.schemas.schemas import (
    FolderCreate, NodeRename, NodeMove, NodeOut, FolderContents,
    BreadcrumbItem, StorageUsage, BulkNodeIds, BulkMove, DuplicateRequest, TagAssign,
)
from app.services.file_service import FileService
from app.services.tag_service import TagService
from app.repositories.share_repo import ActivityRepository
from app.utils.sanitize import SAFE_INLINE_MIME_TYPES
from app.routers.presence_router import presence

router = APIRouter(prefix="/api/files", tags=["files"])


def _log(db: Session, user: User, action: str, target_name: str, detail: str = None):
    ActivityRepository(db).log(ActivityLog(user_id=user.id, action=action, target_name=target_name, detail=detail))


@router.get("", response_model=FolderContents)
def browse(
    parent_id: Optional[str] = Query(default=None),
    sort_by: str = Query(default="name", pattern="^(name|size|created|updated|type)$"),
    order: str = Query(default="asc", pattern="^(asc|desc)$"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    parent_id = parent_id or None
    service = FileService(db)
    items = service.list_folder(user, parent_id, sort_by=sort_by, order=order)
    crumbs = service.get_breadcrumbs(user, parent_id)
    current = crumbs[-1] if crumbs else None
    return FolderContents(
        current=NodeOut.model_validate(current) if current else None,
        breadcrumbs=[BreadcrumbItem(id=c.id, name=c.name) for c in crumbs],
        items=[NodeOut.model_validate(i) for i in items],
    )


@router.get("/search", response_model=List[NodeOut])
def search(q: str = Query(min_length=1), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    results = FileService(db).search(user, q)
    return [NodeOut.model_validate(r) for r in results]


@router.get("/usage", response_model=StorageUsage)
def usage(user: User = Depends(get_current_user)):
    pct = (user.used_bytes / user.quota_bytes * 100) if user.quota_bytes else 0
    return StorageUsage(used_bytes=user.used_bytes, quota_bytes=user.quota_bytes, percent_used=round(pct, 2))


@router.post("/folders", response_model=NodeOut)
async def create_folder(data: FolderCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    node = FileService(db).create_folder(user, data.name, data.parent_id)
    _log(db, user, "create_folder", node.name)
    await presence.broadcast_folder_changed(node.parent_id, "created", actor_user_id=user.id)
    return node


@router.post("/upload", response_model=NodeOut)
async def upload(
    file: UploadFile = File(...),
    parent_id: Optional[str] = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    parent_id = parent_id or None
    node = FileService(db).upload_file(user, file, parent_id)
    _log(db, user, "upload", node.name, f"{node.size_bytes} bytes")
    await presence.broadcast_folder_changed(node.parent_id, "uploaded", actor_user_id=user.id)
    return node


@router.get("/trash/list", response_model=List[NodeOut])
def list_trash(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return [NodeOut.model_validate(n) for n in FileService(db).list_trash(user)]


# ---------------- Bulk actions ----------------
# NOTE: these must be registered before any "/{node_id}/..." routes below, otherwise
# FastAPI/Starlette will greedily match "bulk" as a node_id path parameter.

@router.post("/bulk/trash", response_model=List[NodeOut])
async def bulk_trash(data: BulkNodeIds, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    nodes = FileService(db).bulk_trash(user, data.node_ids)
    _log(db, user, "bulk_trash", f"{len(nodes)} item(s)")
    for folder_id in {n.parent_id for n in nodes}:
        await presence.broadcast_folder_changed(folder_id, "bulk_trash", actor_user_id=user.id)
    return nodes


@router.post("/bulk/restore", response_model=List[NodeOut])
async def bulk_restore(data: BulkNodeIds, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    nodes = FileService(db).bulk_restore(user, data.node_ids)
    _log(db, user, "bulk_restore", f"{len(nodes)} item(s)")
    for folder_id in {n.parent_id for n in nodes}:
        await presence.broadcast_folder_changed(folder_id, "bulk_restore", actor_user_id=user.id)
    return nodes


@router.post("/bulk/move", response_model=List[NodeOut])
async def bulk_move(data: BulkMove, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    service = FileService(db)
    old_parents = {n.parent_id for n in service.nodes.get_owned_many(data.node_ids, user.id)}
    nodes = service.bulk_move(user, data.node_ids, data.new_parent_id)
    _log(db, user, "bulk_move", f"{len(nodes)} item(s)")
    affected = old_parents | {n.parent_id for n in nodes}
    for folder_id in affected:
        await presence.broadcast_folder_changed(folder_id, "bulk_move", actor_user_id=user.id)
    return nodes


@router.delete("/bulk/delete")
async def bulk_delete_permanently(data: BulkNodeIds, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    service = FileService(db)
    old_parents = {n.parent_id for n in service.nodes.get_owned_many(data.node_ids, user.id)}
    count = service.bulk_delete_permanently(user, data.node_ids)
    _log(db, user, "bulk_delete_permanent", f"{count} item(s)")
    for folder_id in old_parents:
        await presence.broadcast_folder_changed(folder_id, "bulk_delete", actor_user_id=user.id)
    return {"status": "deleted", "count": count}


@router.get("/{node_id}/download")
def download(node_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    node = FileService(db).get_downloadable(user, node_id)
    _log(db, user, "download", node.name)
    return FileResponse(node.storage_path, filename=node.name, media_type=node.mime_type or "application/octet-stream")


@router.get("/{node_id}/preview")
def preview(node_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    node = FileService(db).get_downloadable(user, node_id)
    if node.mime_type in SAFE_INLINE_MIME_TYPES:
        return FileResponse(
            node.storage_path,
            media_type=node.mime_type,
            headers={"Content-Disposition": "inline"},
        )
    # Not on the inline-safe allowlist (this includes text/html, image/svg+xml, and
    # anything unrecognized) -- mime_type is client-supplied at upload time and not
    # verified server-side, so rendering it inline on this origin would be stored XSS
    # against whoever opens the preview. Force a download instead.
    return FileResponse(
        node.storage_path,
        filename=node.name,
        media_type="application/octet-stream",
    )


@router.patch("/{node_id}/rename", response_model=NodeOut)
async def rename(node_id: str, data: NodeRename, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    node = FileService(db).rename(user, node_id, data.name)
    _log(db, user, "rename", node.name)
    await presence.broadcast_folder_changed(node.parent_id, "renamed", actor_user_id=user.id)
    return node


@router.patch("/{node_id}/move", response_model=NodeOut)
async def move(node_id: str, data: NodeMove, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    service = FileService(db)
    existing = service.nodes.get_owned(node_id, user.id)
    old_parent_id = existing.parent_id if existing else None
    node = service.move(user, node_id, data.new_parent_id)
    _log(db, user, "move", node.name)
    await presence.broadcast_folder_changed(old_parent_id, "moved_out", actor_user_id=user.id)
    if node.parent_id != old_parent_id:
        await presence.broadcast_folder_changed(node.parent_id, "moved_in", actor_user_id=user.id)
    return node


@router.post("/{node_id}/duplicate", response_model=NodeOut)
async def duplicate(
    node_id: str, data: DuplicateRequest = DuplicateRequest(),
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    node = FileService(db).duplicate(user, node_id, data.new_parent_id)
    _log(db, user, "duplicate", node.name)
    await presence.broadcast_folder_changed(node.parent_id, "created", actor_user_id=user.id)
    return node


@router.put("/{node_id}/tags", response_model=NodeOut)
async def set_tags(node_id: str, data: TagAssign, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    node = TagService(db).set_node_tags(user, node_id, data.tag_ids)
    _log(db, user, "tag", node.name)
    await presence.broadcast_folder_changed(node.parent_id, "tagged", actor_user_id=user.id)
    return node


@router.post("/{node_id}/trash", response_model=NodeOut)
async def trash(node_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    node = FileService(db).trash(user, node_id)
    _log(db, user, "trash", node.name)
    await presence.broadcast_folder_changed(node.parent_id, "trashed", actor_user_id=user.id)
    return node


@router.post("/{node_id}/restore", response_model=NodeOut)
async def restore(node_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    node = FileService(db).restore(user, node_id)
    _log(db, user, "restore", node.name)
    await presence.broadcast_folder_changed(node.parent_id, "restored", actor_user_id=user.id)
    return node


@router.delete("/{node_id}")
async def delete_permanently(node_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    service = FileService(db)
    node = service.nodes.get_owned(node_id, user.id)
    name = node.name if node else node_id
    parent_id = node.parent_id if node else None
    service.delete_permanently(user, node_id)
    _log(db, user, "delete_permanent", name)
    await presence.broadcast_folder_changed(parent_id, "deleted", actor_user_id=user.id)
    return {"status": "deleted"}
