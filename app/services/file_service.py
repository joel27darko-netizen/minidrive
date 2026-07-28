import hashlib
import logging
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, List

from fastapi import HTTPException, status, UploadFile
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.models import Node, NodeType, User, FileVersion, ThumbnailStatus, ScanStatus
from app.repositories.node_repo import NodeRepository
from app.repositories.user_repo import UserRepository
from app.services.thumbnail_worker import enqueue_thumbnail_job
from app.services.scan_worker import enqueue_scan_job
from app.utils.sanitize import sanitize_filename

logger = logging.getLogger("minidrive")

CHUNK_SIZE = 1024 * 1024  # 1 MB
MAX_INDEXED_TEXT_CHARS = 200_000  # cap how much extracted text we store/index per file
TEXT_MIME_PREFIXES = ("text/",)
INDEXABLE_TEXT_EXTENSIONS = {
    ".txt", ".md", ".csv", ".json", ".log", ".py", ".js", ".ts", ".html", ".css",
    ".yml", ".yaml", ".xml",
}


def _extract_text_content(path: Path, mime_type: Optional[str], filename: str) -> Optional[str]:
    """Best-effort plaintext extraction for full-text search indexing. Never raises."""
    ext = Path(filename).suffix.lower()
    try:
        if (mime_type and mime_type.startswith(TEXT_MIME_PREFIXES)) or ext in INDEXABLE_TEXT_EXTENSIONS:
            raw = path.read_bytes()[: MAX_INDEXED_TEXT_CHARS * 4]
            return raw.decode("utf-8", errors="ignore")[:MAX_INDEXED_TEXT_CHARS]

        if mime_type == "application/pdf" or ext == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            chunks = []
            total = 0
            for page in reader.pages:
                text = page.extract_text() or ""
                chunks.append(text)
                total += len(text)
                if total >= MAX_INDEXED_TEXT_CHARS:
                    break
            return "\n".join(chunks)[:MAX_INDEXED_TEXT_CHARS]
    except Exception as exc:  # noqa: BLE001 - extraction is best-effort, never blocks upload
        logger.warning(f"Text extraction failed for {filename}: {exc}")
        return None
    return None


def _hash_and_save_temp(upload: UploadFile, tmp_path: Path) -> tuple[str, int]:
    """Stream the upload to a temp file, computing its sha256 hash and size as we go."""
    hasher = hashlib.sha256()
    size = 0
    with open(tmp_path, "wb") as out:
        while True:
            chunk = upload.file.read(CHUNK_SIZE)
            if not chunk:
                break
            hasher.update(chunk)
            size += len(chunk)
            if size > settings.MAX_FILE_SIZE:
                out.close()
                tmp_path.unlink(missing_ok=True)
                raise HTTPException(
                    status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    f"File exceeds max size of {settings.MAX_FILE_SIZE // (1024*1024)} MB",
                )
            out.write(chunk)
    return hasher.hexdigest(), size


def _storage_path_for_hash(content_hash: str) -> Path:
    # content-addressed storage: shard by first 4 hex chars to avoid huge flat dirs
    sub = Path(content_hash[:2]) / content_hash[2:4]
    directory = settings.STORAGE_ROOT / sub
    directory.mkdir(parents=True, exist_ok=True)
    return directory / content_hash


