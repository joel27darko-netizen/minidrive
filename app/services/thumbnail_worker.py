import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.models import Node, NodeType, ThumbnailStatus

logger = logging.getLogger("minidrive")

THUMBNAIL_SIZE = (320, 320)
THUMBNAIL_ROOT = settings.STORAGE_ROOT / "thumbnails"

IMAGE_MIME_PREFIX = "image/"
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tiff"}
PDF_MIME = "application/pdf"

# Small pool: thumbnailing is I/O + CPU bound but this is a demo app, not a media farm.
_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="thumbnail-worker")


def _is_thumbnailable(mime_type: Optional[str], filename: str) -> str:
    """Returns 'image', 'pdf', or '' (not supported)."""
    ext = Path(filename).suffix.lower()
    if (mime_type and mime_type.startswith(IMAGE_MIME_PREFIX)) or ext in IMAGE_EXTENSIONS:
        return "image"
    if mime_type == PDF_MIME or ext == ".pdf":
        return "pdf"
    return ""


def _thumbnail_path_for_hash(content_hash: str) -> Path:
    # content-addressed, same sharding scheme as main storage: dedup'd files share
    # one thumbnail on disk, and cleanup logic in FileService can key off the same hash.
    sub = Path(content_hash[:2]) / content_hash[2:4]
    directory = THUMBNAIL_ROOT / sub
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{content_hash}.jpg"


def _generate_image_thumbnail(source_path: Path, dest_path: Path):
    from PIL import Image, ImageOps

    with Image.open(source_path) as img:
        img = ImageOps.exif_transpose(img)  # respect camera rotation metadata
        img = img.convert("RGB")
        img.thumbnail(THUMBNAIL_SIZE)
        img.save(dest_path, "JPEG", quality=82)


def _generate_pdf_thumbnail(source_path: Path, dest_path: Path):
    import fitz  # PyMuPDF

    doc = fitz.open(str(source_path))
    try:
        if doc.page_count == 0:
            raise ValueError("PDF has no pages")
        page = doc.load_page(0)
        zoom = min(THUMBNAIL_SIZE[0] / max(page.rect.width, 1), THUMBNAIL_SIZE[1] / max(page.rect.height, 1))
        zoom = max(zoom, 0.1)
        matrix = fitz.Matrix(zoom, zoom)
        pix = page.get_pixmap(matrix=matrix)
        pix.save(str(dest_path))
    finally:
        doc.close()


def _run_thumbnail_job(node_id: str):
    """Runs in a worker thread with its own DB session (SQLAlchemy sessions aren't thread-safe to share)."""
    db = SessionLocal()
    try:
        node = db.query(Node).filter(Node.id == node_id).first()
        if not node or node.type != NodeType.FILE or not node.storage_path:
            return

        node.thumbnail_status = ThumbnailStatus.PROCESSING
        db.commit()

        kind = _is_thumbnailable(node.mime_type, node.name)
        if not kind:
            node.thumbnail_status = ThumbnailStatus.NONE
            db.commit()
            return

        source_path = Path(node.storage_path)
        if not source_path.exists():
            node.thumbnail_status = ThumbnailStatus.FAILED
            db.commit()
            return

        dest_path = _thumbnail_path_for_hash(node.content_hash or node.id)
        try:
            if kind == "image":
                _generate_image_thumbnail(source_path, dest_path)
            else:
                _generate_pdf_thumbnail(source_path, dest_path)
            node.thumbnail_status = ThumbnailStatus.READY
            node.thumbnail_path = str(dest_path)
        except Exception as exc:  # noqa: BLE001 - a bad thumbnail should never break the upload
            logger.warning(f"Thumbnail generation failed for node {node_id} ({node.name}): {exc}")
            node.thumbnail_status = ThumbnailStatus.FAILED
            node.thumbnail_path = None
        db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.error(f"Thumbnail worker crashed for node {node_id}: {exc}")
    finally:
        db.close()


def enqueue_thumbnail_job(node_id: str):
    """
    Fire-and-forget: submits the job to the background thread pool and returns
    immediately. The caller's request finishes without waiting on image/PDF
    processing. thumbnail_status starts at PENDING so the frontend can poll and
    swap in the real thumbnail once it's ready.
    """
    db = SessionLocal()
    try:
        node = db.query(Node).filter(Node.id == node_id).first()
        if not node or node.type != NodeType.FILE:
            return
        kind = _is_thumbnailable(node.mime_type, node.name)
        if not kind:
            node.thumbnail_status = ThumbnailStatus.NONE
            db.commit()
            return
        node.thumbnail_status = ThumbnailStatus.PENDING
        db.commit()
    finally:
        db.close()

    _executor.submit(_run_thumbnail_job, node_id)
