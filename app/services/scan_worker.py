import logging
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.models import Node, NodeType, ScanStatus
from app.services.scan_providers import get_active_scan_provider

logger = logging.getLogger("minidrive")

# Small pool, mirroring the thumbnail worker: enough to keep uploads flowing
# without a single large file blocking everything behind it.
_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="scan-worker")


def _quarantine_path_for_hash(content_hash: str) -> Path:
    sub = Path(content_hash[:2]) / content_hash[2:4]
    directory = settings.QUARANTINE_ROOT / sub
    directory.mkdir(parents=True, exist_ok=True)
    return directory / content_hash


def _propagate_verdict(db, content_hash: str, status: ScanStatus, detail: str, new_storage_path: str = None):
    """Applies a scan verdict to every node sharing this content hash -- dedup
    means they're byte-identical, so they're all equally (in)fected."""
    nodes = db.query(Node).filter(Node.content_hash == content_hash).all()
    for n in nodes:
        n.scan_status = status
        n.scan_detail = detail
        if new_storage_path:
            n.storage_path = new_storage_path
    db.commit()
    return nodes


def _run_scan_job(node_id: str):
    """Runs in a worker thread with its own DB session (SQLAlchemy sessions aren't thread-safe to share)."""
    db = SessionLocal()
    try:
        node = db.query(Node).filter(Node.id == node_id).first()
        if not node or node.type != NodeType.FILE or not node.storage_path or not node.content_hash:
            return

        node.scan_status = ScanStatus.SCANNING
        db.commit()

        source_path = Path(node.storage_path)
        if not source_path.exists():
            _propagate_verdict(db, node.content_hash, ScanStatus.ERROR, "File missing from storage at scan time")
            return

        provider = get_active_scan_provider()
        result = provider.scan(source_path)

        if result.status == "infected":
            quarantine_path = _quarantine_path_for_hash(node.content_hash)
            try:
                shutil.move(str(source_path), str(quarantine_path))
                new_path = str(quarantine_path)
            except Exception as exc:  # noqa: BLE001
                logger.error(f"Failed to move infected file to quarantine ({source_path}): {exc}")
                new_path = None  # verdict still applies even if the physical move failed
            detail = f"[{result.engine}] {result.detail or 'malware detected'}"
            _propagate_verdict(db, node.content_hash, ScanStatus.INFECTED, detail, new_storage_path=new_path)
            logger.warning(f"Quarantined infected upload: node={node_id} hash={node.content_hash} detail={detail}")
            return

        if result.status == "error":
            _propagate_verdict(db, node.content_hash, ScanStatus.ERROR, f"[{result.engine}] {result.detail}")
            return

        # clean
        _propagate_verdict(db, node.content_hash, ScanStatus.CLEAN, None)

        # only now, once the content is confirmed clean, generate thumbnails --
        # chaining these avoids ever rendering a preview of unscanned content.
        from app.services.thumbnail_worker import enqueue_thumbnail_job
        for n in db.query(Node).filter(Node.content_hash == node.content_hash, Node.type == NodeType.FILE).all():
            enqueue_thumbnail_job(n.id)

    except Exception as exc:  # noqa: BLE001
        logger.error(f"Scan worker crashed for node {node_id}: {exc}")
    finally:
        db.close()


def enqueue_scan_job(node_id: str):
    """
    Fire-and-forget: submits the scan to the background thread pool. If a node
    with the same content hash already has a resolved verdict (clean/infected/
    error) -- because this exact content was already scanned via a different
    upload, possibly by a different user -- that verdict is applied immediately
    instead of re-scanning bytes that are already known.
    """
    db = SessionLocal()
    try:
        node = db.query(Node).filter(Node.id == node_id).first()
        if not node or node.type != NodeType.FILE:
            return

        existing_verdict = db.query(Node).filter(
            Node.content_hash == node.content_hash,
            Node.id != node.id,
            Node.scan_status.in_([ScanStatus.CLEAN, ScanStatus.INFECTED, ScanStatus.ERROR]),
        ).first()

        if existing_verdict:
            node.scan_status = existing_verdict.scan_status
            node.scan_detail = existing_verdict.scan_detail
            if existing_verdict.scan_status == ScanStatus.INFECTED:
                node.storage_path = existing_verdict.storage_path  # points at quarantine now
            db.commit()
            if existing_verdict.scan_status == ScanStatus.CLEAN:
                from app.services.thumbnail_worker import enqueue_thumbnail_job
                enqueue_thumbnail_job(node.id)
            return

        node.scan_status = ScanStatus.PENDING
        db.commit()
    finally:
        db.close()

    _executor.submit(_run_scan_job, node_id)