class FileService:
    def __init__(self, db: Session):
        self.db = db
        self.nodes = NodeRepository(db)
        self.users = UserRepository(db)

    # ---------------- Folder operations ----------------

    def create_folder(self, owner: User, name: str, parent_id: Optional[str]) -> Node:
        name = sanitize_filename(name, fallback="New Folder")
        self._validate_parent(owner, parent_id)
        if self.nodes.find_by_name_in_folder(owner.id, parent_id, name):
            raise HTTPException(status.HTTP_409_CONFLICT, "A file or folder with that name already exists here")
        folder = Node(name=name, type=NodeType.FOLDER, parent_id=parent_id, owner_id=owner.id)
        return self.nodes.create(folder)

    def _validate_parent(self, owner: User, parent_id: Optional[str]):
        if parent_id is None:
            return
        parent = self.nodes.get_owned(parent_id, owner.id)
        if not parent or parent.type != NodeType.FOLDER or parent.is_trashed:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Destination folder not found")

    def list_folder(
        self, owner: User, parent_id: Optional[str], sort_by: str = "name", order: str = "asc"
    ) -> List[Node]:
        self._validate_parent(owner, parent_id)
        return self.nodes.list_children(owner.id, parent_id, sort_by=sort_by, order=order)

    def get_breadcrumbs(self, owner: User, node_id: Optional[str]) -> List[Node]:
        crumbs = []
        current_id = node_id
        while current_id:
            node = self.nodes.get_owned(current_id, owner.id)
            if not node:
                break
            crumbs.append(node)
            current_id = node.parent_id
        return list(reversed(crumbs))

    # ---------------- Upload ----------------

    def upload_file(self, owner: User, upload: UploadFile, parent_id: Optional[str]) -> Node:
        self._validate_parent(owner, parent_id)

        filename = sanitize_filename(upload.filename or "untitled")
        ext = Path(filename).suffix.lower()
        if ext in settings.BLOCKED_EXTENSIONS:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"File type '{ext}' is not allowed")

        # UUID-based temp filename, not the (already-sanitized, but let's not tempt fate)
        # user-supplied name -- keeps untrusted input completely out of path construction.
        tmp_path = settings.STORAGE_ROOT / f"_tmp_{uuid.uuid4().hex}.part"
        content_hash, size = _hash_and_save_temp(upload, tmp_path)

        return self._finalize_upload(
            owner=owner,
            parent_id=parent_id,
            filename=filename,
            content_type=upload.content_type,
            tmp_path=tmp_path,
            content_hash=content_hash,
            size=size,
        )

    def _finalize_upload(
        self,
        owner: User,
        parent_id: Optional[str],
        filename: str,
        content_type: Optional[str],
        tmp_path: Path,
        content_hash: str,
        size: int,
    ) -> Node:
        """
        Shared finalization logic used by both the direct-upload endpoint and the
        chunked-upload completion endpoint: quota check, move into content-addressed
        storage (deduping identical content), versioning on re-upload, text extraction
        for search, node creation, and kicking off background thumbnail generation.
        """
        # quota check
        if owner.used_bytes + size > owner.quota_bytes:
            tmp_path.unlink(missing_ok=True)
            raise HTTPException(status.HTTP_507_INSUFFICIENT_STORAGE, "Storage quota exceeded")

        final_path = _storage_path_for_hash(content_hash)
        is_new_blob = not final_path.exists()
        if is_new_blob:
            shutil.move(str(tmp_path), str(final_path))
        else:
            tmp_path.unlink(missing_ok=True)  # dedup: identical content already on disk

        existing = self.nodes.find_by_name_in_folder(owner.id, parent_id, filename)
        if existing and existing.type == NodeType.FILE:
            # re-upload to same name: archive old version, then update node in place
            old_version = FileVersion(
                node_id=existing.id,
                storage_path=existing.storage_path,
                size_bytes=existing.size_bytes,
                content_hash=existing.content_hash,
            )
            self.nodes.add_version(old_version)

            size_delta = size - existing.size_bytes
            existing.size_bytes = size
            existing.content_hash = content_hash
            existing.storage_path = str(final_path)
            existing.mime_type = content_type
            existing.content_text = _extract_text_content(final_path, content_type, filename)
            existing.thumbnail_status = ThumbnailStatus.NONE
            existing.thumbnail_path = None
            existing.scan_status = ScanStatus.NONE
            existing.scan_detail = None
            existing.updated_at = datetime.now(timezone.utc)
            self.nodes.save(existing)
            self.users.update_used_bytes(owner, size_delta)
            enqueue_scan_job(existing.id)
            return existing

        if existing:
            raise HTTPException(status.HTTP_409_CONFLICT, "A folder with that name already exists here")

        content_text = _extract_text_content(final_path, content_type, filename)

        node = Node(
            name=filename,
            type=NodeType.FILE,
            parent_id=parent_id,
            owner_id=owner.id,
            size_bytes=size,
            mime_type=content_type,
            content_hash=content_hash,
            storage_path=str(final_path),
            content_text=content_text,
        )
        self.nodes.create(node)
        self.users.update_used_bytes(owner, size)
        enqueue_scan_job(node.id)
        return node

    # ---------------- Rename / Move ----------------

    def rename(self, owner: User, node_id: str, new_name: str) -> Node:
        new_name = sanitize_filename(new_name, fallback="untitled")
        node = self.nodes.get_owned(node_id, owner.id)
        if not node or node.is_trashed:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        if self.nodes.find_by_name_in_folder(owner.id, node.parent_id, new_name):
            raise HTTPException(status.HTTP_409_CONFLICT, "Name already in use in this folder")
        node.name = new_name
        return self.nodes.save(node)

    def move(self, owner: User, node_id: str, new_parent_id: Optional[str]) -> Node:
        node = self.nodes.get_owned(node_id, owner.id)
        if not node or node.is_trashed:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        self._validate_parent(owner, new_parent_id)

        if new_parent_id == node.id:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cannot move a folder into itself")
        if node.type == NodeType.FOLDER and new_parent_id:
            descendant_ids = {d.id for d in self.nodes.get_descendants(node.id)}
            if new_parent_id in descendant_ids:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cannot move a folder into its own subfolder")

        if self.nodes.find_by_name_in_folder(owner.id, new_parent_id, node.name):
            raise HTTPException(status.HTTP_409_CONFLICT, "Name already in use in destination folder")

        node.parent_id = new_parent_id
        return self.nodes.save(node)

    # ---------------- Trash ----------------

    def trash(self, owner: User, node_id: str) -> Node:
        node = self.nodes.get_owned(node_id, owner.id)
        if not node or node.is_trashed:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        node.is_trashed = True
        node.trashed_at = datetime.now(timezone.utc)
        self.nodes.save(node)
        if node.type == NodeType.FOLDER:
            for d in self.nodes.get_descendants(node.id):
                d.is_trashed = True
                d.trashed_at = datetime.now(timezone.utc)
                self.nodes.save(d)
        return node

    def restore(self, owner: User, node_id: str) -> Node:
        node = self.nodes.get_owned(node_id, owner.id)
        if not node or not node.is_trashed:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found in trash")
        if self.nodes.find_by_name_in_folder(owner.id, node.parent_id, node.name):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Cannot restore: a file/folder with this name already exists in the destination",
            )
        node.is_trashed = False
        node.trashed_at = None
        self.nodes.save(node)
        if node.type == NodeType.FOLDER:
            for d in self.nodes.get_descendants(node.id):
                d.is_trashed = False
                d.trashed_at = None
                self.nodes.save(d)
        return node

    def list_trash(self, owner: User) -> List[Node]:
        return self.nodes.list_trash(owner.id)

    def delete_permanently(self, owner: User, node_id: str):
        node = self.nodes.get_owned(node_id, owner.id)
        if not node:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")

        targets = [node]
        if node.type == NodeType.FOLDER:
            targets.extend(self.nodes.get_descendants(node.id))

        freed = 0
        for t in targets:
            if t.type == NodeType.FILE and t.content_hash:
                freed += t.size_bytes
                refs = self.nodes.count_hash_references(t.content_hash, exclude_node_id=t.id)
                if refs == 0:
                    if t.storage_path:
                        Path(t.storage_path).unlink(missing_ok=True)
                    if t.thumbnail_path:
                        Path(t.thumbnail_path).unlink(missing_ok=True)
            self.nodes.delete_permanently(t)

        if freed:
            self.users.update_used_bytes(owner, -freed)

    # ---------------- Search ----------------

    def search(self, owner: User, query: str) -> List[Node]:
        return self.nodes.search(owner.id, query)

    # ---------------- Duplicate / Copy ----------------

    def duplicate(self, owner: User, node_id: str, new_parent_id: Optional[str] = None) -> Node:
        """
        Duplicate a file or folder (recursively for folders). Files reuse the same
        content_hash/storage_path as the original -- this is just a new logical reference
        into content-addressed storage, so it costs zero extra disk space until one copy
        diverges (re-uploaded to a new version).
        """
        node = self.nodes.get_owned(node_id, owner.id)
        if not node or node.is_trashed:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        if node.scan_status == ScanStatus.INFECTED:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "This file was flagged as unsafe and cannot be duplicated")

        target_parent = new_parent_id if new_parent_id is not None else node.parent_id
        self._validate_parent(owner, target_parent)

        return self._duplicate_recursive(owner, node, target_parent)

    def _duplicate_recursive(self, owner: User, node: Node, target_parent: Optional[str]) -> Node:
        new_name = self._next_copy_name(owner, target_parent, node.name)

        if node.type == NodeType.FOLDER:
            new_folder = Node(
                name=new_name, type=NodeType.FOLDER, parent_id=target_parent, owner_id=owner.id,
            )
            new_folder = self.nodes.create(new_folder)
            children = self.nodes.list_children(owner.id, node.id, sort_by="name", order="asc")
            for child in children:
                if child.type == NodeType.FILE and child.scan_status == ScanStatus.INFECTED:
                    logger.warning(f"Skipped duplicating infected file {child.id} ({child.name}) inside folder copy")
                    continue
                self._duplicate_recursive(owner, child, new_folder.id)
            return new_folder

        new_file = Node(
            name=new_name,
            type=NodeType.FILE,
            parent_id=target_parent,
            owner_id=owner.id,
            size_bytes=node.size_bytes,
            mime_type=node.mime_type,
            content_hash=node.content_hash,
            storage_path=node.storage_path,
            content_text=node.content_text,
        )
        if owner.used_bytes + node.size_bytes > owner.quota_bytes:
            raise HTTPException(status.HTTP_507_INSUFFICIENT_STORAGE, "Storage quota exceeded")
        # identical content -> identical thumbnail/scan verdict, so reuse rather than regenerate
        if node.thumbnail_status == ThumbnailStatus.READY and node.thumbnail_path:
            new_file.thumbnail_status = ThumbnailStatus.READY
            new_file.thumbnail_path = node.thumbnail_path
        if node.scan_status == ScanStatus.CLEAN:
            new_file.scan_status = ScanStatus.CLEAN
        self.nodes.create(new_file)
        self.users.update_used_bytes(owner, node.size_bytes)
        if new_file.scan_status != ScanStatus.CLEAN:
            enqueue_scan_job(new_file.id)
        elif new_file.thumbnail_status != ThumbnailStatus.READY:
            enqueue_thumbnail_job(new_file.id)
        return new_file

    def _next_copy_name(self, owner: User, parent_id: Optional[str], name: str) -> str:
        if not self.nodes.find_by_name_in_folder(owner.id, parent_id, name):
            return name
        stem, dot, ext = name.partition(".")
        suffix = f".{ext}" if dot else ""
        candidate = f"{stem} (copy){suffix}"
        counter = 2
        while self.nodes.find_by_name_in_folder(owner.id, parent_id, candidate):
            candidate = f"{stem} (copy {counter}){suffix}"
            counter += 1
        return candidate

    # ---------------- Bulk operations ----------------

    def bulk_trash(self, owner: User, node_ids: List[str]) -> List[Node]:
        results = []
        for nid in node_ids:
            try:
                results.append(self.trash(owner, nid))
            except HTTPException:
                continue
        return results

    def bulk_restore(self, owner: User, node_ids: List[str]) -> List[Node]:
        results = []
        for nid in node_ids:
            try:
                results.append(self.restore(owner, nid))
            except HTTPException:
                continue
        return results

    def bulk_delete_permanently(self, owner: User, node_ids: List[str]) -> int:
        count = 0
        for nid in node_ids:
            try:
                self.delete_permanently(owner, nid)
                count += 1
            except HTTPException:
                continue
        return count

    def bulk_move(self, owner: User, node_ids: List[str], new_parent_id: Optional[str]) -> List[Node]:
        results = []
        for nid in node_ids:
            try:
                results.append(self.move(owner, nid, new_parent_id))
            except HTTPException:
                continue
        return results

    # ---------------- Fetch for download ----------------

    def get_downloadable(self, owner: User, node_id: str) -> Node:
        node = self.nodes.get_owned(node_id, owner.id)
        if not node or node.type != NodeType.FILE or node.is_trashed:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
        if node.scan_status == ScanStatus.INFECTED:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"This file was flagged as unsafe by malware scanning ({node.scan_detail or 'no detail'}) "
                f"and is unavailable. You can still delete it from Trash.",
            )
        return node
