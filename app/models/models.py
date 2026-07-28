import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Column, String, Integer, BigInteger, Boolean, DateTime, ForeignKey,
    Enum, Text, UniqueConstraint, Table
)
from sqlalchemy.orm import relationship

from app.core.database import Base


def gen_uuid() -> str:
    return str(uuid.uuid4())


def utcnow():
    return datetime.now(timezone.utc)


class UserRole(str, enum.Enum):
    USER = "user"
    ADMIN = "admin"


class User(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True, default=gen_uuid)
    email = Column(String, unique=True, index=True, nullable=False)
    username = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    role = Column(Enum(UserRole), default=UserRole.USER, nullable=False)
    quota_bytes = Column(BigInteger, default=500 * 1024 * 1024, nullable=False)
    used_bytes = Column(BigInteger, default=0, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=utcnow)

    nodes = relationship("Node", back_populates="owner", cascade="all, delete-orphan")
    activities = relationship("ActivityLog", back_populates="user", cascade="all, delete-orphan")
    tags = relationship("Tag", back_populates="owner", cascade="all, delete-orphan")


class NodeType(str, enum.Enum):
    FILE = "file"
    FOLDER = "folder"


# Many-to-many association between nodes and tags
node_tags = Table(
    "node_tags",
    Base.metadata,
    Column("node_id", String, ForeignKey("nodes.id"), primary_key=True),
    Column("tag_id", String, ForeignKey("tags.id"), primary_key=True),
)


class Tag(Base):
    __tablename__ = "tags"

    id = Column(String, primary_key=True, default=gen_uuid)
    owner_id = Column(String, ForeignKey("users.id"), nullable=False)
    name = Column(String, nullable=False)
    color = Column(String, nullable=False, default="#6366f1")
    created_at = Column(DateTime, default=utcnow)

    owner = relationship("User", back_populates="tags")
    nodes = relationship("Node", secondary=node_tags, back_populates="tags")

    __table_args__ = (
        UniqueConstraint("owner_id", "name", name="uix_unique_tag_name_per_owner"),
    )


class ThumbnailStatus(str, enum.Enum):
    NONE = "none"          # not applicable (e.g. folders, unsupported types)
    PENDING = "pending"    # queued for the background worker
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


class ScanStatus(str, enum.Enum):
    NONE = "none"          # not applicable (folders)
    PENDING = "pending"    # queued for the background scanner
    SCANNING = "scanning"
    CLEAN = "clean"
    INFECTED = "infected"
    ERROR = "error"        # scan itself failed (engine unavailable, corrupt file, etc)


class Node(Base):
    """Unified representation of a file or folder, forming a tree via parent_id."""
    __tablename__ = "nodes"

    id = Column(String, primary_key=True, default=gen_uuid)
    name = Column(String, nullable=False)
    type = Column(Enum(NodeType), nullable=False)
    parent_id = Column(String, ForeignKey("nodes.id"), nullable=True)
    owner_id = Column(String, ForeignKey("users.id"), nullable=False)

    # File-specific fields (null for folders)
    size_bytes = Column(BigInteger, default=0, nullable=False)
    mime_type = Column(String, nullable=True)
    content_hash = Column(String, nullable=True, index=True)  # sha256, used for dedup
    storage_path = Column(String, nullable=True)  # physical path on disk (shared across dupes)
    content_text = Column(Text, nullable=True)  # extracted plaintext, for full-text search

    thumbnail_status = Column(Enum(ThumbnailStatus), default=ThumbnailStatus.NONE, nullable=False)
    thumbnail_path = Column(String, nullable=True)

    scan_status = Column(Enum(ScanStatus), default=ScanStatus.NONE, nullable=False)
    scan_detail = Column(String, nullable=True)  # e.g. "EICAR-Test-Signature" or an engine error message

    is_trashed = Column(Boolean, default=False, nullable=False)
    trashed_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    owner = relationship("User", back_populates="nodes")
    parent = relationship("Node", remote_side=[id], backref="children")
    shares = relationship("ShareLink", back_populates="node", cascade="all, delete-orphan")
    versions = relationship("FileVersion", back_populates="node", cascade="all, delete-orphan",
                             order_by="desc(FileVersion.created_at)")
    tags = relationship("Tag", secondary=node_tags, back_populates="nodes")

    __table_args__ = (
        UniqueConstraint("parent_id", "name", "owner_id", "is_trashed", name="uix_unique_name_per_folder"),
    )


class FileVersion(Base):
    """Historical versions of a file, kept when a file is re-uploaded to the same path."""
    __tablename__ = "file_versions"

    id = Column(String, primary_key=True, default=gen_uuid)
    node_id = Column(String, ForeignKey("nodes.id"), nullable=False)
    storage_path = Column(String, nullable=False)
    size_bytes = Column(BigInteger, nullable=False)
    content_hash = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow)

    node = relationship("Node", back_populates="versions")


class ShareLink(Base):
    __tablename__ = "share_links"

    id = Column(String, primary_key=True, default=gen_uuid)
    token = Column(String, unique=True, index=True, default=gen_uuid)
    node_id = Column(String, ForeignKey("nodes.id"), nullable=False)
    created_by = Column(String, ForeignKey("users.id"), nullable=False)
    can_edit = Column(Boolean, default=False)
    expires_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    revoked = Column(Boolean, default=False)

    node = relationship("Node", back_populates="shares")


class ActivityLog(Base):
    __tablename__ = "activity_log"

    id = Column(String, primary_key=True, default=gen_uuid)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    action = Column(String, nullable=False)  # e.g. "upload", "delete", "rename", "share"
    target_name = Column(String, nullable=True)
    detail = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utcnow)

    user = relationship("User", back_populates="activities")


class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"

    id = Column(String, primary_key=True, default=gen_uuid)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    token = Column(String, unique=True, index=True, default=gen_uuid)
    expires_at = Column(DateTime, nullable=False)
    used = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=utcnow)


class UploadSessionStatus(str, enum.Enum):
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    ABORTED = "aborted"


class UploadSession(Base):
    """
    Tracks a chunked/resumable upload in progress. The client uploads fixed-size
    chunks to disk under a per-session temp directory; `received_chunks` records
    which indices have landed so an interrupted upload can resume by only sending
    the chunks that are still missing, rather than restarting from scratch.
    """
    __tablename__ = "upload_sessions"

    id = Column(String, primary_key=True, default=gen_uuid)
    owner_id = Column(String, ForeignKey("users.id"), nullable=False)
    parent_id = Column(String, ForeignKey("nodes.id"), nullable=True)
    filename = Column(String, nullable=False)
    content_type = Column(String, nullable=True)
    total_size = Column(BigInteger, nullable=False)
    chunk_size = Column(Integer, nullable=False)
    total_chunks = Column(Integer, nullable=False)
    received_chunks = Column(Text, nullable=False, default="[]")  # JSON list of received indices
    status = Column(Enum(UploadSessionStatus), default=UploadSessionStatus.IN_PROGRESS, nullable=False)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class RefreshToken(Base):
    """
    Long-lived refresh tokens, used to mint new short-lived access tokens without
    re-entering credentials. Stored hashed (never the raw token) so a database
    leak alone doesn't hand out working bearer credentials.

    Rotation: each successful refresh issues a new token and revokes the one that
    was just used. If a revoked token is ever presented again, that's a signal the
    token was stolen and already used by someone else (or replayed) -- the whole
    family gets revoked as a defensive measure, forcing re-login everywhere.
    """
    __tablename__ = "refresh_tokens"

    id = Column(String, primary_key=True, default=gen_uuid)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    token_hash = Column(String, unique=True, index=True, nullable=False)
    family_id = Column(String, nullable=False, index=True)  # shared across a rotation chain
    expires_at = Column(DateTime, nullable=False)
    revoked = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=utcnow)
